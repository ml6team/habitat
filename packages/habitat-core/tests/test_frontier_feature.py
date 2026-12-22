"""Step definitions for features/frontier.feature (design note 106). Pure: arms' outcomes built
in the test; B106.6 by seeded simulation of the success e-process."""

import random

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.frontier import (
    ArmRecord,
    Elimination,
    TaskOutcome,
    eliminate,
    frontier_probability,
    should_stop,
    success_eprocess,
)

scenarios("frontier.feature")

# The elimination scenarios name no seed; any fixed one reads the same.
ELIMINATION_SEED = 1


class Ctx:
    def __init__(self) -> None:
        self.passes: dict[str, list[bool]] = {}
        self.costs: dict[str, float] = {}
        self.estimates: list[dict[str, float]] = []
        self.p_a = 0.0
        self.p_b = 0.0
        self.peaks: list[float] = []
        self.elimination: Elimination | None = None
        self.probabilities: list[float] = []
        self.dropped_last_batch = True
        self.stops: bool | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def records(ctx: Ctx) -> list[ArmRecord]:
    """Every arm on the same tasks in the same order, at its own cost on every task."""
    return [
        ArmRecord(
            arm=arm,
            outcomes=tuple(
                TaskOutcome(task=f"t{i:03}", passed=passed, cost=ctx.costs[arm])
                for i, passed in enumerate(passes)
            ),
        )
        for arm, passes in ctx.passes.items()
    ]


def peaks(p_a: float, p_b: float, tasks: int, runs: int, seed: int) -> list[float]:
    """The highest value the success e-process of arm a against arm b reaches in each of `runs`
    simulated runs of `tasks` paired tasks, each arm resolving independently. Pure: seeded."""
    rng = random.Random(seed)

    def run() -> float:
        pairs = [(rng.random() < p_a, rng.random() < p_b) for _ in range(tasks)]
        return max(success_eprocess(pairs), default=1.0)

    return [run() for _ in range(runs)]


# --- B106.5: the frontier probability ------------------------------------------------------


@given(parsers.parse('arm "{arm}" resolved {passed:d} of {tasks:d} tasks at ${cost:g} each'))
def resolved(ctx: Ctx, arm: str, passed: int, tasks: int, cost: float) -> None:
    ctx.passes[arm] = [i < passed for i in range(tasks)]
    ctx.costs[arm] = cost


@when(parsers.parse("the frontier probabilities are estimated with seed {seed:d}"))
def estimate(ctx: Ctx, seed: int) -> None:
    ctx.estimates = [frontier_probability(records(ctx), seed=seed)]


@when(parsers.parse("the frontier probabilities are estimated twice with seed {seed:d}"))
def estimate_twice(ctx: Ctx, seed: int) -> None:
    ctx.estimates = [frontier_probability(records(ctx), seed=seed) for _ in range(2)]


@then(parsers.parse('"{arm}" has frontier probability {probability:g}'))
def has_probability(ctx: Ctx, arm: str, probability: float) -> None:
    (estimate,) = ctx.estimates
    assert estimate[arm] == probability


@then(parsers.parse("each arm has frontier probability above {probability:g}"))
def each_above(ctx: Ctx, probability: float) -> None:
    (estimate,) = ctx.estimates
    assert set(estimate) == set(ctx.passes)
    assert all(p > probability for p in estimate.values()), estimate


@then("both estimates are equal")
def both_equal(ctx: Ctx) -> None:
    first, second = ctx.estimates
    assert first == second
    assert set(first) == set(ctx.passes)


# --- B106.6: the success e-process by simulation --------------------------------------------


@given(
    parsers.parse(
        "two arms that each resolve a task with probability {probability:g}, independently"
    )
)
def equal_arms(ctx: Ctx, probability: float) -> None:
    ctx.p_a = ctx.p_b = probability


@given(
    parsers.parse("an arm resolving with probability {p_a:g} and another with probability {p_b:g}")
)
def unequal_arms(ctx: Ctx, p_a: float, p_b: float) -> None:
    ctx.p_a, ctx.p_b = p_a, p_b


@when(
    parsers.parse(
        "the success e-process runs over {tasks:d} tasks in {runs:d} simulated runs with "
        "seed {seed:d}"
    )
)
def simulate(ctx: Ctx, tasks: int, runs: int, seed: int) -> None:
    ctx.peaks = peaks(ctx.p_a, ctx.p_b, tasks, runs, seed)


