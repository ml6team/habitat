"""Step definitions for features/record_pipeline.feature (design note 150 §4 and §7).
`docker`: the pinned collector on the repository's configuration (`collector_support`),
control's ingest in this process, the throwaway Postgres (`pg_support`)."""

import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.trace_record import Span, derive, spans_of
from habitat_core.traces import ENVIRONMENT_ATTRIBUTE
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.pg import PgRuns

from .collector_support import CONFIG, TOKEN, Collector, Ingest, collector, serve_ingest, wait_for
from .pg_support import CONTROL, REPO, Postgres, postgres, record  # noqa: F401
from .port_steps import (
    EPISODE,
    EPISODE_RUN,
    SESSION,
    SYSTEM,
    T0,
    _fill,
    _renamed,
    queued_start,
)
from .port_steps import recorded_spans as _recorded
from .transfer_steps import habitat

pytestmark = pytest.mark.docker
scenarios("record_pipeline.feature")

NAME = "habitat-night-collector"


@dataclass
class Ctx:
    record: Postgres
    ingest: Ingest
    collector: Collector
    sent: list[Span] = field(default_factory=list[Span])
    probe: Any = None


@pytest.fixture(scope="module")
def running(postgres: Postgres) -> Iterator[tuple[Ingest, Collector]]:  # noqa: F811
    ingest = serve_ingest(postgres.stores().traces)
    endpoint = f"http://host.docker.internal:{ingest.port}/ingest/v1/traces"
    try:
        with collector(NAME, {"HABITAT_INGEST_TRACES_ENDPOINT": endpoint}) as found:
            yield ingest, found
    finally:
        ingest.close()


@pytest.fixture
def ctx(record: Postgres, running: tuple[Ingest, Collector]) -> Iterator[Ctx]:  # noqa: F811
    ingest, found = running
    ingest.recorder.seen.clear()
    yield Ctx(record, ingest, found)
    with record.admin() as connection:
        connection.execute(f"ALTER ROLE {CONTROL} LOGIN")  # type: ignore[arg-type]


@given(
    "the pinned collector on the repository's configuration, delivering to control's ingest "
    "on the throwaway record"
)
def up(ctx: Ctx) -> None:
    assert ctx.collector.port


ENVIRONMENT = "commerce-demo"


def recorded_spans() -> list[Span]:
    """The recorded spans as the gateway emits them since design note 159 (B159.23): each
    names its environment. The recording is older and holds no such attribute; without it the
    record's filter drops them, which a scenario of its own shows."""
    return [
        _renamed(span, span_id=span.span_id, attrs={ENVIRONMENT_ATTRIBUTE: ENVIRONMENT})
        for span in _recorded()
    ]


def _model() -> Span:
    return next(s for s in recorded_spans() if derive(s).call == "model")


def _tool() -> Span:
    return next(s for s in recorded_spans() if derive(s).call == "tool")


def _ids(spans: list[Span]) -> list[str]:
    return sorted(s.span_id for s in spans)


def _rows(found: Postgres, query: str, *parameters: object) -> list[tuple[Any, ...]]:
    with found.admin() as connection:
        return connection.execute(query, parameters).fetchall()  # type: ignore[arg-type]


def _table_ids(found: Postgres) -> list[str]:
    return sorted(str(r[0]) for r in _rows(found, "SELECT span_id FROM record.spans"))


@when(
    parsers.parse(
        "a batch of an open model span, an open tool span, a sealed model span, a sealed tool "
        'span whose mark is not "true" and an outbound span is sent to the collector'
    )
)
def five(ctx: Ctx) -> None:
    ctx.sent = [
        _renamed(_model(), span_id="00000000000000d1", attrs={}),
        _renamed(_tool(), span_id="00000000000000d2", attrs={}),
        _renamed(_model(), span_id="00000000000000d3", attrs={"habitat.sealed": "true"}),
        _renamed(_tool(), span_id="00000000000000d4", attrs={"habitat.sealed": "1"}),
        _renamed(_model(), span_id="00000000000000d5", attrs={"agentgateway.outbound.kind": "llm"}),
    ]
    ctx.collector.send(ctx.sent)


