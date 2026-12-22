"""Step definitions for features/trace_record.feature (design note 150 §4 and §5). The
recorded spans are one episode's of the commerce demo, as the collector wrote them."""

import json
import random
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import sha256_hex
from habitat_core.domain import ModelEndpoint
from habitat_core.otlp import attributes
from habitat_core.trace_record import (
    Call,
    Derived,
    SessionKey,
    Span,
    Turn,
    call_of,
    derive,
    is_sealed,
    kind_of,
    otlp_export,
    otlp_span,
    root_span,
    spans_of,
    turns,
)
from habitat_core.traces import (
    METER_HEADER,
    meter_tag_of,
    metered_endpoint,
    trace_headers,
    trace_ids,
    traced_endpoint,
)

scenarios("trace_record.feature")

SPANS = Path(__file__).parent / "fixtures" / "record" / "episode-spans.jsonl"


class Ctx:
    def __init__(self) -> None:
        self.span: Span | None = None
        self.sessions: dict[str, SessionKey] = {}
        self.calls: list[Call] = []
        self.turns: tuple[Turn, ...] = ()
        self.received: list[tuple[JsonValue, Span]] = []
        self.written: list[JsonValue] = []
        self.keys: tuple[str, str, str] = ("", "", "")
        self.headers: dict[str, str] = {}
        self.endpoint: ModelEndpoint | None = None
        self.root: Span | None = None
        self.clock = 0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _span(
    attrs: dict[str, str | int], *, scope: str = "agentgateway", status: int = 0, name: str = "x"
) -> Span:
    listed: list[JsonValue] = [
        {"key": k, "value": {"intValue": str(v)} if isinstance(v, int) else {"stringValue": v}}
        for k, v in attrs.items()
    ]
    return Span(
        trace_id="a" * 32,
        span_id="b" * 16,
        name=name,
        kind=2,
        start_time_unix_nano=1,
        end_time_unix_nano=2,
        status_code=status,
        attributes=tuple(listed),
        scope={"name": scope},
    )


def _derived(ctx: Ctx) -> Derived:
    assert ctx.span is not None
    return derive(ctx.span, ctx.sessions.get)


def _call(ctx: Ctx, kind: str, role: str, *, failed: bool = False) -> Call:
    ctx.clock += 10
    call = Call(
        span=f"{ctx.clock:016x}",
        trace="t" * 32,
        kind="model" if kind == "model" else "tool",
        role=role,
        started_ns=ctx.clock,
        ended_ns=ctx.clock + 5,
        failed=failed,
    )
    ctx.calls.append(call)
    return call


def _recorded() -> list[tuple[JsonValue, Span]]:
    found: list[tuple[JsonValue, Span]] = []
    for line in SPANS.read_text(encoding="utf-8").splitlines():
        export = json.loads(line)
        raw = [
            s
            for r in export["resourceSpans"]
            for scoped in r["scopeSpans"]
            for s in scoped["spans"]
        ]
        found.extend(zip(raw, spans_of(export), strict=True))
    return found


# Sealed


@given(parsers.parse('a model span with the attribute "{key}" set to "{value}"'))
def _marked(ctx: Ctx, key: str, value: str) -> None:
    ctx.span = _span({"gen_ai.operation.name": "chat", key: value})


@then("the span is sealed")
def _sealed(ctx: Ctx) -> None:
    assert ctx.span is not None
    assert is_sealed(ctx.span)
    assert _derived(ctx).sealed


# Turns


@given("the calls of a recorded episode with a tools/list and a server/discover span among them")
def _recorded_calls(ctx: Ctx) -> None:
    spans = [span for _, span in _recorded()]
    assert {"tools/list", "server/discover"} <= {s.name for s in spans}
    kinds = [derive(s) for s in spans]
    assert "other" in {k.call for k in kinds}
    ctx.calls = [c for s, k in zip(spans, kinds, strict=True) if (c := call_of(s, k)) is not None]
    assert len(ctx.calls) < len(spans)


@given(parsers.parse('a tool call of "{role}" before any model call'))
def _lone_tool(ctx: Ctx, role: str) -> None:
    _call(ctx, "tool", role)


@given(parsers.parse('an answered call of "{first}" and then a failed call of "{second}"'))
def _answered_then_failed(ctx: Ctx, first: str, second: str) -> None:
    _call(ctx, "model", first)
    _call(ctx, "model", second, failed=True)


@given(parsers.parse('a failed call of "{first}" and then an answered call of "{second}"'))
def _failed_then_answered(ctx: Ctx, first: str, second: str) -> None:
    _call(ctx, "model", first, failed=True)
    _call(ctx, "model", second)


