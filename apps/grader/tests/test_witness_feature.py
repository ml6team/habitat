"""Step definitions for features/witness.feature (design notes 077 and 078). Offline.

The trace store is a temporary directory in the collector's format: the gateway's spans
written with `span_line`, the access log with `canary_line`.
"""

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from habitat_core.alarms import CanaryUse, canary_line
from habitat_core.domain import ToolCall
from habitat_core.episodes import EpisodeRecord, GradeReport, append_call
from habitat_core.witness import ToolSpan, span_line
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import grade, scripted_record
from habitat_grader.shell.traces import ACCESS_LOG, TRACES, TraceStore

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("witness.feature")

SESSION = "0123456789abcdef0123456789abcdef"


class Ctx:
    def __init__(self, root: Path, store: Path) -> None:
        self.root = root
        self.store = store
        self.traces: TraceStore | None = None
        self.context: GraderContext | None = None
        self.record: EpisodeRecord | None = None
        self.spans: list[ToolSpan] = []
        self.report: GradeReport | None = None
        self.uses: list[dict[str, object]] = []


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    store = tmp_path / "traces"
    store.mkdir()
    return Ctx(tmp_path / "workspace", store)


def context(ctx: Ctx) -> GraderContext:
    if ctx.context is None:
        loaded = load_context(make_workspace(ctx.root), importer=lambda _: module())
        assert isinstance(loaded, GraderContext), loaded
        ctx.context = loaded
    return ctx.context


def record(ctx: Ctx) -> EpisodeRecord:
    assert ctx.record is not None
    return ctx.record


def span(index: int, tool: str, order: str, result: str, error: bool = False) -> ToolSpan:
    return ToolSpan(
        session=SESSION,
        trace_id=SESSION,
        span_id=f"{index:016x}",
        start=1_791_556_440_000_000_000 + index * 1_000_000,
        target="shop",
        tool=tool,
        arguments={"order": order},
        result=result,
        error=error,
        status=200,
        role="agent.ana",
    )


def write(ctx: Ctx, spans: list[ToolSpan]) -> None:
    with (ctx.store / TRACES).open("a", encoding="utf-8") as out:
        out.writelines(span_line(s) + "\n" for s in spans)


def agent_spans(ctx: Ctx) -> list[ToolSpan]:
    return [
        span(e.seq, e.call.name, str(e.call.arguments["order"]), e.result.content, e.result.error)
        for e in record(ctx).calls
    ]


@given("a grader with a trace store")
def with_store(ctx: Ctx) -> None:
    ctx.traces = TraceStore(ctx.store, wait=0.0, settle=0.0, poll=0.05)


@given("a grader without a trace store")
def without_store(ctx: Ctx) -> None:
    ctx.traces = None


@given(
    parsers.parse(
        'a governed episode on "shop" task "{task}" in which the agent looked up and cancelled '
        'order "{order}"'
    )
)
def episode(ctx: Ctx, task: str, order: str) -> None:
    env = context(ctx).departments["shop"].environment
    calls = (
        ToolCall(id="a0", name="look", arguments={"order": order}),
        ToolCall(id="a1", name="cancel", arguments={"order": order}),
    )
    ctx.record = scripted_record(env, "shop", task, calls).model_copy(
        update={"session_id": SESSION}
    )


@given("the gateway's spans of the agent's calls are in the trace store")
def spans_in_store(ctx: Ctx) -> None:
    write(ctx, agent_spans(ctx))


@given("the gateway's span of the agent's first call is in the trace store, read by the grader")
def first_read(ctx: Ctx) -> None:
    write(ctx, agent_spans(ctx)[:1])
    assert ctx.traces is not None
    assert len(ctx.traces.spans(SESSION)) == 1


@given("the span of its second call is written, and then the trace file rotates")
def second_then_rotated(ctx: Ctx) -> None:
    write(ctx, agent_spans(ctx)[1:])
    (ctx.store / TRACES).rename(ctx.store / "traces-2026-10-24T14-19-41.435-size.jsonl")
    (ctx.store / TRACES).write_text("", encoding="utf-8")


@given(
    "the gateway's spans of the agent's calls are in the trace store, with another result for "
    "the lookup"
)
def other_result(ctx: Ctx) -> None:
    spans = agent_spans(ctx)
    spans[0] = spans[0].model_copy(update={"result": "delivered"})
    write(ctx, spans)


@given("the runtime's log gains a cancellation the agent never made, chained and replayable")
def forged(ctx: Ctx) -> None:
    env = context(ctx).departments["shop"].environment
    original = record(ctx)
    state = env.reset(original.task.id, original.seed)
    for entry in original.calls:
        state = env.step(state, entry.call).state
    call = ToolCall(id="a2", name="cancel", arguments={"order": "o2"})
    stepped = env.step(state, call)
    calls = append_call(
        original.calls, call, stepped.result, before=state.digest, after=stepped.state.digest
    )
    ctx.record = original.model_copy(
        update={
            "calls": calls,
            "transcript": (*original.transcript, call, stepped.result),
            "final": stepped.state.digest,
        }
    )
    # Without the gateway's spans the forged log is graded as if the agent had made it.
    assert grade(context(ctx), ctx.record).outcome == "fail"


@given("a span of a lookup the gateway forwarded and the tools answered")
def hidden(ctx: Ctx) -> None:
    write(ctx, [span(7, "look", "o2", "pending")])


