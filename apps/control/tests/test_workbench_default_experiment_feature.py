"""Step definitions for features/workbench_default_experiment.feature (design note 156, D13).

The record is built in memory: each experiment's runs as `RunReading`s, so the default rule and
the agents' departments are read by the same pure functions the API calls."""

import pytest
from habitat_core.events import ScenariosRan
from habitat_core.lab_types import JourneyRecord, LabConfig, VisitRecord
from habitat_core.record import ExperimentRun
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.agents import agents_view
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, default_experiment
from habitat_control.core.workbench.reading import LoopFact, RunReading

scenarios("workbench_default_experiment.feature")

LEARNING = "learning"
BASELINE_ONLY = "baseline-only"
FIXED = "fixed"
FIXED_LATER = "fixed-later"


class Ctx:
    def __init__(self) -> None:
        self.record: Record | None = None
        # The runs, the one that changed last first (as the store lists them).
        self.newest_first: tuple[str, ...] = ()
        self.default: str | None = None
        self.agents: t.AgentsView | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(store: str, agent: str, run: str, seats: tuple[str, ...] = ()) -> VisitRecord:
    return VisitRecord(
        store=store, task="1", agent=agent, episode=f"{run}-{store}", run=run, outcome="pass",
        seats=seats,
    )  # fmt: skip


def _start(run: str, seats: tuple[str, ...] = ()) -> ScenariosRan:
    journey = JourneyRecord(
        scenario="shopping_trip", journey=f"{run}-j", outcome="pass",
        visits=(_visit("retail", "gus", run, seats),),
    )  # fmt: skip
    return ScenariosRan(
        purpose="start", layout="scenarios", config=LabConfig(agents={}), journeys=(journey,)
    )


def _reading(run: str, *, loop: bool = False, seats: tuple[str, ...] = ()) -> RunReading:
    """A run that holds an episode; with `loop`, one whose loop ranked an agent."""
    return RunReading(
        run=run,
        episodes={f"{run}-retail": "case"},
        agents={"gus": "Gus", "lena": "Lena"},
        departments={"retail": "Shop"},
        loop=LoopFact(agent="gus" if loop else None, store="retail", start=_start(run, seats)),
    )


def _record(ctx: Ctx, experiments: list[tuple[str, str, bool, bool]]) -> None:
    """`experiments` oldest first: each experiment's name, its run, whether it has a baseline
    condition and whether its loop ranked an agent."""
    rows: list[ExperimentRun] = []
    readings: dict[str, RunReading] = {}
    runs: list[str] = []
    for experiment, run, baseline, loop in experiments:
        if baseline:
            rows.append(
                ExperimentRun(experiment=experiment, run=f"{run}-b", part="baseline", position=0)
            )
            readings[f"{run}-b"] = _reading(f"{run}-b")
            runs.append(f"{run}-b")
        rows.append(ExperimentRun(experiment=experiment, run=run, part="loop", position=1))
        readings[run] = _reading(run, loop=loop)
        runs.append(run)
    ctx.record = Record(rows=tuple(rows), readings=readings)
    ctx.newest_first = tuple(reversed(runs))


@given(
    "an experiment with a learning loop, then one with only a baseline condition, then a "
    "fixed-configuration experiment that changed last"
)
def _three(ctx: Ctx) -> None:
    _record(
        ctx,
        [
            (LEARNING, "exp-learning-s0", True, True),
            (BASELINE_ONLY, "exp-baseline-only-s0", True, False),
            (FIXED, "exp-fixed-s0", False, False),
        ],
    )


@given(
    "an experiment with only a baseline condition, then a fixed-configuration experiment "
    "that changed last"
)
def _two(ctx: Ctx) -> None:
    _record(
        ctx,
        [
            (BASELINE_ONLY, "exp-baseline-only-s0", True, False),
            (FIXED, "exp-fixed-s0", False, False),
        ],
    )


@given("two fixed-configuration experiments")
def _fixed_two(ctx: Ctx) -> None:
    _record(
        ctx,
        [(FIXED, "exp-fixed-s0", False, False), (FIXED_LATER, "exp-fixed-later-s0", False, False)],
    )


@given("a fixed-configuration experiment whose Shop visit was held by two seats")
def _seats(ctx: Ctx) -> None:
    run = "exp-fixed-s0"
    ctx.record = Record(
        rows=(ExperimentRun(experiment=FIXED, run=run, part="loop", position=1),),
        readings={run: _reading(run, seats=("gus", "lena"))},
    )


@when("the default experiment is read")
def _default(ctx: Ctx) -> None:
    assert ctx.record is not None
    ctx.default = default_experiment(ctx.newest_first, ctx.record)


@when("its agents are read by name")
def _agents(ctx: Ctx) -> None:
    assert ctx.record is not None
    ctx.agents = agents_view(FIXED, ctx.record, Declared())


@then("it is the experiment with the learning loop")
def _learning(ctx: Ctx) -> None:
    assert ctx.default == LEARNING


@then("it is the experiment with the baseline condition")
def _baseline(ctx: Ctx) -> None:
    assert ctx.default == BASELINE_ONLY


@then("it is the one that changed last")
def _latest(ctx: Ctx) -> None:
    assert ctx.default == FIXED_LATER


@then("both seats carry the Shop's department and a title")
def _both_seats(ctx: Ctx) -> None:
    assert ctx.agents is not None
    rows = {a.agent: a for a in ctx.agents.agents}
    for seat in ("gus", "lena"):
        assert rows[seat].department == "retail"
        assert rows[seat].title