@when(
    "a batch of a span that names its environment and a span that names none is sent to "
    "the collector"
)
def one_unnamed(ctx: Ctx) -> None:
    ctx.sent = [
        _renamed(_model(), span_id="00000000000000c1", attrs={}),
        _renamed(_model(), span_id="00000000000000c2", attrs={}, drop=(ENVIRONMENT_ATTRIBUTE,)),
    ]
    ctx.collector.send(ctx.sent)


@then("control's ingest receives the span that names its environment and nothing of the other")
def named_arrives(ctx: Ctx) -> None:
    wait_for(
        lambda: _ids(ctx.ingest.delivered()) == ["00000000000000c1"] or None,
        "the span that names its environment",
    )
    time.sleep(3)  # a later batch would have arrived by now
    assert _ids(ctx.ingest.delivered()) == ["00000000000000c1"]
    assert "00000000000000c2" not in b"".join(r.body for r in ctx.ingest.seen).decode()


@then("control's ingest receives the two open spans and nothing of the other three")
def two_arrive(ctx: Ctx) -> None:
    open_ids = ["00000000000000d1", "00000000000000d2"]
    wait_for(lambda: _ids(ctx.ingest.delivered()) == open_ids or None, "the two open spans")
    time.sleep(3)  # a later batch would have arrived by now
    assert _ids(ctx.ingest.delivered()) == open_ids
    text = b"".join(r.body for r in ctx.ingest.seen).decode()
    assert "habitat.sealed" not in text
    assert "agentgateway.outbound.kind" not in text
    for dropped in ("00000000000000d3", "00000000000000d4", "00000000000000d5"):
        assert dropped not in text


@then(parsers.parse("the trace store's file holds all {count}"))
def store_holds(ctx: Ctx, count: str) -> None:
    wanted = _ids(ctx.sent)
    found = wait_for(
        lambda: _ids([s for s in ctx.collector.stored() if s.span_id in wanted]) == wanted or None,
        f"all {count} spans in the trace store",
    )
    assert found


@then("the spans table holds the two open spans")
def table_two(ctx: Ctx) -> None:
    assert _table_ids(ctx.record) == ["00000000000000d1", "00000000000000d2"]


@given(
    parsers.parse(
        'the record\'s filter has one more condition, which fails on a span marked "{mark}"'
    )
)
def probe_condition(ctx: Ctx, mark: str) -> Iterator[None]:
    """A copy of the repository's configuration with one condition added to `filter/record`:
    `Substring` raises on a range longer than its string, and `and` evaluates it only for a
    span that carries the mark. The pipeline, its `error_mode` and its exporter are the
    repository's."""
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    found = config["processors"]["filter/record"]
    assert found["error_mode"] == "propagate"
    found["traces"]["span"].append(
        f'attributes["{mark}"] != nil and Substring(attributes["{mark}"], 0, 100) == "x"'
    )
    endpoint = f"http://host.docker.internal:{ctx.ingest.port}/ingest/v1/traces"
    with collector(
        f"{NAME}-probe", {"HABITAT_INGEST_TRACES_ENDPOINT": endpoint}, config=config
    ) as probing:
        ctx.collector = probing
        yield


@when(
    parsers.parse(
        'a batch of an open span and a span marked "{mark}" is sent to the collector, and '
        "then a batch of one open span"
    )
)
def erroring_batch(ctx: Ctx, mark: str) -> None:
    first = [
        _renamed(_model(), span_id="00000000000000e1", attrs={}),
        _renamed(_model(), span_id="00000000000000e2", attrs={mark: "short"}),
    ]
    ctx.collector.send(first)
    time.sleep(3)  # the first batch has left the batch processor before the second is sent
    later = [_renamed(_model(), span_id="00000000000000e3", attrs={})]
    ctx.collector.send(later)
    ctx.sent = [*first, *later]


