"""Step definitions for features/harness_clock.feature (design note 159, "The clock of a
loop": a loop's stages, its stopped time and a rate's hours, read from its events' times)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Actor, Log, LoopContinued, MoveMade, append
from habitat_core.harness_clock import LoopClock, Tick, loop_clock, ticks
from habitat_core.harness_loop import Rate, learning_rate
from habitat_core.harness_records import LoopResult, Move, MoveTool

scenarios("../features/harness_clock.feature")

START = datetime(2026, 12, 11, 0, 37, 24, 614061, tzinfo=UTC)
LAB = Actor(kind="system", id="lab")


def minute(value: float) -> datetime:
    return START + timedelta(minutes=value)


@dataclass
class Ctx:
    ticks: list[Tick] = field(default_factory=list[Tick])
    log: Log = ()
    seconds: list[float] = field(default_factory=list[float])
    clock: LoopClock | None = None
    loops: list[tuple[LoopClock | None, list[Move], LoopResult | None]] = field(
        default_factory=list[tuple[LoopClock | None, list[Move], LoopResult | None]]
    )
    rate: Rate | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def found(ctx: Ctx) -> LoopClock:
    assert ctx.clock is not None
    return ctx.clock


# --- A loop's events -----------------------------------------------------------------------------


@given(parsers.parse("a loop whose run starts at minute {at:g}"))
def starts(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="RunStarted"))


@given(parsers.parse("the move {tool} is recorded at minute {at:g}"))
def move(ctx: Ctx, tool: str, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="MoveMade", tool=tool))


@given(
    parsers.parse(
        "the move {tool} is recorded at minute {at:g} with {seconds:g} seconds in its record"
    )
)
def move_with_seconds(ctx: Ctx, tool: str, at: float, seconds: float) -> None:
    # The clock is given no stopwatch: a tick does not hold a move's own seconds.
    ctx.seconds.append(seconds)
    ctx.ticks.append(Tick(at=minute(at), type="MoveMade", tool=tool))


@given(parsers.parse("the move {tool} is recorded at minute {at:g} chosen in {chosen:g} seconds"))
def move_chosen(ctx: Ctx, tool: str, at: float, chosen: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="MoveMade", tool=tool, chosen_seconds=chosen))


@given(parsers.parse("an episode is graded at minute {at:g}"))
def graded(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="EpisodeGraded"))


@given(parsers.parse("the loop's end is recorded at minute {at:g}"))
def ended(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="AgentLoopFinished"))


@given(parsers.parse("the gate's verdict is recorded at minute {at:g}"))
def verdict(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="LabStepped"))


@given(parsers.parse("a run after the adoption is recorded at minute {at:g}"))
def run_after(ctx: Ctx, at: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="ScenariosRan", purpose="after"))


@given(parsers.parse("the loop is continued at minute {at:g} after {seconds:g} seconds stopped"))
def continued(ctx: Ctx, at: float, seconds: float) -> None:
    ctx.ticks.append(Tick(at=minute(at), type="LoopContinued", stopped_seconds=seconds))


@when("the clock is read")
def read(ctx: Ctx) -> None:
    ctx.clock = loop_clock(ctx.ticks)


# --- What the clock says -------------------------------------------------------------------------


@then(parsers.parse("the stage {stage} is {minutes:g} minutes"))
def stage_is(ctx: Ctx, stage: str, minutes: float) -> None:
    assert stage in dict(found(ctx).stages), found(ctx).stages
    assert round(found(ctx).seconds(stage) / 60, 2) == minutes, found(ctx).stages


@then(parsers.parse("there is no stage {stage}"))
def no_stage(ctx: Ctx, stage: str) -> None:
    assert stage not in dict(found(ctx).stages)


@then(parsers.parse("the stages and the stopped time sum to the wall time of {minutes:g} minutes"))
def sums(ctx: Ctx, minutes: float) -> None:
    clock = found(ctx)
    total = sum(seconds for _, seconds in clock.stages) + clock.stopped_seconds
    assert total == pytest.approx(clock.wall_seconds, abs=1e-6)  # pyright: ignore[reportUnknownMemberType]
    assert round(clock.wall_seconds / 60, 2) == minutes
    assert all(seconds >= 0 for _, seconds in clock.stages)


@then(parsers.parse("the stopped time is {minutes:g} minutes"))
def stopped_is(ctx: Ctx, minutes: float) -> None:
    assert round(found(ctx).stopped_seconds / 60, 2) == minutes


@then(parsers.parse("the working time is {minutes:g} minutes"))
def working_is(ctx: Ctx, minutes: float) -> None:
    assert round(found(ctx).work_seconds / 60, 2) == minutes


@then(parsers.parse('the minutes by stage read "{words}"'))
def words_are(ctx: Ctx, words: str) -> None:
    assert found(ctx).words == words


@then("an empty log has no clock")
def empty() -> None:
    assert loop_clock(()) is None
    assert loop_clock(ticks(())) is None


# --- The rate (B159.107) -------------------------------------------------------------------------


def clocked(minutes: float, stopped: float, tool: MoveTool | None) -> LoopClock:
    """A loop of `minutes` of which `stopped` were stopped, its one move recorded at its end."""
    events = [Tick(at=minute(0), type="RunStarted")]
    if stopped:
        events.append(Tick(at=minute(stopped), type="LoopContinued", stopped_seconds=stopped * 60))
    events.append(
        Tick(at=minute(minutes), type="MoveMade", tool=tool)
        if tool is not None
        else Tick(at=minute(minutes), type="EpisodeGraded")
    )
    clock = loop_clock(events)
    assert clock is not None
    return clock


@given(
    parsers.parse(
        "a clocked loop of {minutes:g} minutes, {stopped:g} of them stopped, that adopted a "
        "change with a gain of {points:g} points"
    )
)
def clocked_adopted(ctx: Ctx, minutes: float, stopped: float, points: float) -> None:
    result = LoopResult(diagnosis="sha256:d", verdict="adopted", text="adopted", gain_points=points)
    moves = [Move(number=7, tool="run_loop", reason="r", seconds=1.0, tokens=500_000)]
    ctx.loops.append((clocked(minutes, stopped, "run_loop"), moves, result))


@given(
    parsers.parse(
        "a clocked loop of {minutes:g} minutes, {stopped:g} of them stopped, that adopted nothing"
    )
)
def clocked_refused(ctx: Ctx, minutes: float, stopped: float) -> None:
    result = LoopResult(diagnosis="sha256:e", verdict="refused", text="refused", gain_points=25)
    moves = [Move(number=7, tool="run_loop", reason="r", seconds=1.0, tokens=500_000)]
    ctx.loops.append((clocked(minutes, stopped, "run_loop"), moves, result))


@given(parsers.parse("a clocked loop of {minutes:g} minutes with no move"))
def clocked_empty(ctx: Ctx, minutes: float) -> None:
    ctx.loops.append((clocked(minutes, 0, None), [], None))


@when("the rate over the clocked loops is computed")
def rate_computed(ctx: Ctx) -> None:
    ctx.rate = learning_rate(ctx.loops)


@when("the rate of that loop is computed, with a result")
def rate_of_loop(ctx: Ctx) -> None:
    result = LoopResult(diagnosis="sha256:d", verdict="adopted", text="adopted", gain_points=10)
    ctx.rate = learning_rate(
        [(loop_clock(ctx.ticks), [Move(number=7, tool="run_loop", reason="r")], result)]
    )


@then(
    parsers.parse(
        "the rate is {points:g} points in {hours:g} hours of work with {stopped:g} hours "
        "stopped, {per_hour:g} an hour"
    )
)
def rate_is(ctx: Ctx, points: float, hours: float, stopped: float, per_hour: float) -> None:
    rate = ctx.rate
    assert rate is not None
    assert (rate.gain_points, rate.hours, rate.stopped_hours, rate.per_hour) == (
        points, hours, stopped, per_hour
    )  # fmt: skip


@then(parsers.parse("the rate counts {hits:d} hit of {loops:d} loops"))
def rate_counts(ctx: Ctx, hits: int, loops: int) -> None:
    assert ctx.rate is not None
    assert (ctx.rate.hits, ctx.rate.loops) == (hits, loops)


@then(parsers.parse('the rate\'s words hold "{words}"'))
def rate_words(ctx: Ctx, words: str) -> None:
    assert ctx.rate is not None
    assert words in ctx.rate.text, ctx.rate.text


@then(parsers.parse("the loop time is {minutes:g} minutes"))
def loop_time(ctx: Ctx, minutes: float) -> None:
    assert ctx.rate is not None
    assert ctx.rate.loop_minutes == minutes


# --- Old logs, and a continuation as an event (B159.111, B159.104) -------------------------------

# Loop 1 of `harness-commerce-lab-workstation-1`, in outline: each move's time of record, its
# own seconds and what choosing it took, as the record holds them (11 Dec 2026, UTC).
LOOP_1: tuple[tuple[str, MoveTool, float, float | None], ...] = (
    ("01:23:36.227726", "observe", 2756.95, 14.506),
    ("01:23:36.590453", "index", 0.354, None),
    ("01:23:48.854942", "diagnose", 0.021, 12.234),
    ("01:24:12.384499", "diagnose", 0.019, 23.492),
    ("01:24:38.479424", "diagnose", 0.007, 26.071),
    ("01:28:40.963998", "diagnose", 129.656, 36.588),
    ("01:30:51.748330", "plan", 110.911, 19.841),
    ("01:32:29.858693", "implement", 86.86, 11.224),
    ("01:46:34.411993", "trial", 831.845, 12.69),
    ("01:46:34.730914", "index", 0.311, None),
    ("04:00:09.178460", "run_loop", 1565.533, 12.356),
    ("04:00:09.735074", "index", 0.541, None),
    ("04:00:56.584208", "track", 46.822, None),
)
LOOP_1_MARKS: tuple[tuple[str, str, str | None], ...] = (
    ("00:37:24.614061", "RunStarted", None),
    ("02:35:36.193491", "LabStepped", None),
    ("04:00:09.113583", "ScenariosRan", "after"),
    ("04:00:56.600684", "AgentLoopFinished", None),
    ("04:00:56.971530", "LabStopped", None),
)


def clock_time(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-11T{text}+00:00")


@given("the events of a loop in the shape of the first experiment's loop 1")
def loop_1(ctx: Ctx) -> None:
    events = [
        *(
            Tick(at=clock_time(at), type=kind, purpose=purpose)
            for at, kind, purpose in LOOP_1_MARKS
        ),
        *(
            Tick(at=clock_time(at), type="MoveMade", tool=tool, chosen_seconds=chosen)
            for at, tool, _, chosen in LOOP_1
        ),
    ]
    ctx.ticks = sorted(events, key=lambda tick: tick.at)


@then(parsers.parse("its moves' own seconds sum to {minutes:g} minutes"))
def own_seconds(minutes: float) -> None:
    assert round(sum(s + (c or 0.0) for _, _, s, c in LOOP_1) / 60, 2) == minutes


@given(
    parsers.parse(
        "the log of a loop continued after {seconds:g} seconds, its moves recorded without "
        "the clock's fields"
    )
)
def continued_log(ctx: Ctx, seconds: float) -> None:
    log: Log = ()
    for at, payload in (
        (0.0, MoveMade(loop=1, move=Move(number=2, tool="index", reason="r", seconds=0.3))),
        (2.0, LoopContinued(loop=1, stopped_seconds=seconds)),
        (3.0, MoveMade(loop=1, move=Move(number=6, tool="trial", reason="r", seconds=40.0))),
    ):
        log = append(log, run="exp-x-layers-s0", at=minute(at), actor=LAB, payload=payload)
    ctx.log = log


@when("its clock is read from the log")
def read_log(ctx: Ctx) -> None:
    ctx.clock = loop_clock(ticks(ctx.log))


@then(parsers.parse("the continuation's record names the loop and its {seconds:g} stopped seconds"))
def continuation_record(ctx: Ctx, seconds: float) -> None:
    payload = ctx.log[1].payload
    assert isinstance(payload, LoopContinued)
    assert payload.model_dump(mode="json") == {
        "type": "LoopContinued", "loop": 1, "stopped_seconds": seconds
    }  # fmt: skip
    # A move recorded before the clock reads as it did: no field was added to it.
    assert set(ctx.log[0].payload.model_dump(mode="json")["move"]) == {
        "number", "tool", "reason", "seconds", "tokens"
    }  # fmt: skip
