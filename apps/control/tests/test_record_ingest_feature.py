"""Step definitions for features/record_ingest.feature (design note 150 §4 and §7). Offline:
control's ingest on a FastAPI app, writing to the in-memory trace record."""

import gzip
import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from habitat_core.trace_record import Span, otlp_export
from habitat_core.traces import ENVIRONMENT_ATTRIBUTE
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.ports import RecordUnavailable
from habitat_control.shell.ingest import INGEST_PATH, IngestCounts, mount_ingest
from habitat_control.shell.memory import MemoryTraceRecord, NoTraceRecord

from .port_steps import EPISODE, EPISODE_RUN, _model_spans, _renamed, recorded_spans

scenarios("record_ingest.feature")

SEALED_ID = "5ea1ed0000000001"
OTHER_ID = "07be4e0000000001"


class Spy(MemoryTraceRecord):
    """The in-memory record, counting how often it was asked to write."""

    def __init__(self) -> None:
        super().__init__()
        self.asked = 0

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:
        self.asked += 1
        return super().write(spans)


class Reads:
    """ASGI middleware that counts the request-body messages the app asked for."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.bodies = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        async def counted() -> Any:
            message = await receive()
            if message["type"] == "http.request":
                self.bodies += 1
            return message

        await self.app(scope, counted, send)


@dataclass
class Ctx:
    app: FastAPI = field(default_factory=FastAPI)
    record: Spy = field(default_factory=Spy)
    reads: Reads | None = None
    mounted: bool = False
    answers: list[Any] = field(default_factory=list[Any])
    spans: list[Span] = field(default_factory=list[Span])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _client(ctx: Ctx) -> TestClient:
    ctx.reads = ctx.reads or Reads(ctx.app)
    return TestClient(ctx.reads)


def _body(spans: list[Span]) -> bytes:
    return json.dumps(otlp_export(spans)).encode()


def _post(ctx: Ctx, body: bytes, token: str | None = "hab-ingest-secret", **headers: str) -> None:
    sent = {"content-type": "application/json", **headers}
    if token is not None:
        sent["authorization"] = token if " " in token else f"Bearer {token}"
    ctx.answers.append(_client(ctx).post(INGEST_PATH, content=body, headers=sent))


def _mixed() -> list[Span]:
    first, second, third = _model_spans()[:3]
    return [first, _renamed(third, span_id=SEALED_ID, attrs={"habitat.sealed": "true"}), second]


@given(parsers.parse('control\'s ingest with the token "{token}" on a trace record'))
def ingest(ctx: Ctx, token: str) -> None:
    ctx.mounted = mount_ingest(ctx.app, ctx.record, token=token)
    assert ctx.mounted


@given(
    parsers.parse(
        'control\'s ingest for the environment "{environment}", with the token "{token}", on '
        "a trace record"
    )
)
def ingest_of(ctx: Ctx, environment: str, token: str) -> None:
    served = {"HABITAT_ENVIRONMENT": environment}
    ctx.mounted = mount_ingest(ctx.app, ctx.record, served, token=token)
    assert ctx.mounted


@when(
    parsers.parse(
        'a batch of 1 span of "{mine}", 1 span of "{other}" and 1 span that names no '
        "environment is posted with the token"
    )
)
def environments_posted(ctx: Ctx, mine: str, other: str) -> None:
    first, second, third = _model_spans()[:3]
    ctx.spans = [
        _renamed(first, span_id=first.span_id, attrs={ENVIRONMENT_ATTRIBUTE: mine}),
        _renamed(third, span_id=OTHER_ID, attrs={ENVIRONMENT_ATTRIBUTE: other}),
        _renamed(second, span_id=second.span_id, attrs={}, drop=(ENVIRONMENT_ATTRIBUTE,)),
    ]
    _post(ctx, _body(ctx.spans))


@then(
    "it is answered 200 with a partial success that rejects 1 span and names the one of "
    "another environment"
)
def partial_environment(ctx: Ctx) -> None:
    (found,) = ctx.answers
    assert found.status_code == 200, found.text
    partial_success = found.json()["partialSuccess"]
    assert partial_success["rejectedSpans"] == 1
    assert "1 spans of another environment refused" in partial_success["errorMessage"]
    assert f"{ctx.spans[1].trace_id}/{OTHER_ID}" in partial_success["errorMessage"]


@then("the trace record holds the other 2 spans and nothing of the refused one")
def others_held(ctx: Ctx) -> None:
    calls = ctx.record.calls(EPISODE_RUN, EPISODE, payloads=True)
    assert [c.span for c in calls] == [ctx.spans[0].span_id, ctx.spans[2].span_id]
    assert OTHER_ID not in "".join(ctx.record.export(EPISODE_RUN))


@then("it is answered 200 with an empty body")
def all_taken(ctx: Ctx) -> None:
    (found,) = ctx.answers
    assert (found.status_code, found.json()) == (200, {})


@then(
    parsers.parse(
        "the ingest's counts say {written:d} written and {refused:d} span of another "
        "environment refused"
    )
)
@then(
    parsers.parse(
        "the ingest's counts say {written:d} written and {refused:d} spans of another "
        "environment refused"
    )
)
def counted_environment(ctx: Ctx, written: int, refused: int) -> None:
    counts = ctx.app.state.ingest
    assert (counts.batches, counts.written, counts.refused_environment) == (1, written, refused)
    assert (counts.refused_sealed, counts.refused_other) == (0, 0)


@given(
    parsers.parse(
        'control\'s ingest with the token "{token}" on a trace record that cannot be reached'
    )
)
def ingest_down(ctx: Ctx, token: str) -> None:
    assert mount_ingest(ctx.app, NoTraceRecord("the database cannot be reached"), token=token)


@given("control's app with no ingest token configured")
def no_token(ctx: Ctx, tmp_path: Any) -> None:
    missing = {"HABITAT_INGEST_TOKEN_FILE": str(tmp_path / "no-such-file")}
    ctx.mounted = mount_ingest(ctx.app, ctx.record, missing)
    empty = tmp_path / "empty"
    empty.write_text("\n")
    assert not mount_ingest(ctx.app, ctx.record, {"HABITAT_INGEST_TOKEN_FILE": str(empty)})


@when(
    "a batch is posted with no token, with another token and with the token as a basic credential"
)
def bad_tokens(ctx: Ctx) -> None:
    body = _body(_mixed())
    for token in (None, "hab-ingest-other", "Basic hab-ingest-secret", "Bearer"):
        _post(ctx, body, token)


@then("each is answered 401 and the trace record was asked for nothing")
def all_401(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [401] * 4
    assert all(a.headers["www-authenticate"] == "Bearer" for a in ctx.answers)
    assert ctx.record.asked == 0
    counts = ctx.app.state.ingest
    assert isinstance(counts, IngestCounts)
    assert counts.unauthorised == 4


@then("the body of none was read")
def none_read(ctx: Ctx) -> None:
    assert ctx.reads is not None
    assert ctx.reads.bodies == 0


@when("a batch is posted to the ingest's address")
def posted_anyway(ctx: Ctx) -> None:
    _post(ctx, _body(_mixed()))


@then("it is answered 404 and nothing was mounted")
def not_mounted(ctx: Ctx) -> None:
    assert not ctx.mounted
    assert [a.status_code for a in ctx.answers] == [404]
    assert ctx.record.asked == 0
    assert INGEST_PATH not in {getattr(route, "path", None) for route in ctx.app.routes}


@when("a batch of 2 open spans and 1 sealed span is posted with the token")
def mixed_posted(ctx: Ctx) -> None:
    ctx.spans = _mixed()
    _post(ctx, _body(ctx.spans))


@then("it is answered 200 with a partial success that rejects 1 span and names the sealed one")
def partial(ctx: Ctx) -> None:
    (found,) = ctx.answers
    assert found.status_code == 200, found.text
    partial_success = found.json()["partialSuccess"]
    assert partial_success["rejectedSpans"] == 1
    assert "1 sealed spans refused" in partial_success["errorMessage"]
    assert f"{ctx.spans[1].trace_id}/{SEALED_ID}" in partial_success["errorMessage"]


@then("the trace record holds the 2 open spans and nothing of the sealed one")
def two_held(ctx: Ctx) -> None:
    calls = ctx.record.calls(EPISODE_RUN, EPISODE, payloads=True)
    assert [c.span for c in calls] == [ctx.spans[0].span_id, ctx.spans[2].span_id]
    assert SEALED_ID not in "".join(ctx.record.export(EPISODE_RUN))


@then("the ingest's counts say 2 written and 1 sealed span refused")
def counted(ctx: Ctx) -> None:
    counts = ctx.app.state.ingest
    assert (counts.batches, counts.written, counts.refused_sealed) == (1, 2, 1)


@when(
    "a body that is not JSON, a JSON body that is no trace export and a protobuf body are "
    "posted with the token"
)
def unparseable(ctx: Ctx) -> None:
    _post(ctx, b"not json")
    _post(ctx, b'["resourceSpans"]')
    _post(ctx, b'{"resourceSpans": {"not": "a list"}}')
    _post(ctx, b"\x0a\x04\x12\x02\x08\x01", **{"content-type": "application/x-protobuf"})
    _post(ctx, b"not gzip", **{"content-encoding": "gzip"})


@then("each is answered 400 and the trace record was asked for nothing")
def all_400(ctx: Ctx) -> None:
    assert [a.status_code for a in ctx.answers] == [400] * 5
    assert all(a.json()["detail"] for a in ctx.answers)
    assert ctx.record.asked == 0


@then("it is answered 503 with a retry-after header")
def unavailable(ctx: Ctx) -> None:
    (found,) = ctx.answers
    assert found.status_code == 503
    assert int(found.headers["retry-after"]) > 0
    assert "unavailable" in found.json()["detail"]
    assert ctx.app.state.ingest.unavailable == 1
    with pytest.raises(RecordUnavailable):
        NoTraceRecord().write(())


@when("the recorded spans of one episode are posted with the token, once plain and once gzipped")
def plain_and_gzipped(ctx: Ctx) -> None:
    ctx.spans = recorded_spans()
    body = _body(ctx.spans)
    _post(ctx, body)
    _post(ctx, gzip.compress(body), **{"content-encoding": "gzip"})


@then("both are answered 200 with an empty body")
def both_ok(ctx: Ctx) -> None:
    assert [(a.status_code, a.json()) for a in ctx.answers] == [(200, {}), (200, {})]


@then("the trace record holds each span once")
def each_once(ctx: Ctx) -> None:
    held = ctx.record._held  # pyright: ignore[reportPrivateUsage]
    assert sorted(held) == sorted((s.trace_id, s.span_id) for s in ctx.spans)
    assert ctx.app.state.ingest.written == 2 * len(ctx.spans)
