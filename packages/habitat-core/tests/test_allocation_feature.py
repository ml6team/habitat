"""Step definitions for features/allocation.feature (design note 032)."""

from dataclasses import replace

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.allocation import Action, Go, Take, allocate
from habitat_core.allocation_experiment import AllocationSpec, load_allocation_spec
from habitat_core.context import AgentContext, Lesson
from habitat_core.events import AgentMoved, AgentPlaced, ClockAdvanced
from habitat_core.floor import Emit, FloorAgent, Tick, open_day, step
from habitat_core.floor_types import AgentBundle
from habitat_core.matrix import Attempt, Cell, ScoreMatrix, configuration_class, matrix_outcome
from habitat_core.problems import Problems
from habitat_core.world import Case, Outcome, World
from tests.floors import BADGES, DEPARTMENTS, TASKS, opened, reference_layout, run_day, settings

scenarios("allocation.feature")


class Ctx:
    def __init__(self) -> None:
        self.world: World | None = None
        self.emitted: dict[str, tuple[Emit, ...]] = {}
        self.actions: list[tuple[Action, ...]] = []
        self.classes: list[str] = []
        self.contexts: list[AgentContext] = []
        self.matrix: ScoreMatrix | None = None
        self.outcomes: list[Outcome | None] = []
        self.spec: dict[str, object] = {}
        self.loaded: AllocationSpec | Problems | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the reference floor with a flooded retail queue under the fixed regime")
def flooded_fixed(ctx: Ctx) -> None:
    ctx.emitted["fixed"] = run_day("fixed", settings(flooded=True))[1]


@when("a day runs")
def a_day(ctx: Ctx) -> None:
    assert ctx.emitted


@then("no agent ever moves")
def nobody_moves(ctx: Ctx) -> None:
    assert not any(isinstance(e.payload, AgentMoved) for e in ctx.emitted["fixed"])


@given("the reference floor with a flooded retail queue")
def flooded(ctx: Ctx) -> None:
    pass


@when("a day runs under each regime")
def each_regime(ctx: Ctx) -> None:
    for regime in ("fixed", "dispatcher", "self_organised"):
        ctx.emitted[regime] = run_day(regime, settings(flooded=True))[1]  # type: ignore[arg-type]


@then("no agent is sent to a department it lacks the badge for")
def badged(ctx: Ctx) -> None:
    for emitted in ctx.emitted.values():
        for e in emitted:
            if isinstance(e.payload, AgentMoved):
                assert e.payload.department in BADGES[e.payload.agent]


@then("no agent is sent to a seat that is taken or reserved")
def free_seat(ctx: Ctx) -> None:
    for emitted in ctx.emitted.values():
        tiles: dict[str, tuple[int, int]] = {}
        for e in emitted:
            match e.payload:
                case AgentPlaced(agent=agent, tile=tile):
                    tiles[agent] = (tile.x, tile.y)
                case AgentMoved(agent=agent, path=path):
                    goal = (path[-1].x, path[-1].y)
                    assert goal not in {t for a, t in tiles.items() if a != agent}
                    tiles[agent] = goal
                case _:
                    pass


def _quiet(regime: str = "fixed") -> World:
    world = opened(regime, settings(rates=dict.fromkeys(DEPARTMENTS, 0.0))).world  # type: ignore[arg-type]
    for _ in range(5):
        world = step(world, Tick()).world
    return world


@given("a retail queue with two older cases and a visitor's case")
def visitor_queue(ctx: Ctx) -> None:
    world = _quiet()
    cases = (
        Case(id="d1c0001", department="retail", task_id="1", queued=1),
        Case(id="d1c0002", department="retail", task_id="2", queued=2),
        Case(id="d1c0003", department="retail", task_id="3", queued=4, visit="v1"),
    )
    ctx.world = replace(world, cases=cases)


@when("an idle retail agent is allocated")
def allocated(ctx: Ctx) -> None:
    assert ctx.world is not None
    ctx.actions = [allocate(ctx.world)]