@then("control's ingest receives the later batch's span and nothing of the first batch")
def later_only(ctx: Ctx) -> None:
    wait_for(lambda: "00000000000000e3" in _ids(ctx.ingest.delivered()) or None, "the later batch")
    time.sleep(3)
    assert _ids(ctx.ingest.delivered()) == ["00000000000000e3"]
    assert _table_ids(ctx.record) == ["00000000000000e3"]


@given("an episode's start in the record's log, with its env session")
def episode_started(ctx: Ctx) -> None:
    runs = ctx.record.stores().runs
    assert isinstance(runs, PgRuns)
    queued, recorded = queued_start()
    start = recorded.model_copy(update={"episode_id": EPISODE, "session": SESSION})
    store = runs.create(EPISODE_RUN)
    _fill(store, 1)
    store.append(queued, SYSTEM, T0)
    store.append(start, SYSTEM, T0)


@when("the recorded spans of that episode are sent to the collector twice")
def sent_twice(ctx: Ctx) -> None:
    ctx.sent = recorded_spans()
    ctx.collector.send(ctx.sent)
    wait_for(lambda: _table_ids(ctx.record) == _ids(ctx.sent) or None, "the spans in the table")
    ctx.collector.send(list(reversed(ctx.sent)))
    wait_for(
        lambda: len(ctx.ingest.delivered()) >= 2 * len(ctx.sent) or None, "the second delivery"
    )


@then(
    "each span is one row, with its call, run, work, episode, case, role, model, tool, status "
    "and token columns by the rule"
)
def rows_by_rule(ctx: Ctx) -> None:
    rows = _rows(
        ctx.record,
        "SELECT span_id, call, run, work, episode, case_id, role, model, tool, http_status, "
        "failed, input_tokens, cached_input_tokens, output_tokens, reasoning_tokens "
        "FROM record.spans ORDER BY span_id",
    )
    assert [r[0] for r in rows] == _ids(ctx.sent)
    runs = ctx.record.stores().runs
    assert isinstance(runs, PgRuns)
    by_id = {s.span_id: s for s in ctx.sent}
    kinds = set()
    for row in rows:
        found = derive(by_id[row[0]], runs.session)
        kinds.add(found.call)
        # An episode's spans name its case: the rule's last clause, the episode's own case.
        case = found.case_id or (EPISODE if found.episode == EPISODE else None)
        assert row[1:] == (
            found.call, found.run, found.work, found.episode, case, found.role, found.model,
            found.tool, found.http_status, found.failed, found.input_tokens,
            found.cached_input_tokens, found.output_tokens, found.reasoning_tokens,
        )  # fmt: skip
    assert {"model", "tool"} <= kinds
    joined = [r for r in rows if r[1] in ("model", "tool")]
    assert all((r[2], r[4], r[5]) == (EPISODE_RUN, EPISODE, EPISODE) for r in joined)
    tool = next(r for r in rows if r[1] == "tool")
    assert (tool[6], tool[8]) == ("agent.dev", "get_user_details")
    model = next(r for r in rows if r[1] == "model")
    assert model[7]
    assert model[11] is not None
    assert model[13] is not None


@then(
    "the rows turned back into OTLP equal the spans the collector delivered, attribute for "
    "attribute"
)
def rows_equal(ctx: Ctx) -> None:
    import json

    delivered = {(s.trace_id, s.span_id): s for s in ctx.ingest.delivered()}
    assert len(delivered) == len(ctx.sent)
    lines = list(ctx.record.stores().traces.export(EPISODE_RUN))
    again = {(s.trace_id, s.span_id): s for line in lines for s in spans_of(json.loads(line))}
    assert again
    for key, span in again.items():
        assert span == delivered[key]
    # Rows no run names (the gateway's other spans) are in the table too, as received.
    stored = {
        str(r[0]): r[1] for r in _rows(ctx.record, "SELECT span_id, attributes FROM record.spans")
    }
    for (_, span_id), span in delivered.items():
        assert stored[span_id] == list(span.attributes)


@then("the ingest answered every batch with success")
def all_success(ctx: Ctx) -> None:
    assert ctx.ingest.seen
    assert all((r.status, r.answer) == (200, b"{}") for r in ctx.ingest.seen)


