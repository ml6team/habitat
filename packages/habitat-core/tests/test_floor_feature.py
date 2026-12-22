"""Step definitions for features/floor.feature (design note 031)."""

from dataclasses import replace

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    AgentMoved,
    AgentPlaced,
    CaseHandedOff,
    ClockAdvanced,
    DayStarted,
    EpisodeCompleted,
    EpisodeStarted,
    Log,
    TaskQueued,
)
from habitat_core.floor import (
    Emit,
    Resolved,
    Step,
    Tick,
    Visit,
    drive,
    episode_minutes,
    floor_tasks,
    step,
)
from habitat_core.floor_types import Regime, time_of
from habitat_core.splits import DepartmentSplit, SplitLock, sealed_digest
from habitat_core.state import check, fold
from habitat_core.town import walk_minutes
from habitat_core.world import Outcome, World
from tests.floors import (
    BADGES,
    DEPARTMENTS,
    agents,
    as_log,
    opened,
    run_day,
    scripted,
    settings,
)

scenarios("floor.feature")


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.emitted: tuple[Emit, ...] = ()
        self.other: tuple[Emit, ...] = ()
        self.tasks: dict[str, tuple[str, ...]] = {}
        self.log: Log = ()
        self.case = ""
        self.completed_at: int | None = None
        self.minutes = 0
        self.problems: list[str] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def clocked(emitted: tuple[Emit, ...]) -> list[tuple[int, Emit]]:
    clock = 0
    found: list[tuple[int, Emit]] = []
    for emit in emitted:
        if isinstance(emit.payload, ClockAdvanced):
            clock = emit.payload.minute
        found.append((clock, emit))
    return found


@given("a floor whose departments have train, validation and sealed tasks")
def split_floor(ctx: Ctx) -> None:
    lock = SplitLock(
        version=0,
        policy="p",
        departments={
            d: DepartmentSplit(
                catalogue="c",
                train=("t1", "t2", "t3"),
                validation=("v1", "v2"),
                test=(sealed_digest(d, "s1"),),
            )
            for d in DEPARTMENTS
        },
    )
    ctx.tasks = floor_tasks(lock, DEPARTMENTS)


@when("a day of demand is drawn")
def demand_day(ctx: Ctx) -> None:
    start = opened("dispatcher", settings())
    start = replace(start, world=replace(start.world, tasks=ctx.tasks))
    ctx.world, ctx.emitted = drive(start, scripted())


@then("every queued task is a train task")
def only_train(ctx: Ctx) -> None:
    queued = [e.payload for e in ctx.emitted if isinstance(e.payload, TaskQueued)]
    assert queued
    assert {q.task_id for q in queued} <= {"t1", "t2", "t3"}


def _regime(text: str) -> Regime:
    return {"fixed": "fixed", "dispatcher": "dispatcher", "self-organised": "self_organised"}[text]  # type: ignore[return-value]


@given(parsers.parse("the reference floor under the {regime} regime with a scripted executor"))
def reference_regime(ctx: Ctx, regime: str) -> None:
    ctx.world, ctx.emitted = run_day(_regime(regime), settings())


@when("a day runs")
def day_runs(ctx: Ctx) -> None:
    assert ctx.emitted


@then("no case starts twice and every started case was queued")
def starts_once(ctx: Ctx) -> None:
    queued = {e.payload.case for e in ctx.emitted if isinstance(e.payload, TaskQueued)}
    started = [e.payload.case for e in ctx.emitted if isinstance(e.payload, EpisodeStarted)]
    assert started
    assert len(started) == len(set(started))
    assert set(started) <= queued


@then("no agent holds two cases and no seat holds two agents")
def one_each(ctx: Ctx) -> None:
    holding: dict[str, str] = {}
    tiles: dict[str, tuple[int, int]] = {}
    for _, emit in clocked(ctx.emitted):
        match emit.payload:
            case EpisodeStarted(agent=agent, case=str() as case):
                assert agent not in holding
                holding[agent] = case
            case EpisodeCompleted(agent=agent):
                holding.pop(agent, None)
            case AgentPlaced(agent=agent, tile=tile):
                tiles[agent] = (tile.x, tile.y)
            case AgentMoved(agent=agent, path=path):
                tiles[agent] = (path[-1].x, path[-1].y)
            case _:
                pass
        assert len(set(tiles.values())) == len(tiles)