@then("it takes the visitor's case")
def takes_visitor(ctx: Ctx) -> None:
    first = ctx.actions[0][0]
    assert isinstance(first, Take)
    assert first.case == "d1c0003"


def _two_agent_world() -> World:
    pair = tuple(
        FloorAgent(
            id=a,
            name=a,
            badges=BADGES[a],
            bundle=AgentBundle(agent=a, home=BADGES[a][0], harness="h"),
        )
        for a in ("jun", "emre")
    )
    world = open_day(
        seed=3,
        regime="dispatcher",
        executor="synthetic",
        settings=settings(rates=dict.fromkeys(DEPARTMENTS, 0.0)),
        layout=reference_layout(),
        departments=DEPARTMENTS,
        tasks=TASKS,
        agents=pair,
        day=1,
        clock=0,
    ).world
    world = step(world, Tick()).world
    return replace(world, cases=(Case(id="d1c0001", department="retail", task_id="4", queued=1),))


@given("two equal idle agents, one seated in retail and one in telecom, and a retail case")
def two_agents(ctx: Ctx) -> None:
    ctx.world = _two_agent_world()
    assert {w.id: w.room for w in ctx.world.workers} == {"jun": "retail", "emre": "telecom"}


@when("the dispatcher allocates twice with the same seed")
def twice(ctx: Ctx) -> None:
    assert ctx.world is not None
    ctx.actions = [allocate(ctx.world), allocate(_two_agent_world())]


@then("it chooses the same agent both times")
def same_agent(ctx: Ctx) -> None:
    assert ctx.actions[0] == ctx.actions[1]


@then("it chooses the agent already seated in retail")
def seated_one(ctx: Ctx) -> None:
    assert ctx.actions[0] == (Take(agent="jun", case="d1c0001"),)


@given("the reference floor with a flooded retail queue and an idle badge holder elsewhere")
def flooded_world(ctx: Ctx) -> None:
    world = _quiet("dispatcher")
    busy = {"ava", "gus", "jun"}
    workers = tuple(
        replace(w, status="working", case=f"busy-{w.id}") if w.id in busy else w
        for w in world.workers
    )
    held = tuple(
        Case(id=f"busy-{a}", department="retail", task_id="9", queued=0, agent=a, started=1)
        for a in sorted(busy)
    )
    waiting_cases = tuple(
        Case(id=f"d1c00{i:02d}", department="retail", task_id=str(i), queued=2) for i in range(5)
    )
    ctx.world = replace(world, workers=workers, cases=(*held, *waiting_cases))


@when("the dispatcher allocates")
def dispatcher_allocates(ctx: Ctx) -> None:
    assert ctx.world is not None
    ctx.actions = [allocate(ctx.world)]


@then("at least one agent from another room walks to retail")
def helper_walks(ctx: Ctx) -> None:
    goes = [a for a in ctx.actions[0] if isinstance(a, Go)]
    assert goes
    assert all("retail" in BADGES[a.agent] for a in goes)


@when("the fixed regime allocates the same world")
def fixed_allocates(ctx: Ctx) -> None:
    assert ctx.world is not None
    ctx.actions = [allocate(replace(ctx.world, regime="fixed"))]


@then("no agent walks")
def nobody_walks(ctx: Ctx) -> None:
    assert not any(isinstance(a, Go) for a in ctx.actions[0])


def _context(agent: str, lessons: tuple[Lesson, ...] = ()) -> AgentContext:
    return AgentContext(
        agent=agent,
        harness="habitat.dspy_react",
        instructions={"triage": "Classify.", "resolve": "Resolve."},
        lessons=lessons,
    )


@given("two agents with equal instructions, lessons, harness and model routes")
def equal_agents(ctx: Ctx) -> None:
    ctx.contexts = [_context("ava"), _context("ben")]
    models = {"triage": "ollama/gemma4", "resolve": "ollama/gemma4"}
    ctx.classes = [configuration_class(c, c.harness, models) for c in ctx.contexts]


@then("their configuration classes are equal")
def classes_equal(ctx: Ctx) -> None:
    assert ctx.classes[0] == ctx.classes[1]