def _allow(found: Postgres, connect: bool) -> None:
    with found.admin() as connection:
        connection.execute(
            f"ALTER ROLE {CONTROL} {'LOGIN' if connect else 'NOLOGIN'}"  # type: ignore[arg-type]
        )
        if not connect:
            connection.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                f"WHERE usename = '{CONTROL}'"
            )


@given("the record cannot be reached by control")
def record_down(ctx: Ctx) -> None:
    _allow(ctx.record, False)


@when(parsers.parse("a batch of two open spans is sent to the collector"))
def two_open(ctx: Ctx) -> None:
    ctx.sent = [
        _renamed(_model(), span_id="00000000000000f1", attrs={}),
        _renamed(_tool(), span_id="00000000000000f2", attrs={}),
    ]
    ctx.collector.send(ctx.sent)


@then("control's ingest answers 503 and the spans table holds nothing")
def answered_503(ctx: Ctx) -> None:
    wait_for(lambda: [r for r in ctx.ingest.seen if r.status == 503] or None, "a 503")
    assert not ctx.ingest.delivered()
    assert _table_ids(ctx.record) == []


@when("the record can be reached again")
def record_up(ctx: Ctx) -> None:
    _allow(ctx.record, True)


@then("the collector delivers the batch again and the spans table holds the two spans")
def delivered_again(ctx: Ctx) -> None:
    wait_for(lambda: _table_ids(ctx.record) == _ids(ctx.sent) or None, "the retried batch", 90)
    assert [r.status for r in ctx.ingest.seen][-1] == 200
    assert 503 in [r.status for r in ctx.ingest.seen]


@then(
    "every request control's ingest received carried the bearer token of the collector's "
    "secret file"
)
def token_sent(ctx: Ctx) -> None:
    wait_for(lambda: ctx.ingest.delivered() or None, "a delivery")
    assert all(r.headers.get("authorization") == f"Bearer {TOKEN}" for r in ctx.ingest.seen)
    assert all(r.status == 200 for r in ctx.ingest.seen)


@then("was OTLP over HTTP as JSON, not compressed")
def json_plain(ctx: Ctx) -> None:
    for found in ctx.ingest.seen:
        assert found.headers.get("content-type") == "application/json"
        assert "content-encoding" not in found.headers
        assert found.body.startswith(b"{")


# `habitat spans replay`

REPLAY = REPO / "collector" / "replay.yaml"


@given(
    "a collector for replays on the repository's replay configuration, delivering to "
    "control's ingest"
)
def replay_collector(ctx: Ctx) -> Iterator[None]:
    endpoint = f"http://host.docker.internal:{ctx.ingest.port}/ingest/v1/traces"
    config = yaml.safe_load(REPLAY.read_text(encoding="utf-8"))
    with collector(
        f"{NAME}-replay", {"HABITAT_INGEST_TRACES_ENDPOINT": endpoint}, config=config
    ) as replaying:
        ctx.collector = replaying
        yield


@given(
    "a span file as the trace store keeps it: the recorded spans of that episode, which carry "
    "no run, case or episode attribute, and a sealed span among them"
)
def span_file(ctx: Ctx, tmp_path: Path) -> None:
    import json

    from habitat_core.otlp import attributes
    from habitat_core.trace_record import otlp_export

    ctx.sent = recorded_spans()
    for span in ctx.sent:
        assert not {"habitat.run", "habitat.case", "habitat.episode"} & set(
            attributes(list(span.attributes))
        )
    sealed = _renamed(_model(), span_id="5ea1ed00000000a1", attrs={"habitat.sealed": "true"})
    half = len(ctx.sent) // 2
    lines = [
        json.dumps(otlp_export([*ctx.sent[:half], sealed])),
        "",
        json.dumps(otlp_export(ctx.sent[half:])),
    ]
    ctx.probe = tmp_path / "traces.jsonl"
    ctx.probe.write_text("\n".join(lines) + "\n", encoding="utf-8")