@then("no case starts after closing time")
def none_after_close(ctx: Ctx) -> None:
    for clock, emit in clocked(ctx.emitted):
        if isinstance(emit.payload, EpisodeStarted):
            assert 9 * 60 + clock < 17 * 60


@then("the log has no problems")
def clean(ctx: Ctx) -> None:
    assert check(as_log(ctx.emitted)) == ()


@given("the reference floor with a flooded retail queue under the dispatcher regime")
def flooded_dispatcher(ctx: Ctx) -> None:
    ctx.world, ctx.emitted = run_day("dispatcher", settings(flooded=True))


@then("every agent that walked to retail holds the retail badge")
def walkers_badged(ctx: Ctx) -> None:
    moves = [e.payload for e in ctx.emitted if isinstance(e.payload, AgentMoved)]
    to_retail = [m for m in moves if m.department == "retail"]
    assert to_retail
    assert all("retail" in BADGES[m.agent] for m in to_retail)


@then("each of their cases started the walk's minutes after the move, at a seat that was free")
def walk_then_start(ctx: Ctx) -> None:
    tiles: dict[str, tuple[int, int]] = {}
    pending: dict[str, int] = {}
    for clock, emit in clocked(ctx.emitted):
        match emit.payload:
            case AgentPlaced(agent=agent, tile=tile):
                tiles[agent] = (tile.x, tile.y)
            case AgentMoved(agent=agent, path=path):
                destination = (path[-1].x, path[-1].y)
                assert destination not in {t for a, t in tiles.items() if a != agent}
                tiles[agent] = destination
                pending[agent] = clock + walk_minutes(path, 8)
            case EpisodeStarted(agent=agent) if agent in pending:
                assert clock == pending.pop(agent)
            case _:
                pass


@when("a day runs twice with the same seed")
def twice(ctx: Ctx) -> None:
    _, ctx.other = run_day("dispatcher", settings())


@then("the two logs are equal")
def logs_equal(ctx: Ctx) -> None:
    assert as_log(ctx.emitted) == as_log(ctx.other)


@given("the reference floor with a scripted executor")
def reference_scripted(ctx: Ctx) -> None:
    pass


@when("a day runs under the fixed regime and under the dispatcher regime with the same seed")
def two_regimes(ctx: Ctx) -> None:
    _, ctx.emitted = run_day("fixed", settings(flooded=True))
    _, ctx.other = run_day("dispatcher", settings(flooded=True))


def queued(emitted: tuple[Emit, ...]) -> list[tuple[int, str | None, str, str]]:
    return [
        (clock, e.payload.case, e.payload.department, e.payload.task_id)
        for clock, e in clocked(emitted)
        if isinstance(e.payload, TaskQueued)
    ]


@then("both days queued the same cases at the same minutes")
def same_stream(ctx: Ctx) -> None:
    assert queued(ctx.emitted)
    assert queued(ctx.emitted) == queued(ctx.other)


@given("the reference floor with a scripted executor whose first case hands off")
def handing_off(ctx: Ctx) -> None:
    ctx.world, ctx.emitted = run_day("fixed", settings(), scripted(hand_off_first=True))


@then("CaseHandedOff is recorded before that case's EpisodeCompleted")
def handoff_first(ctx: Ctx) -> None:
    kinds = [
        type(e.payload).__name__
        for e in ctx.emitted
        if getattr(e.payload, "case", None) == "d1c0001"
        and isinstance(e.payload, (CaseHandedOff, EpisodeCompleted))
    ]
    assert kinds == ["CaseHandedOff", "EpisodeCompleted"]


@then("the review desk holds one case file")
def one_file(ctx: Ctx) -> None:
    assert fold(as_log(ctx.emitted)).handoffs == 1


def _quiet_day() -> Step:
    return opened("fixed", settings(rates=dict.fromkeys(DEPARTMENTS, 0.0)))


def _tick_to(world: World, minute: int) -> tuple[World, list[Emit]]:
    emitted: list[Emit] = []
    while world.clock < minute:
        result = step(world, Tick())
        world, emitted = result.world, [*emitted, *result.emitted]
    return world, emitted


def _start_case_at_ten() -> tuple[World, str]:
    world, _ = _tick_to(_quiet_day().world, 9)
    world = step(world, Visit(visit="v1", department="retail", task_id="1")).world
    result = step(world, Tick())
    started = [e.payload for e in result.emitted if isinstance(e.payload, EpisodeStarted)]
    assert result.world.clock == 10
    assert len(started) == 1
    assert started[0].case is not None
    return result.world, started[0].case