@then(parsers.parse("it ever reaches {level:g} in at most {percent:g}% of the runs"))
def seldom_reaches(ctx: Ctx, level: float, percent: float) -> None:
    crossed = sum(peak >= level for peak in ctx.peaks)
    assert crossed / len(ctx.peaks) <= percent / 100, f"{crossed} of {len(ctx.peaks)}"


@then(parsers.parse("it reaches {level:g} in more than half of the runs"))
def mostly_reaches(ctx: Ctx, level: float) -> None:
    crossed = sum(peak >= level for peak in ctx.peaks)
    assert crossed / len(ctx.peaks) > 0.5, f"{crossed} of {len(ctx.peaks)}"


# --- B106.7: elimination -------------------------------------------------------------------


@given(
    parsers.parse(
        'arms "{a}" and "{b}" played {tasks:d} paired tasks, "{winner}" winning {wins:d} '
        "discordant pairs and losing {losses:d}"
    )
)
def paired(ctx: Ctx, a: str, b: str, tasks: int, winner: str, wins: int, losses: int) -> None:
    assert winner == a
    concordant = tasks - wins - losses
    # Concordant pairs alternate between both resolving and neither resolving.
    both = [i % 2 == 0 for i in range(concordant)]
    ctx.passes[a] = [True] * wins + [False] * losses + both
    ctx.passes[b] = [False] * wins + [True] * losses + both


@given(parsers.parse('"{a}" cost ${cost_a:g} and "{b}" ${cost_b:g} on every task'))
def costs(ctx: Ctx, a: str, cost_a: float, b: str, cost_b: float) -> None:
    ctx.costs[a], ctx.costs[b] = cost_a, cost_b


@when("the batch's elimination runs")
def run_elimination(ctx: Ctx) -> None:
    ctx.elimination = eliminate(records(ctx), seed=ELIMINATION_SEED)


def elimination(ctx: Ctx) -> Elimination:
    assert ctx.elimination is not None
    return ctx.elimination


@then(parsers.parse('"{arm}" is dropped for its frontier probability'))
def dropped_for_probability(ctx: Ctx, arm: str) -> None:
    result = elimination(ctx)
    (drop,) = (d for d in result.drops if d.arm == arm)
    assert "probability" in drop.reasons
    assert drop.probability == result.probabilities[arm] < 0.05
    assert arm not in result.survivors


@then(parsers.parse('"{arm}" plays on'))
def plays_on(ctx: Ctx, arm: str) -> None:
    result = elimination(ctx)
    assert arm in result.survivors
    assert all(d.arm != arm for d in result.drops)


@then(
    parsers.parse(
        '"{arm}" is dropped as dominated by "{by}", with both e-values at least {level:g}'
    )
)
def dropped_as_dominated(ctx: Ctx, arm: str, by: str, level: float) -> None:
    result = elimination(ctx)
    (drop,) = (d for d in result.drops if d.arm == arm)
    assert "dominated" in drop.reasons
    assert drop.dominated_by is not None
    assert drop.dominated_by.by == by
    assert drop.dominated_by.success >= level
    assert drop.dominated_by.cost >= level
    assert arm not in result.survivors
    assert by in result.survivors


# --- B106.8: the stop rule -----------------------------------------------------------------


@given(parsers.parse("surviving arms with frontier probabilities {first:g} and {second:g}"))
def surviving(ctx: Ctx, first: float, second: float) -> None:
    ctx.probabilities = [first, second]


@given("the last batch dropped no arm")
def dropped_none(ctx: Ctx) -> None:
    ctx.dropped_last_batch = False


@when("the stop rule is read")
def read_stop(ctx: Ctx) -> None:
    ctx.stops = should_stop(ctx.probabilities, dropped_last_batch=ctx.dropped_last_batch)


@then("the role's search stops")
def stops(ctx: Ctx) -> None:
    assert ctx.stops is True


@then("the role's search goes on")
def goes_on(ctx: Ctx) -> None:
    assert ctx.stops is False


def test_a_batch_that_dropped_an_arm_keeps_the_search_going() -> None:
    """B106.8: the stop rule waits for a batch that dropped nothing."""
    assert should_stop([0.97, 0.95], dropped_last_batch=True) is False