@given(
    parsers.parse(
        "the timeline customer, triage, resolve, tool, customer, resolve, tool, tool of the "
        'agent "{agent}"'
    )
)
def _timeline(ctx: Ctx, agent: str) -> None:
    _call(ctx, "model", "customer.airline")
    _call(ctx, "model", f"agent.{agent}.triage")
    _call(ctx, "model", f"agent.{agent}.resolve")
    _call(ctx, "tool", f"agent.{agent}")
    _call(ctx, "model", "customer.airline")
    _call(ctx, "model", f"agent.{agent}.resolve")
    _call(ctx, "tool", f"agent.{agent}")
    _call(ctx, "tool", f"agent.{agent}")


@given(
    parsers.parse(
        'the timeline of a team: "{first}" triages and hands over by a tool call, then '
        '"{second}" triages and resolves'
    )
)
def _team(ctx: Ctx, first: str, second: str) -> None:
    _call(ctx, "model", f"agent.{first}.triage")
    _call(ctx, "tool", f"agent.{first}")
    _call(ctx, "model", f"agent.{second}.triage")
    _call(ctx, "model", f"agent.{second}.resolve")


@given("the calls are shuffled")
def _shuffled(ctx: Ctx) -> None:
    random.Random(7).shuffle(ctx.calls)


@when("its turns are read")
def _read_turns(ctx: Ctx) -> None:
    ctx.turns = turns(ctx.calls)


@then("no turn holds a call that is not a model call or a tool call")
def _no_other(ctx: Ctx) -> None:
    held = [c for t in ctx.turns for c in t.calls]
    assert len(held) == len(ctx.calls)
    assert {c.kind for c in held} <= {"model", "tool"}
    assert ctx.turns


@then(parsers.parse('turn {n:d} is the agent "{agent}" with {count:d} call and no part'))
def _own_turn(ctx: Ctx, n: int, agent: str, count: int) -> None:
    turn = ctx.turns[n - 1]
    assert (turn.speaker, turn.agent, turn.part, len(turn.calls)) == ("agent", agent, None, count)


@then(parsers.re(r"there (?:is|are) (?P<count>\d+) turns?"))
def _count(ctx: Ctx, count: str) -> None:
    assert len(ctx.turns) == int(count)


@then(parsers.parse("turn {n:d} is marked failed"))
def _failed(ctx: Ctx, n: int) -> None:
    assert ctx.turns[n - 1].failed


@then(parsers.parse("turn {n:d} is not marked failed"))
def _not_failed(ctx: Ctx, n: int) -> None:
    assert not ctx.turns[n - 1].failed


@then(parsers.parse("turn {n:d} holds {count:d} calls, the failed one first"))
def _attempt_first(ctx: Ctx, n: int, count: int) -> None:
    calls = ctx.turns[n - 1].calls
    assert len(calls) == count
    assert calls[0].failed
    assert not calls[-1].failed


def _listed(text: str) -> list[str]:
    return [part.strip() for part in text.split(",")]


@then(parsers.parse('the turns\' speakers are "{speakers}"'))
def _speakers(ctx: Ctx, speakers: str) -> None:
    assert [t.speaker for t in ctx.turns] == _listed(speakers)


@then(parsers.parse('the turns\' parts are "{parts}"'))
def _parts(ctx: Ctx, parts: str) -> None:
    assert [t.part or "-" for t in ctx.turns] == _listed(parts)


@then(parsers.parse('the turns\' counts of calls are "{counts}"'))
def _counts(ctx: Ctx, counts: str) -> None:
    assert [str(len(t.calls)) for t in ctx.turns] == _listed(counts)
    for turn in ctx.turns:
        starts = [c.started_ns for c in turn.calls]
        assert starts == sorted(starts)


@then("the turns are numbered from 1")
def _numbered(ctx: Ctx) -> None:
    assert [t.turn for t in ctx.turns] == list(range(1, len(ctx.turns) + 1))


@then(parsers.parse('the turns\' agents are "{agents}"'))
def _agents(ctx: Ctx, agents: str) -> None:
    assert [t.agent for t in ctx.turns] == _listed(agents)


@then(parsers.parse("the hand-over is a call of turn {n:d}"))
def _handover(ctx: Ctx, n: int) -> None:
    assert [c.kind for c in ctx.turns[n - 1].calls] == ["model", "tool"]


# The kind and the derived columns


@given(parsers.parse('a span of scope "{scope}" with the attributes "{listed}"'))
def _scoped(ctx: Ctx, scope: str, listed: str) -> None:
    attrs: dict[str, str | int] = {}
    for pair in listed.split(","):
        key, _, value = pair.strip().partition("=")
        attrs[key] = int(value) if value.isdigit() else value
    ctx.span = _span(attrs, scope=scope)


