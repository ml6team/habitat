"""Step definitions for features/resume.feature (design note 036)."""

from collections.abc import Callable

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_core.events import (
    ClockAdvanced,
    EpisodeCompleted,
    EpisodeStarted,
    InputRecorded,
    Log,
    MemoryRecorded,
)
from habitat_core.floor import (
    Emit,
    Input,
    Request,
    Resumed,
    Run,
    Step,
    drive,
    recorded,
    resume,
)
from habitat_core.state import check
from habitat_core.world import World
from tests.floors import as_log, opened, scripted, settings

scenarios("resume.feature")

Answer = Callable[[World, Request], Input]


def recording(answer: Answer, sink: list[Emit]) -> Answer:
    """Like the shell: record each input before the events it causes."""

    def run(world: World, request: Request) -> Input:
        given = answer(world, request)
        sink.append(Emit(recorded(given, world.clock)))
        return given

    return run


def full_day() -> list[Emit]:
    emitted: list[Emit] = []
    drive(
        opened("self_organised", settings(flooded=True)),
        recording(scripted(minutes=9), emitted),
        emitted.append,
    )
    return emitted


def stopped_day(after: int) -> list[Emit]:
    emitted: list[Emit] = []
    calls = {"n": 0}

    def stop() -> bool:
        calls["n"] += 1
        return calls["n"] > after

    drive(
        opened("self_organised", settings(flooded=True)),
        recording(scripted(minutes=9), emitted),
        emitted.append,
        stop=stop,
    )
    return emitted


def continue_from(emitted: list[Emit]) -> list[Emit]:
    resumed = resume(as_log(tuple(emitted)))
    assert isinstance(resumed, Resumed), resumed
    assert resumed.world is not None
    out = [*emitted, *resumed.missing]
    drive(
        Step(world=resumed.world, requests=resumed.pending),
        recording(scripted(minutes=9), out),
        out.append,
    )
    return out


def payloads(emitted: list[Emit]) -> list[object]:
    return [(e.actor, e.payload) for e in emitted]


class Ctx:
    def __init__(self) -> None:
        self.full: list[Emit] = []
        self.cut: list[Emit] = []
        self.log: Log = ()
        self.result: Resumed | tuple[object, ...] | None = None
        self.altered_seq = -1
        self.expected_missing: list[Emit] = []
        self.case = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a recorded synthetic day")
def a_day(ctx: Ctx) -> None:
    ctx.full = full_day()
    assert any(isinstance(e.payload, InputRecorded) for e in ctx.full)


@when("one of its engine events is altered and the day is resumed")
def altered(ctx: Ctx) -> None:
    index = next(
        i
        for i, e in enumerate(ctx.full)
        if isinstance(e.payload, EpisodeCompleted) and i > len(ctx.full) // 3
    )
    payload = ctx.full[index].payload
    assert isinstance(payload, EpisodeCompleted)
    cut = list(ctx.full[: len(ctx.full) // 2])
    cut[index] = Emit(payload.model_copy(update={"passed": not payload.passed}))
    ctx.log = as_log(tuple(cut))
    ctx.altered_seq = index + 1  # RunStarted is seq 0
    ctx.result = resume(ctx.log)


@then("nothing resumes and the problem names the altered event's seq")
def diverged(ctx: Ctx) -> None:
    assert isinstance(ctx.result, tuple)
    problem = ctx.result[0]
    assert problem.code == "replay_diverged"  # type: ignore[attr-defined]
    assert problem.seq == ctx.altered_seq  # type: ignore[attr-defined]


@when("the same day is stopped at several steps and resumed each time until its end")
def stop_and_resume(ctx: Ctx) -> None:
    ctx.cut = []
    for after in (1, 7, 60, 250, 600):
        resumed = continue_from(stopped_day(after))
        assert payloads(resumed) == payloads(ctx.full), f"stopped after {after} steps"
        ctx.cut = resumed


@then("its events equal the uninterrupted day's")
def equal_days(ctx: Ctx) -> None:
    assert payloads(ctx.cut) == payloads(ctx.full)
    assert check(as_log(tuple(ctx.cut))) == ()


def _step_end(emitted: list[Emit], start: int) -> int:
    """The end of the step that wrote `start`: the next input or clock event."""
    for i in range(start + 1, len(emitted)):
        if isinstance(emitted[i].payload, (InputRecorded, ClockAdvanced)):
            return i
    return len(emitted)


@given("a recorded synthetic day cut off in the middle of a step")
def cut_mid_step(ctx: Ctx) -> None:
    ctx.full = full_day()
    index = next(
        i
        for i, e in enumerate(ctx.full)
        if isinstance(e.payload, EpisodeCompleted)
        and isinstance(ctx.full[i + 1].payload, MemoryRecorded)
        and i > 100
    )
    ctx.cut = ctx.full[: index + 1]
    ctx.expected_missing = ctx.full[index + 1 : _step_end(ctx.full, index)]


@when("it is resumed")
def resumed(ctx: Ctx) -> None:
    ctx.result = resume(as_log(tuple(ctx.cut or ctx.full)))


@then("exactly the step's missing events are returned to append")
def missing(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Resumed)
    assert payloads(list(ctx.result.missing)) == payloads(ctx.expected_missing)


@then("the log with them checks clean")
def clean(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Resumed)
    assert check(as_log((*ctx.cut, *ctx.result.missing))) == ()


@given("a recorded synthetic day cut off after a case started and before its outcome")
def cut_before_outcome(ctx: Ctx) -> None:
    ctx.full = full_day()
    index = next(
        i for i, e in enumerate(ctx.full) if isinstance(e.payload, EpisodeStarted) and i > 50
    )
    started = ctx.full[index].payload
    assert isinstance(started, EpisodeStarted)
    assert started.case is not None
    ctx.case = started.case
    stop = next(
        j for j in range(index + 1, len(ctx.full)) if isinstance(ctx.full[j].payload, InputRecorded)
    )
    ctx.cut = ctx.full[:stop]


@then("that case's run is requested again")
def requested_again(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Resumed)
    assert any(isinstance(r, Run) and r.case == ctx.case for r in ctx.result.pending)


@given("a recorded synthetic day that ended")
def ended_day(ctx: Ctx) -> None:
    ctx.full = full_day()
    ctx.cut = []


@then("the day is reported ended with nothing to append and nothing to request")
def nothing(ctx: Ctx) -> None:
    assert isinstance(ctx.result, Resumed)
    assert ctx.result.world is None
    assert ctx.result.ended == ctx.result.days == 1
    assert ctx.result.missing == ()
    assert ctx.result.pending == ()
