"""Step definitions for features/event_log.feature (design note 001)."""

import json

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.artefacts import artifact_id
from habitat_core.events import (
    Actor,
    AgentMoved,
    ClockAdvanced,
    ConstitutionChanged,
    Envelope,
    Log,
    append,
)
from habitat_core.jsonl import Loaded, Rejected, export_jsonl, load
from habitat_core.state import check, fold, state_json
from habitat_core.town import Tile, find_path

from .factories import RUN, T0, add, short_run

scenarios("event_log.feature")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.text = ""
        self.offending_seq = -1
        self.offending_line = -1
        self.result: Loaded | Rejected | None = None
        self.error: Exception | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def lines(text: str) -> list[str]:
    return text.splitlines()


@given("a valid log of a short town run")
def valid_log(ctx: Ctx) -> None:
    ctx.log = short_run()
    ctx.text = export_jsonl(ctx.log)


@when(parsers.parse("the payload of event {seq:d} is edited"))
def edit_payload(ctx: Ctx, seq: int) -> None:
    rows = lines(ctx.text)
    row = json.loads(rows[seq])
    assert row["payload"]["type"] == "AgentPlaced"
    row["payload"]["tile"]["x"] += 1
    rows[seq] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    ctx.text = "\n".join(rows) + "\n"
    ctx.result = load(ctx.text)


@when(parsers.parse("event {seq:d} is removed"))
def remove_event(ctx: Ctx, seq: int) -> None:
    rows = lines(ctx.text)
    del rows[seq]
    ctx.text = "\n".join(rows) + "\n"
    ctx.result = load(ctx.text)


@when(parsers.parse('a line with event type "{kind}" is appended'))
def append_unknown(ctx: Ctx, kind: str) -> None:
    rows = lines(ctx.text)
    last = json.loads(rows[-1])
    last["seq"] += 1
    last["payload"] = {"type": kind}
    rows.append(json.dumps(last, sort_keys=True, separators=(",", ":")))
    ctx.offending_line = len(rows)
    ctx.text = "\n".join(rows) + "\n"
    ctx.result = load(ctx.text)


@then("loading the log is refused")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Rejected)


@then(parsers.parse("the problem names seq {seq:d}"))
def names_seq(ctx: Ctx, seq: int) -> None:
    assert isinstance(ctx.result, Rejected)
    assert ctx.result.problems[0].seq == seq


@then("the problem names the line number of that line")
def names_line(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Rejected)
    assert ctx.result.problems[0].line == ctx.offending_line


@when("a constitution change is recorded by an agent")
def constitution_by_agent(ctx: Ctx) -> None:
    try:
        append(
            (),
            run=RUN,
            at=T0,
            actor=Actor(kind="agent", id="ava"),
            payload=ConstitutionChanged(
                path="constitution/gate.yaml",
                digest_before="a" * 64,
                digest_after="b" * 64,
                reason="loosen the gate",
            ),
        )
    except ValidationError as error:
        ctx.error = error


@then("the event is refused")
def event_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ValidationError)


@when("an event moves an agent that the run did not declare")
def move_undeclared(ctx: Ctx) -> None:
    ctx.offending_seq = len(ctx.log)
    ctx.log = add(ctx.log, AgentMoved(agent="zed", path=(Tile(x=1, y=1),), department=None))


@when("an agent's path skips a tile")
def path_skips(ctx: Ctx) -> None:
    state = fold(ctx.log)
    ava = next(a for a in state.agents if a.id == "ava")
    assert ava.tile is not None
    jump = Tile(x=ava.tile.x + 2, y=ava.tile.y)
    ctx.offending_seq = len(ctx.log)
    ctx.log = add(ctx.log, AgentMoved(agent="ava", path=(jump,), department=None))


@when("an agent without the bank badge walks into the bank")
def into_bank(ctx: Ctx) -> None:
    state = fold(ctx.log)
    ben = next(a for a in state.agents if a.id == "ben")
    assert state.layout is not None
    assert ben.tile is not None
    bank = next(r for r in state.layout.rooms if r.department == "banking_knowledge")
    path = find_path(state.layout, ben.tile, bank.seats[0])
    assert path is not None
    ctx.offending_seq = len(ctx.log)
    ctx.log = add(ctx.log, AgentMoved(agent="ben", path=path, department="banking_knowledge"))


@then("checking the log reports that event's seq")
def reports_seq(ctx: Ctx) -> None:
    problems = check(ctx.log)
    assert ctx.offending_seq in {p.seq for p in problems}


@given("an instruction artefact at level 0", target_fixture="artefact")
def instruction_artefact() -> tuple[str, int, str]:
    return ("prompt", 0, "Verify the order before any refund.")


@then("computing its id twice gives the same id")
def same_id(artefact: tuple[str, int, str]) -> None:
    kind, level, content = artefact
    assert artifact_id(kind, level, content) == artifact_id(kind, level, content)


@then("changing its kind, level or content gives a different id")
def different_id(artefact: tuple[str, int, str]) -> None:
    kind, level, content = artefact
    base = artifact_id(kind, level, content)
    assert artifact_id("harness_profile", level, content) != base
    assert artifact_id(kind, 1, content) != base
    assert artifact_id(kind, level, content + " ") != base


@when("the log is folded twice")
def fold_twice(ctx: Ctx) -> None:
    ctx.result = None


@then("both states are equal and serialise to identical bytes")
def states_equal(ctx: Ctx) -> None:
    first, second = fold(ctx.log), fold(ctx.log)
    assert first == second
    assert state_json(first) == state_json(second)


@when("it is exported to JSONL and imported again")
def round_trip(ctx: Ctx) -> None:
    ctx.result = load(export_jsonl(ctx.log))


@then("the events and the folded state are unchanged")
def unchanged(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Loaded)
    assert ctx.result.log == ctx.log
    assert ctx.result.state == fold(ctx.log)


@then("a second export is byte-identical to the first")
def identical_export(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Loaded)
    assert export_jsonl(ctx.result.log) == export_jsonl(ctx.log)


@when("twenty events are appended one at a time")
def twenty(ctx: Ctx) -> None:
    log = short_run()
    for minute in range(20):
        log = add(log, ClockAdvanced(minute=20 + minute))
    ctx.log = log


@then("checking the log reports no problems")
def no_problems(ctx: Ctx) -> None:
    assert check(ctx.log) == ()


@when("the log is folded")
def folded(ctx: Ctx) -> None:
    ctx.result = load(export_jsonl(ctx.log))


@then("each department's queue equals tasks queued minus episodes completed there")
def queue_adds_up(ctx: Ctx) -> None:
    state = fold(ctx.log)
    for department in state.departments:
        queued = sum(
            1
            for e in ctx.log
            if e.payload.type == "TaskQueued" and e.payload.department == department.id
        )
        completed = sum(
            1
            for e in ctx.log
            if e.payload.type == "EpisodeCompleted" and e.payload.department == department.id
        )
        assert department.open == queued - completed


@then("no department has more verified episodes than completed ones")
def verified_bounded(ctx: Ctx) -> None:
    assert all(d.verified <= d.completed for d in fold(ctx.log).departments)


def test_envelope_is_frozen() -> None:
    log = short_run()
    first: Envelope = log[0]
    with pytest.raises(ValidationError):
        first.seq = 9  # type: ignore[misc]