@given("a case started at minute 10 with a batch outcome of 12 minutes")
def batch_case(ctx: Ctx) -> None:
    world, ctx.case = _start_case_at_ten()
    ctx.world = step(world, Resolved(case=ctx.case, outcome=Outcome(passed=True, minutes=12))).world


@when("the clock reaches minute 22")
def reach_22(ctx: Ctx) -> None:
    assert ctx.world is not None
    world = ctx.world
    while world.clock < 22:
        result = step(world, Tick())
        world = result.world
        if any(isinstance(e.payload, EpisodeCompleted) for e in result.emitted):
            ctx.completed_at = world.clock
    ctx.world = world


@then(parsers.parse("the case completes at minute {minute:d}"))
def completes(ctx: Ctx, minute: int) -> None:
    assert ctx.completed_at == minute


@given("a live case started at minute 10")
def live_case(ctx: Ctx) -> None:
    ctx.world, ctx.case = _start_case_at_ten()
    ctx.completed_at = None


@when("its outcome arrives at minute 15")
def arrives_15(ctx: Ctx) -> None:
    assert ctx.world is not None
    world, _ = _tick_to(ctx.world, 15)
    result = step(world, Resolved(case=ctx.case, outcome=Outcome(passed=True, minutes=0)))
    if any(isinstance(e.payload, EpisodeCompleted) for e in result.emitted):
        ctx.completed_at = result.world.clock


@given("the reference floor")
def reference_floor(ctx: Ctx) -> None:
    pass


@when("a day opens")
def day_opens(ctx: Ctx) -> None:
    start = opened("fixed", settings())
    ctx.world, ctx.emitted = start.world, start.emitted


@then("DayStarted precedes every placement and carries every agent's bundle and the layout")
def day_started_first(ctx: Ctx) -> None:
    kinds = [type(e.payload).__name__ for e in ctx.emitted]
    assert kinds.index("DayStarted") < kinds.index("AgentPlaced")
    started = next(e.payload for e in ctx.emitted if isinstance(e.payload, DayStarted))
    assert {b.agent for b in started.agents} == {a.id for a in agents()}
    assert started.layout.facilities


@then(parsers.parse('the local time shown 90 minutes later is "{time}"'))
def local_time(ctx: Ctx, time: str) -> None:
    assert ctx.world is not None
    world, _ = _tick_to(ctx.world, 90)
    assert time_of(world.local) == time


def _two_cases_log(start_twice: bool) -> Log:
    emitted = [
        Emit(TaskQueued(department="retail", task_id="5", case="d1c0001")),
        Emit(TaskQueued(department="retail", task_id="5", case="d1c0002")),
        Emit(
            EpisodeStarted(
                agent="gus",
                department="retail",
                task_id="5",
                split="train",
                seed=1,
                case="d1c0001",
            )
        ),
    ]
    second = "d1c0001" if start_twice else "d1c0002"
    emitted.append(
        Emit(
            EpisodeStarted(
                agent="jun",
                department="retail",
                task_id="5",
                split="train",
                seed=2,
                case=second,
            )
        )
    )
    return as_log(tuple(emitted))


@given("a log in which retail task 5 is queued as two cases")
def two_cases(ctx: Ctx) -> None:
    ctx.log = _two_cases_log(start_twice=False)


@given("a log in which one case is started twice")
def started_twice(ctx: Ctx) -> None:
    ctx.log = _two_cases_log(start_twice=True)


@when("it is checked")
def is_checked(ctx: Ctx) -> None:
    ctx.problems = [p.code for p in check(ctx.log)]


@then("it has no problems")
def no_problems(ctx: Ctx) -> None:
    assert ctx.problems == []


@then("the check names the second start")
def names_second(ctx: Ctx) -> None:
    found = check(ctx.log)
    assert [p.code for p in found] == ["case_started_twice"]
    assert found[0].seq == len(ctx.log) - 1


@when(parsers.parse("an episode with {messages:d} messages and {calls:d} tool calls is timed"))
def timed_episode(ctx: Ctx, messages: int, calls: int) -> None:
    ctx.minutes = episode_minutes(messages, calls)


@then(parsers.parse("it takes {minutes:d} minutes"))
def takes(ctx: Ctx, minutes: int) -> None:
    assert ctx.minutes == minutes