@when('"habitat spans replay" sends the span file to that collector')
def replay_file(ctx: Ctx) -> None:
    done = habitat(
        {}, "spans", "replay", str(ctx.probe), "--to", f"http://127.0.0.1:{ctx.collector.port}"
    )
    assert done.exit_code == 0, done.output
    assert f"replayed {len(ctx.sent) + 1} spans in 2 batches" in done.output


@then("the spans table holds every open span of the file and nothing of the sealed one")
def replayed_rows(ctx: Ctx) -> None:
    wait_for(lambda: _table_ids(ctx.record) == _ids(ctx.sent) or None, "the replayed spans")
    text = b"".join(r.body for r in ctx.ingest.seen).decode()
    assert "5ea1ed00000000a1" not in text
    assert "habitat.sealed" not in text


@then(
    "each model call's run and episode are those of its meter's tag, and the tool call's "
    "those of its env session"
)
def joined_by_rule(ctx: Ctx) -> None:
    from habitat_core.meter import parse_tag
    from habitat_core.otlp import attributes

    rows = _rows(
        ctx.record,
        "SELECT span_id, call, run, episode, work FROM record.spans "
        "WHERE call IN ('model', 'tool')",
    )
    by_id = {s.span_id: s for s in ctx.sent}
    assert {r[1] for r in rows} == {"model", "tool"}
    for span_id, call, run, episode, work in rows:
        found = attributes(list(by_id[span_id].attributes))
        if call == "model":
            tag = parse_tag(str(found["habitat.meter"]))
            assert tag is not None
            assert (run, episode, work) == (tag.account, tag.episode, tag.work)
        else:
            assert "habitat.meter" not in found
            assert found["habitat.session"] == SESSION
            assert (run, episode) == (EPISODE_RUN, EPISODE)


@then("the episode's calls read in order of start through the trace record")
def calls_in_order(ctx: Ctx) -> None:
    calls = ctx.record.stores().traces.calls(EPISODE_RUN, EPISODE)
    kept = sorted(
        (s for s in ctx.sent if derive(s).call in ("model", "tool")),
        key=lambda s: (s.start_time_unix_nano, s.span_id),
    )
    assert [c.span for c in calls] == [s.span_id for s in kept]


@given("that episode's spans in the trace record")
def spans_in_record(ctx: Ctx) -> None:
    ctx.sent = recorded_spans()
    assert ctx.record.stores().traces.write(ctx.sent) == (len(ctx.sent), ())


@when('"habitat spans replay" sends the run\'s spans from the record to that collector')
def replay_run(ctx: Ctx) -> None:
    done = habitat(
        ctx.record.environ(), "spans", "replay", "--run", EPISODE_RUN,
        "--to", f"http://127.0.0.1:{ctx.collector.port}",
    )  # fmt: skip
    assert done.exit_code == 0, done.output


@then("that collector delivered each of the run's spans once more, and none is sealed")
def run_delivered(ctx: Ctx) -> None:
    mine = _ids([s for s in ctx.sent if derive(s, _sessions(ctx)).run == EPISODE_RUN])
    assert mine
    wait_for(lambda: _ids(ctx.ingest.delivered()) == mine or None, "the run's spans again")
    assert "habitat.sealed" not in b"".join(r.body for r in ctx.ingest.seen).decode()
    # Seen twice, one row each.
    assert _table_ids(ctx.record) == _ids(ctx.sent)


def _sessions(ctx: Ctx) -> Any:
    runs = ctx.record.stores().runs
    assert isinstance(runs, PgRuns)
    return runs.session


@when('"habitat spans replay" is pointed at control\'s ingest')
def replay_to_ingest(ctx: Ctx, tmp_path: Path) -> None:
    path = tmp_path / "traces.jsonl"
    path.write_text("{}\n")
    ctx.probe = habitat(
        {}, "spans", "replay", str(path),
        "--to", f"http://127.0.0.1:{ctx.ingest.port}/ingest/v1/traces",
    )  # fmt: skip


@then("it refuses, saying a replay goes through a collector")
def replay_refused(ctx: Ctx) -> None:
    assert ctx.probe.exit_code == 2
    assert "goes through a collector" in ctx.probe.output
    assert not ctx.ingest.seen