@then(parsers.parse('its kind is "{kind}"'))
def _kind(ctx: Ctx, kind: str) -> None:
    assert ctx.span is not None
    assert kind_of(ctx.span) == kind
    assert _derived(ctx).call == kind


@given(
    parsers.parse(
        'a model span with "habitat.run" "{run}", "habitat.case" "{case}", "habitat.episode" '
        '"{episode}" and the meter\'s tag "{tag}"'
    )
)
def _new_span(ctx: Ctx, run: str, case: str, episode: str, tag: str) -> None:
    ctx.span = _span(
        {
            "gen_ai.operation.name": "chat",
            "habitat.run": run,
            "habitat.case": case,
            "habitat.episode": episode,
            "habitat.meter": tag,
        }
    )


@given(parsers.parse('a model span with only the meter\'s tag "{tag}"'))
def _old_model(ctx: Ctx, tag: str) -> None:
    ctx.span = _span({"gen_ai.operation.name": "chat", "habitat.meter": tag, "http.status": 200})


@given(
    parsers.parse(
        'a tool span with only the session "{session}", which is the session of episode '
        '"{episode}" of run "{run}" in case "{case}"'
    )
)
def _old_tool(ctx: Ctx, session: str, episode: str, run: str, case: str) -> None:
    ctx.span = _span({"mcp.method.name": "tools/call", "habitat.session": session})
    ctx.sessions[session] = SessionKey(run=run, episode=episode, case=case)


def _named(text: str) -> str | None:
    return None if text == "unset" else text.strip('"')


@then(
    parsers.re(
        r"its derived run is (?P<run>\S+), its work (?P<work>\S+), its episode (?P<episode>\S+) "
        r"and its case (?P<case>\S+)"
    )
)
def _derived_keys(ctx: Ctx, run: str, work: str, episode: str, case: str) -> None:
    found = _derived(ctx)
    assert (found.run, found.work, found.episode, found.case_id) == (
        _named(run),
        _named(work),
        _named(episode),
        _named(case),
    )


@given(parsers.parse('a model span with status "{status}"'))
def _model_status(ctx: Ctx, status: str) -> None:
    ctx.span = _span(
        {"gen_ai.operation.name": "chat", "http.status": 200}, status=2 if status == "error" else 0
    )


@given(parsers.parse('a model span with no "http.status"'))
def _model_unanswered(ctx: Ctx) -> None:
    ctx.span = _span({"gen_ai.operation.name": "chat"})


@given(parsers.parse('a tool span with no "http.status" and status "unset"'))
def _tool_plain(ctx: Ctx) -> None:
    ctx.span = _span({"mcp.method.name": "tools/call"})


@then("it is derived as failed")
def _is_failed(ctx: Ctx) -> None:
    assert _derived(ctx).failed


@then("it is not derived as failed")
def _is_not_failed(ctx: Ctx) -> None:
    assert not _derived(ctx).failed


# OTLP there and back


@given("the recorded spans of one episode as the collector wrote them")
def _received(ctx: Ctx) -> None:
    ctx.received = _recorded()
    assert len(ctx.received) >= 6


@when("each is read as a span and written back as OTLP")
def _written(ctx: Ctx) -> None:
    ctx.written = [otlp_span(span) for _, span in ctx.received]


@then("every span equals the one received, attribute for attribute")
def _equal(ctx: Ctx) -> None:
    for (raw, span), written in zip(ctx.received, ctx.written, strict=True):
        assert written == raw
        again = list(spans_of(otlp_export([span])))
        assert again == [span]


@then("a model span's four token counts, model and role equal its attributes'")
def _model_columns(ctx: Ctx) -> None:
    models = [(s, derive(s)) for _, s in ctx.received if kind_of(s) == "model"]
    assert models
    for span, found in models:
        plain = attributes(list(span.attributes))
        assert found.input_tokens == plain["gen_ai.usage.input_tokens"]
        assert found.cached_input_tokens == plain["gen_ai.usage.cache_read.input_tokens"]
        assert found.output_tokens == plain["gen_ai.usage.output_tokens"]
        assert found.reasoning_tokens == plain["gen_ai.usage.reasoning_tokens"]
        assert found.model == plain["gen_ai.request.model"]
        assert found.role == plain["habitat.role"]
        assert found.http_status == 200
        assert not found.failed
        call = call_of(span, found, payloads=True)
        assert call is not None
        assert call.sent == plain["gen_ai.input.messages"]
        assert call.answered == plain["gen_ai.output.messages"]
        bare = call_of(span, found)
        assert bare is not None
        assert bare.sent is None
        assert bare.answered is None


