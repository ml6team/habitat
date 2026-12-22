"""Step definitions for features/workbench_trace.feature (design note 150 §5 and §6)."""

from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.traces import session_trace

from .workbench_world import (
    LOOPS,
    RUN_A,
    SEALED_EPISODE,
    TRACED,
    TRACED_RUN,
    World,
    world,
)

scenarios("workbench_trace.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

TRACE = f"/api/episodes/{TRACED}/trace?run={TRACED_RUN}"
TRACED_CASE = "shopping_trip~j5361c007#87"


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.client: TestClient | None = None
        self.answers: list[Any] = []
        self.trace: t.SessionTrace | None = None
        self.first: t.SessionTrace | None = None
        self.since: t.SessionTrace | None = None
        self.case: t.CaseTrace | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _world(ctx: Ctx) -> World:
    assert ctx.world is not None
    return ctx.world


def _client(ctx: Ctx) -> TestClient:
    if ctx.client is None:
        ctx.client = _world(ctx).client()
    return ctx.client


def _trace(ctx: Ctx, query: str = "") -> t.SessionTrace:
    answer = _client(ctx).get(TRACE + query)
    assert answer.status_code == 200, answer.text
    return t.SessionTrace.model_validate(answer.json())


def _calls(trace: t.SessionTrace) -> list[t.Call]:
    return [call for turn in trace.turns for call in turn.calls]


def _held(ctx: Ctx) -> t.SessionTrace:
    assert ctx.trace is not None
    return ctx.trace


@given("a record in which a run holds an episode on the sealed split")
@given("the recorded experiment with one traced session")
def _record(ctx: Ctx) -> None:
    ctx.world = world()


@given("the recorded experiment served without its spans")
def _no_spans(ctx: Ctx) -> None:
    ctx.world = world(spans=False)


@given("the recorded experiment with a trace record that cannot be reached")
def _down(ctx: Ctx) -> None:
    ctx.world = world(down=True)


@when("the sealed episode's trace and one of its calls are asked of its run")
def _sealed(ctx: Ctx) -> None:
    client = _client(ctx)
    ctx.answers = [
        client.get(f"/api/episodes/{SEALED_EPISODE}/trace?run={RUN_A}"),
        client.get(f"/api/episodes/{SEALED_EPISODE}/trace?run={RUN_A}&payload=1"),
        client.get(f"/api/episodes/{SEALED_EPISODE}/trace/0000000000000001?run={RUN_A}"),
    ]


@then("every answer is 404")
def _refused(ctx: Ctx) -> None:
    assert ctx.answers
    assert {a.status_code for a in ctx.answers} == {404}


@then("no archive and no call was read")
def _nothing(ctx: Ctx) -> None:
    assert _world(ctx).asked.archives == []
    assert _world(ctx).asked.traces == []


@when("the traced episode's trace is asked of another run and of a name that is no run")
def _elsewhere(ctx: Ctx) -> None:
    client = _client(ctx)
    ctx.answers = [
        client.get(f"/api/episodes/{TRACED}/trace?run={LOOPS[0]}"),
        client.get(f"/api/episodes/{TRACED}/trace?run=no-such-run"),
        # Without a name the followed run answers, and it does not hold the episode.
        client.get(f"/api/episodes/{TRACED}/trace"),
    ]


@when("a call that is not in the session is asked")
def _no_call(ctx: Ctx) -> None:
    ctx.answers = [
        _client(ctx).get(f"/api/episodes/{TRACED}/trace/ffffffffffffffff?run={TRACED_RUN}")
    ]


@when("the traced session's trace is asked")
def _ask(ctx: Ctx) -> None:
    ctx.trace = _trace(ctx)


@then("it is recorded, and its turns are numbered from 1 in the order their calls started")
def _turns(ctx: Ctx) -> None:
    trace = _held(ctx)
    assert (trace.run, trace.episode, trace.recorded, trace.playing) == (
        TRACED_RUN,
        TRACED,
        True,
        False,
    )
    assert [turn.turn for turn in trace.turns] == list(range(1, len(trace.turns) + 1))
    calls = _calls(trace)
    # 27 model calls and one tool call were recorded for the session.
    assert len(calls) == 28
    opened = [turn.calls[0].started_at for turn in trace.turns]
    assert opened == sorted(opened)
    assert trace.next_after is not None
    assert trace.next_after.isdigit()


@then("the customer's turns are marked, and an agent's turn names the agent and its part")
def _speakers(ctx: Ctx) -> None:
    turns = _held(ctx).turns
    assert (turns[0].speaker, turns[0].agent) == ("customer", None)
    assert (turns[1].speaker, turns[1].agent, turns[1].part) == ("agent", "dev", "triage")
    assert sum(turn.speaker == "customer" for turn in turns) == 9
    for turn in turns:
        roles = {call.role for call in turn.calls if call.kind == "model"}
        if turn.speaker == "customer":
            assert roles == {"customer.airline"}
        else:
            assert roles <= {"agent.dev.triage", "agent.dev.resolve"}
            assert turn.part in ("triage", "resolve")


@then("a failed attempt is folded under the answered call of the same role")
def _attempt(ctx: Ctx) -> None:
    folded = [turn for turn in _held(ctx).turns if any(call.failed for call in turn.calls)]
    assert len(folded) == 1
    models = [call for call in folded[0].calls if call.kind == "model"]
    assert [call.failed for call in models] == [True, False]
    assert {call.role for call in models} == {"agent.dev.resolve"}
    assert not folded[0].failed


@then("a tool call follows its agent's model call, with its title and whether it can be undone")
def _tool(ctx: Ctx) -> None:
    turn = next(t_ for t_ in _held(ctx).turns if any(c.kind == "tool" for c in t_.calls))
    assert [call.kind for call in turn.calls] == ["model", "tool"]
    tool = turn.calls[1]
    assert (turn.agent, tool.role, tool.tool) == ("dev", "agent.dev", "get_user_details")
    assert tool.title == "Get the details of a user, including their reservations"
    assert tool.undoable is True
    assert all(call.title is None for call in _calls(_held(ctx)) if call.kind == "model")


@then("the totals per role equal the sums of that role's model calls")
def _totals(ctx: Ctx) -> None:
    trace = _held(ctx)
    calls = [call for call in _calls(trace) if call.kind == "model"]
    assert [total.role for total in trace.totals] == [
        "agent.dev.resolve",
        "agent.dev.triage",
        "customer.airline",
    ]
    for total in trace.totals:
        mine = [call for call in calls if call.role == total.role]
        assert total.calls == len(mine)
        assert total.input_tokens == sum(call.input_tokens or 0 for call in mine)
        assert total.cached_input_tokens == sum(call.cached_input_tokens or 0 for call in mine)
        assert total.output_tokens == sum(call.output_tokens or 0 for call in mine)
        assert total.reasoning_tokens == sum(call.reasoning_tokens or 0 for call in mine)
        assert total.seconds == pytest.approx(sum(call.seconds for call in mine), abs=0.01)  # pyright: ignore[reportUnknownMemberType]
    assert [total.calls for total in trace.totals] == [17, 1, 9]


@then("it is complete: the record holds the answered model calls the archive counted")
def _complete(ctx: Ctx) -> None:
    assert _held(ctx).complete is True


@then("no call holds what it was sent or what it answered")
def _no_payload(ctx: Ctx) -> None:
    assert all(call.sent is None and call.answered is None for call in _calls(_held(ctx)))


@when("the traced session's trace is asked with its payloads")
def _with_payloads(ctx: Ctx) -> None:
    ctx.first = _held(ctx)
    ctx.trace = _trace(ctx, "&payload=1")


@then("every answered model call holds what it was sent and what it answered")
def _payloads(ctx: Ctx) -> None:
    calls = _calls(_held(ctx))
    answered = [call for call in calls if call.kind == "model" and not call.failed]
    assert len(answered) == 26
    assert all(call.sent and call.answered for call in answered)
    tool = next(call for call in calls if call.kind == "tool")
    assert tool.sent is not None
    assert "kofi_verbeek_3668" in tool.sent
    assert tool.answered
    # Apart from the payloads the answer is the first one.
    assert ctx.first is not None
    bare = [call.model_copy(update={"sent": None, "answered": None}) for call in calls]
    assert bare == _calls(ctx.first)


@when("one call of the session is asked")
def _one_call(ctx: Ctx) -> None:
    span = _calls(_held(ctx))[3].span
    ctx.answers = [_client(ctx).get(f"/api/episodes/{TRACED}/trace/{span}?run={TRACED_RUN}")]


@then("it is that call, with its payload")
def _the_call(ctx: Ctx) -> None:
    assert ctx.answers[0].status_code == 200
    call = t.Call.model_validate(ctx.answers[0].json())
    assert call == _calls(_held(ctx))[3]
    assert call.sent


@when("the traced session's trace is asked after the start of its tenth call")
def _after(ctx: Ctx) -> None:
    ctx.first = _trace(ctx)
    whole = _held_first(ctx)
    tenth = sorted(_calls(whole), key=lambda call: call.started_at)[9]
    # The time a page holds is `next_after`'s kind: the call's start in nanoseconds.
    stored = _world(ctx).stores.traces.calls(TRACED_RUN, TRACED)
    nanos = next(call.started_ns for call in stored if call.span == tenth.span)
    ctx.since = _trace(ctx, f"&after={nanos}")


def _held_first(ctx: Ctx) -> t.SessionTrace:
    assert ctx.first is not None
    return ctx.first


@then("it holds the calls that started later, under the turn numbers of the whole session")
def _since(ctx: Ctx) -> None:
    assert ctx.since is not None
    whole = _held_first(ctx)
    assert len(_calls(ctx.since)) == 18
    numbers = {call.span: turn.turn for turn in whole.turns for call in turn.calls}
    for turn in ctx.since.turns:
        assert {numbers[call.span] for call in turn.calls} == {turn.turn}
    assert ctx.since.totals == whole.totals
    assert ctx.since.complete == whole.complete
    assert ctx.since.next_after == whole.next_after


@then("together with the first ten they are the session's calls")
def _together(ctx: Ctx) -> None:
    assert ctx.since is not None
    whole = sorted(_calls(_held_first(ctx)), key=lambda call: call.started_at)
    assert [*whole[:10], *sorted(_calls(ctx.since), key=lambda c: c.started_at)] == whole


@then("asked from its last call's start, it holds no call and names the same time")
def _nothing_since(ctx: Ctx) -> None:
    last = _held_first(ctx).next_after
    again = _trace(ctx, f"&after={last}")
    assert again.recorded
    assert again.turns == ()
    assert again.next_after == last
    assert _client(ctx).get(TRACE + "&after=yesterday").status_code == 422


@when("the session's calls are read without the agent's last answered calls")
def _short(ctx: Ctx) -> None:
    stores = _world(ctx).stores
    calls = stores.traces.calls(TRACED_RUN, TRACED)
    log = stores.runs.log(TRACED_RUN)
    assert log is not None
    digest = next(
        e.payload.trajectory
        for e in log.read()
        if e.payload.type == "EpisodeGraded" and e.payload.episode_id == TRACED
    )
    archive = stores.archives.read(digest)
    # The archive counted ten answered calls of the resolve part; keep nine.
    kept, seen = [], 0
    for call in calls:
        if call.role == "agent.dev.resolve" and not call.failed:
            seen += 1
            if seen > 9:
                continue
        kept.append(call)
    ctx.trace = session_trace(TRACED_RUN, TRACED, "airline", kept, Declared(), archive=archive)
    whole = session_trace(TRACED_RUN, TRACED, "airline", calls, Declared(), archive=archive)
    assert whole.complete is True


@then("the trace says it is not complete")
def _incomplete(ctx: Ctx) -> None:
    assert _held(ctx).complete is False


@then("it is not recorded, and it holds no turn and no total")
def _unrecorded(ctx: Ctx) -> None:
    trace = _held(ctx)
    assert not trace.recorded
    assert (trace.turns, trace.totals, trace.complete, trace.next_after) == ((), (), None, None)


@then("its conversation is the archive's messages and actions in order")
def _conversation(ctx: Ctx) -> None:
    lines = _held(ctx).conversation
    assert [(line.speaker, line.text) for line in lines[:2]] == [
        ("agent", "Hi! How can I help you today?"),
        (
            "customer",
            "Hello. I need to find a one-way flight from New York to Seattle for May 20th.",
        ),
    ]
    assert lines[4].speaker == "tool"
    assert lines[4].text.endswith(": kofi_verbeek_3668")
    stores = _world(ctx).stores
    log = stores.runs.log(TRACED_RUN)
    assert log is not None
    digest = next(
        e.payload.trajectory
        for e in log.read()
        if e.payload.type == "EpisodeGraded" and e.payload.episode_id == TRACED
    )
    archive = stores.archives.read(digest)
    assert archive is not None
    said = [turn.content for turn in archive.record.transcript if isinstance(turn, Message)]
    assert [line.text for line in lines if line.speaker != "tool"] == [s for s in said if s]


@then("the trace record was not asked")
def _not_asked(ctx: Ctx) -> None:
    assert _world(ctx).asked.traces == []


@when("the traced session's trace, one of its calls and its case's trace are asked")
def _all_down(ctx: Ctx) -> None:
    client = _client(ctx)
    ctx.answers = [
        client.get(TRACE),
        client.get(f"/api/episodes/{TRACED}/trace/0000000000000001?run={TRACED_RUN}"),
        client.get(f"/api/cases/{quote(TRACED_CASE, safe='')}/trace?run={TRACED_RUN}"),
    ]


@then("every answer is 503 and says the record is unavailable")
def _unavailable(ctx: Ctx) -> None:
    assert {a.status_code for a in ctx.answers} == {503}
    assert all("unavailable" in a.json()["detail"] for a in ctx.answers)


@then("the case itself is still served, with no step marked recorded")
def _case_served(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/cases/{quote(TRACED_CASE, safe='')}?run={TRACED_RUN}")
    assert answer.status_code == 200
    detail = t.CaseDetail.model_validate(answer.json())
    assert [step.recorded for step in detail.steps] == [False, False]


@when("the traced case's trace is asked")
def _case_trace(ctx: Ctx) -> None:
    answer = _client(ctx).get(f"/api/cases/{quote(TRACED_CASE, safe='')}/trace?run={TRACED_RUN}")
    assert answer.status_code == 200, answer.text
    ctx.case = t.CaseTrace.model_validate(answer.json())


@then("it has a session per step in order, each with its episode, who played it and its times")
def _sessions(ctx: Ctx) -> None:
    assert ctx.case is not None
    sessions = ctx.case.sessions
    assert [(s.step, s.department, s.agent, s.person) for s in sessions] == [
        (0, "retail", "gus", False),
        (1, "airline", "dev", False),
    ]
    assert sessions[1].episode == TRACED
    for held in sessions:
        assert held.started_at is not None
        assert held.ended_at is not None
        assert held.seconds == pytest.approx(
            (held.ended_at - held.started_at).total_seconds(), abs=0.01
        )  # pyright: ignore[reportUnknownMemberType]
        assert not held.playing


@then("the traced session counts its model and tool calls, and the other counts none")
def _counts(ctx: Ctx) -> None:
    assert ctx.case is not None
    first, second = ctx.case.sessions
    assert (first.model_calls, first.tool_calls, first.complete) == (0, 0, None)
    assert (second.model_calls, second.tool_calls, second.complete) == (27, 1, True)


@then("the case is recorded")
def _case_recorded(ctx: Ctx) -> None:
    assert ctx.case is not None
    assert (ctx.case.run, ctx.case.case, ctx.case.recorded) == (TRACED_RUN, TRACED_CASE, True)


VOICES = {"customer", "agent", "reasoning", "tool", "handover", "end"}


@then("its lines are in voices, read from its recorded calls, each naming the calls it comes from")
def _lines(ctx: Ctx) -> None:
    whole = _held_first(ctx)
    assert whole.lines
    assert {line.voice for line in whole.lines} <= VOICES
    spans = {call.span for call in _calls(whole)}
    named = [span for line in whole.lines for span in line.spans]
    assert named
    assert set(named) <= spans
    assert whole.lines[0].voice == "customer"


@then("its lines are the same asked with payloads, without them and from a time")
def _same_lines(ctx: Ctx) -> None:
    assert ctx.since is not None
    whole = _held_first(ctx)
    assert ctx.since.lines == whole.lines
    assert _trace(ctx, "&payload=1").lines == whole.lines


@then("a tool line carries its title from the workspace's policy")
def _tool_title(ctx: Ctx) -> None:
    tools = [line for line in _held_first(ctx).lines if line.voice == "tool"]
    assert tools
    titled = {call.tool: call.title for call in _calls(_held_first(ctx)) if call.kind == "tool"}
    assert all(line.title == titled[line.tool] for line in tools)


@then("its lines are the archive's in voices, naming no recorded call")
def _archive_lines(ctx: Ctx) -> None:
    trace = _held(ctx)
    assert not trace.recorded
    assert trace.lines
    assert {line.voice for line in trace.lines} <= VOICES
    assert all(line.spans == () for line in trace.lines)
    said = [line.text for line in trace.lines if line.voice in ("customer", "agent")]
    shown = [line.text for line in trace.conversation if line.speaker != "tool"]
    assert [text for text in said if text] == [
        text.replace("###STOP###", "").strip()
        for text in shown
        if text.replace("###STOP###", "").strip()
    ]
