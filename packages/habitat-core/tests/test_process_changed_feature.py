"""Step definitions for features/process_changed.feature (design note 146, B146.23)."""

import json

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Actor, Log, ProcessChanged, ProcessStepRecord
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.state import fold, state_json

from .factories import add, short_run

scenarios("process_changed.feature")

STEPS = (
    ProcessStepRecord(agent="pell"),
    ProcessStepRecord(agent="mira"),
    ProcessStepRecord(person="controller"),
    ProcessStepRecord(agent="odo"),
)
SYSTEM = Actor(kind="system", id="control")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.before: Log = ()
        self.error: Exception | None = None
        self.accepted: ProcessChanged | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@when("a process step names neither an agent nor a person")
def step_of_nobody(ctx: Ctx) -> None:
    ctx.error = None
    try:
        ProcessStepRecord()
    except ValidationError as error:
        ctx.error = error


@when("a process step names both an agent and a person")
def step_of_two(ctx: Ctx) -> None:
    ctx.error = None
    try:
        ProcessStepRecord(agent="pell", person="controller")
    except ValidationError as error:
        ctx.error = error


@then("the step is refused")
def step_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ValidationError)


@when(parsers.parse('a change to a process is recorded as "{status}" with no steps'))
def change_without_steps(ctx: Ctx, status: str) -> None:
    _record(ctx, status, ())


@when(parsers.parse('a change to a process is recorded as "{status}" with steps'))
def change_with_steps(ctx: Ctx, status: str) -> None:
    _record(ctx, status, STEPS)


def _record(ctx: Ctx, status: str, steps: tuple[ProcessStepRecord, ...]) -> None:
    ctx.error = None
    ctx.accepted = None
    try:
        ctx.accepted = ProcessChanged.model_validate(
            {"process": "payment_release", "steps": steps, "status": status}
        )
    except ValidationError as error:
        ctx.error = error


@then("the event is refused")
def event_refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ValidationError)
    assert ctx.accepted is None


@then("the event is accepted")
def event_accepted(ctx: Ctx) -> None:
    assert ctx.error is None
    assert ctx.accepted is not None


@given("a valid log of a short town run")
def valid_log(ctx: Ctx) -> None:
    ctx.before = short_run()
    ctx.log = ctx.before


@when(parsers.parse('a change to the process "{process}" is appended on trial, then adopted'))
def append_changes(ctx: Ctx, process: str) -> None:
    for status in ("trial", "adopted"):
        ctx.log = add(
            ctx.log,
            ProcessChanged(process=process, steps=STEPS, status=status, candidate="c1"),
            actor=SYSTEM,
        )


@then("the log loads with both changes, in order, each with its steps and status")
def loads_with_changes(ctx: Ctx) -> None:
    loaded = load(export_jsonl(ctx.log))
    assert isinstance(loaded, Loaded)
    changes = [e.payload for e in loaded.log if isinstance(e.payload, ProcessChanged)]
    assert [c.status for c in changes] == ["trial", "adopted"]
    assert all(c.steps == STEPS and c.process == "payment_release" for c in changes)


@then("the fold of the log is the fold of the log without them")
def fold_unchanged(ctx: Ctx) -> None:
    assert _without_position(ctx.log) == _without_position(ctx.before)


def _without_position(log: Log) -> str:
    """The folded state, apart from where in the log it stands."""
    state = json.loads(state_json(fold(log)))
    for key in ("head", "last_seq"):
        del state[key]
    return json.dumps(state, sort_keys=True)