# Headers and the root span


@given(parsers.parse('the run "{run}", the case "{case}" and the episode "{episode}"'))
def _keys(ctx: Ctx, run: str, case: str, episode: str) -> None:
    ctx.keys = (run, case, episode)


@when("the trace headers are made")
def _make_headers(ctx: Ctx) -> None:
    ctx.headers = trace_headers(*ctx.keys)


@then(parsers.parse('they are "{a}", "{b}", "{c}" and "{d}"'))
def _four(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    assert list(ctx.headers) == [a, b, c, d]
    run, case, episode = ctx.keys
    assert (ctx.headers[a], ctx.headers[b], ctx.headers[c]) == (run, case, episode)


@then(
    parsers.parse(
        'the trace id is the first 32 hex characters of the SHA-256 of "{text}" and the root '
        "span's id the next 16"
    )
)
def _ids(ctx: Ctx, text: str) -> None:
    digest = sha256_hex(text)
    run, _, episode = ctx.keys
    assert trace_ids(run, episode) == (digest[:32], digest[32:48])
    assert ctx.headers["traceparent"].split("-")[1:3] == [digest[:32], digest[32:48]]


@then("the traceparent says sampled")
def _sampled(ctx: Ctx) -> None:
    version, _, _, flags = ctx.headers["traceparent"].split("-")
    assert (version, flags) == ("00", "01")


@then(parsers.parse('the same episode id in the run "{run}" gives another trace id'))
def _another(ctx: Ctx, run: str) -> None:
    assert trace_ids(run, ctx.keys[2]) != trace_ids(ctx.keys[0], ctx.keys[2])


@when("the headers are added to a model endpoint that already sends the meter's tag")
def _traced(ctx: Ctx) -> None:
    endpoint = metered_endpoint(
        ModelEndpoint(
            role="agent.dev.resolve",
            model="m",
            base_url="http://gateway/v1",
            governed=True,
            params={"temperature": 0},
        ),
        "a/b/c",
    )
    ctx.headers = trace_headers(*ctx.keys)
    ctx.endpoint = traced_endpoint(endpoint, ctx.headers)


@then("the endpoint sends the four headers and still the meter's tag")
def _sends(ctx: Ctx) -> None:
    assert ctx.endpoint is not None
    sent = ctx.endpoint.params["extra_headers"]
    assert isinstance(sent, dict)
    assert sent == {METER_HEADER: "a/b/c", **ctx.headers}
    assert meter_tag_of(ctx.endpoint) == "a/b/c"
    assert ctx.endpoint.params["temperature"] == 0


@given(
    parsers.parse(
        'the run "{run}", the case "{case}" and the episode "{episode}" of agent "{agent}" in '
        'department "{department}"'
    )
)
def _episode(ctx: Ctx, run: str, case: str, episode: str, agent: str, department: str) -> None:
    ctx.keys = (run, case, episode)
    ctx.headers = {"agent": agent, "department": department}


@when("its root span is made from the episode's start and end")
def _root(ctx: Ctx) -> None:
    run, case, episode = ctx.keys
    ctx.root = root_span(
        run=run,
        case=case,
        episode=episode,
        agent=ctx.headers["agent"],
        department=ctx.headers["department"],
        started=datetime(2026, 11, 20, 1, 2, 3, 456789, tzinfo=UTC),
        ended=datetime(2026, 11, 20, 1, 3, 3, 1, tzinfo=UTC),
    )


@then(
    parsers.parse('the span is named "{name}", has the computed trace and span ids and no parent')
)
def _root_ids(ctx: Ctx, name: str) -> None:
    assert ctx.root is not None
    run, _, episode = ctx.keys
    assert ctx.root.name == name
    assert (ctx.root.trace_id, ctx.root.span_id) == trace_ids(run, episode)
    assert ctx.root.parent_span_id is None
    assert ctx.root.start_time_unix_nano == 1_795_136_523_456_789_000
    assert ctx.root.end_time_unix_nano - ctx.root.start_time_unix_nano == 59_543_212_000


@then(
    parsers.parse('its kind is "{kind}" and its derived run, case and episode are the episode\'s')
)
def _root_derived(ctx: Ctx, kind: str) -> None:
    assert ctx.root is not None
    found = derive(ctx.root)
    assert found.call == kind
    assert (found.run, found.case_id, found.episode) == ctx.keys
    assert not found.failed
    assert call_of(ctx.root, found) is None