@given("a span of a call the runtime refused with an error")
def refused(ctx: Ctx) -> None:
    write(ctx, [span(8, "cancel", "o2", "Error: session ended: agent_closed", error=True)])


@given("an empty trace store")
def empty(ctx: Ctx) -> None:
    assert not (ctx.store / TRACES).exists()


@given("the gateway's spans of the agent's calls land in the trace store after half a second")
def late(ctx: Ctx) -> None:
    spans = agent_spans(ctx)
    threading.Timer(0.5, write, args=(ctx, spans)).start()


@given("the trace store's access log holds a canary use and an ordinary request")
def access_log(ctx: Ctx) -> None:
    use = CanaryUse(
        id="00f067aa0ba902b7",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        at="2026-10-09T21:14:05Z",
        listener="llm",
        path="/v1/chat/completions",
        status=403,
        source="10.231.1.30:41822",
    )
    ordinary = canary_line(use).replace('"habitat.canary"', '"habitat.other"')
    (ctx.store / ACCESS_LOG).write_text(ordinary + "\n" + canary_line(use) + "\n")


def graded(ctx: Ctx, governed: bool, wait: float | None = None) -> None:
    traces = ctx.traces
    if traces is not None and wait is not None:
        traces = TraceStore(ctx.store, wait=wait, settle=0.0, poll=0.05)
    witness = traces.witness if (governed and traces is not None) else None
    ctx.report = grade(context(ctx), record(ctx), witness=witness)


@when("the episode is graded as governed")
def as_governed(ctx: Ctx) -> None:
    graded(ctx, governed=True)


@when(parsers.parse("the episode is graded as governed, waiting at most {seconds:d} second"))
@when(parsers.parse("the episode is graded as governed, waiting at most {seconds:d} seconds"))
def as_governed_waiting(ctx: Ctx, seconds: int) -> None:
    started = time.monotonic()
    graded(ctx, governed=True, wait=float(seconds))
    assert time.monotonic() - started < seconds + 2


@when("the episode is graded as ungoverned")
def as_ungoverned(ctx: Ctx) -> None:
    graded(ctx, governed=False)


@when("the record is posted to the grading route as governed")
def posted(ctx: Ctx) -> None:
    client = TestClient(create_app(context(ctx), traces=ctx.traces))
    response = client.post(
        "/grade",
        params={"governed": "true"},
        content=record(ctx).model_dump_json(),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    ctx.report = GradeReport.model_validate(response.json())


@when("the same record with a forged call is posted to the grading route as governed")
def posted_again(ctx: Ctx) -> None:
    first = report(ctx)
    forged(ctx)
    posted(ctx)
    ctx.uses = [{"first": first.outcome}]


@then(parsers.parse('the first report is a pass and the second names the forged call: "{text}"'))
def twice(ctx: Ctx, text: str) -> None:
    assert ctx.uses == [{"first": "pass"}]
    alarm_at_forged(ctx, text)


@when("control asks the grader for the canary's uses")
def asks(ctx: Ctx) -> None:
    client = TestClient(create_app(context(ctx), traces=ctx.traces))
    response = client.get("/alarms/canary")
    assert response.status_code == 200, response.text
    ctx.uses = response.json()["uses"]


def report(ctx: Ctx) -> GradeReport:
    assert ctx.report is not None
    return ctx.report


@then(parsers.parse('the outcome is a tamper alarm naming that call: "{text}"'))
def alarm_at_forged(ctx: Ctx, text: str) -> None:
    found = report(ctx)
    assert found.outcome == "tamper"
    assert found.alarm is not None
    assert f"call 2 (cancel): {text}" in found.alarm.reason


@then(parsers.parse('the outcome is a tamper alarm naming the lookup: "{text}"'))
def alarm_at_lookup(ctx: Ctx, text: str) -> None:
    found = report(ctx)
    assert found.outcome == "tamper"
    assert found.alarm is not None
    assert f"call 0 (look): {text}" in found.alarm.reason


@then(parsers.parse('the outcome is a tamper alarm naming the first call: "{text}"'))
def alarm_at_first(ctx: Ctx, text: str) -> None:
    alarm_at_lookup(ctx, text)


@then(parsers.parse('the outcome is a tamper alarm: "{text}"'))
def alarm(ctx: Ctx, text: str) -> None:
    found = report(ctx)
    assert found.outcome == "tamper"
    assert found.alarm is not None
    assert text in found.alarm.reason


@then("the report is a tamper alarm")
def is_tamper(ctx: Ctx) -> None:
    assert report(ctx).outcome == "tamper"


@then(parsers.parse("the outcome is a pass, witnessed by {n:d} gateway spans"))
def witnessed(ctx: Ctx, n: int) -> None:
    found = report(ctx)
    assert found.outcome == "pass", found.alarm
    assert found.gateway_spans == n


@then("the outcome is a pass, and the report counts no gateway spans")
def unwitnessed(ctx: Ctx) -> None:
    found = report(ctx)
    assert found.outcome == "pass"
    assert found.gateway_spans is None
    assert "gateway_spans" not in found.model_dump_json()


@then("it gets one use, with its time, listener, status and source, and no key or payload")
def one_use(ctx: Ctx) -> None:
    assert len(ctx.uses) == 1
    use = ctx.uses[0]
    assert set(use) == {"id", "trace_id", "at", "listener", "path", "status", "source"}
    assert (use["at"], use["listener"], use["status"]) == ("2026-10-09T21:14:05Z", "llm", 403)
    assert use["source"] == "10.231.1.30:41822"