@when("one of them gains a lesson")
def gains_lesson(ctx: Ctx) -> None:
    lesson = Lesson(text="Check the order id before cancelling.", cites=("ep1",))
    changed = _context("ben", (lesson,))
    models = {"triage": "ollama/gemma4", "resolve": "ollama/gemma4"}
    ctx.classes[1] = configuration_class(changed, changed.harness, models)


@then("their configuration classes differ")
def classes_differ(ctx: Ctx) -> None:
    assert ctx.classes[0] != ctx.classes[1]


@given("a score matrix with two attempts for retail task 5")
def a_matrix(ctx: Ctx) -> None:
    ctx.matrix = ScoreMatrix(
        workspace="commerce-demo",
        profile="test",
        built_from="matrix-run",
        tasks={"retail": ("5",)},
        classes={"gus": "cfg:a"},
        cells=(
            Cell(
                configuration="cfg:a",
                department="retail",
                task_id="5",
                attempts=(
                    Attempt(passed=True, minutes=7, episode_id="e1"),
                    Attempt(passed=False, minutes=11, episode_id="e2"),
                ),
            ),
        ),
    )


@when("the matrix executor answers a case of retail task 5")
def matrix_answers(ctx: Ctx) -> None:
    assert ctx.matrix is not None
    ctx.outcomes = [
        matrix_outcome(ctx.matrix, 0, "d1c0007", "gus", "retail", "5") for _ in range(3)
    ]


@then("the outcome is one of the two recorded attempts")
def recorded(ctx: Ctx) -> None:
    first = ctx.outcomes[0]
    assert first is not None
    assert (first.passed, first.minutes, first.episode_id) in {(True, 7, "e1"), (False, 11, "e2")}


@then("the same seed, case and agent always give the same attempt")
def same_attempt(ctx: Ctx) -> None:
    assert ctx.outcomes[0] == ctx.outcomes[1] == ctx.outcomes[2]
    assert ctx.matrix is not None
    picks = {
        matrix_outcome(ctx.matrix, 0, f"d1c{i:04d}", "gus", "retail", "5").passed  # type: ignore[union-attr]
        for i in range(40)
    }
    assert picks == {True, False}


VALID = {
    "version": 0,
    "kind": "allocation",
    "departments": ["retail", "telecom"],
    "seeds": [0, 1],
    "arms": {"fixed": {"regime": "fixed"}, "dispatcher": {"regime": "dispatcher"}},
}


@given(parsers.parse("an allocation spec with {problem}"))
def bad_spec(ctx: Ctx, problem: str) -> None:
    spec: dict[str, object] = {**VALID}
    match problem:
        case "an arm with an unknown regime":
            spec["arms"] = {"fixed": {"regime": "fixed"}, "market": {"regime": "market"}}
        case "no seeds":
            spec["seeds"] = []
        case "a department not in the workspace":
            spec["departments"] = ["retail", "insurance"]
        case _:
            raise AssertionError(problem)
    ctx.spec = spec


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_allocation_spec(ctx.spec, "allocation.yaml", DEPARTMENTS)


@then(parsers.parse("it is refused naming {named}"))
def refused(ctx: Ctx, named: str) -> None:
    assert isinstance(ctx.loaded, tuple)
    assert ctx.loaded
    paths = " ".join(p.path or "" for p in ctx.loaded)
    expected = {"the arm": "arms.market", "seeds": "seeds", "departments": "departments"}[named]
    assert expected in paths


def test_a_valid_spec_loads() -> None:
    assert isinstance(load_allocation_spec(VALID, "allocation.yaml", DEPARTMENTS), AllocationSpec)


def test_clock_is_recorded_every_five_minutes() -> None:
    _, emitted = run_day("fixed", settings(rates=dict.fromkeys(DEPARTMENTS, 0.0)))
    minutes = [e.payload.minute for e in emitted if isinstance(e.payload, ClockAdvanced)]
    assert minutes[:3] == [0, 5, 10]
