"""Step definitions for features/strategy_suite.feature (design note 173: experiments A and B
offline, and E simulated). Seeded emulations."""

from dataclasses import dataclass, field
from functools import cache

import pytest
from pytest_bdd import parsers, scenarios, then, when

from habitat_core.bottleneck_suite import CellResult, Learners, bottleneck, crossing
from habitat_core.strategy_suite import StrategyResult, suite

scenarios("../features/strategy_suite.feature")


@dataclass
class Ctx:
    results: tuple[StrategyResult, ...] = ()
    cells: tuple[CellResult, ...] = field(default_factory=tuple[CellResult, ...])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@cache
def _suite(runs: int) -> tuple[StrategyResult, ...]:
    return suite(runs)


def _of(ctx: Ctx, world: str, strategy: str) -> StrategyResult:
    (found,) = [r for r in ctx.results if r.world == world and r.strategy == strategy]
    return found


@when(parsers.parse("the strategy suite plays {runs:d} paired seeds"))
def plays(ctx: Ctx, runs: int) -> None:
    ctx.results = _suite(runs)


@when(
    parsers.parse(
        "the crossing plays {runs:d} seeds with learners right half the time at {groups:d} groups"
    )
)
def half(ctx: Ctx, runs: int, groups: int) -> None:
    ctx.cells = crossing(Learners(groups=groups), runs)


@when(
    parsers.parse(
        "the crossing plays {runs:d} seeds with a diagnosis right {d:d}% and a remedy valid "
        "{r:d}% of the time at {groups:d} groups"
    )
)
def rates(ctx: Ctx, runs: int, d: int, r: int, groups: int) -> None:
    ctx.cells = crossing(Learners(diagnosis=d / 100, remedy=r / 100, groups=groups), runs)


@then(parsers.parse('in "{world}" the new strategy keeps harm in no run'))
def no_harm(ctx: Ctx, world: str) -> None:
    assert _of(ctx, world, "new").harm_kept == 0


@then(
    parsers.parse("in \"{world}\" the new strategy's false verified share is below the baseline's")
)
def fewer_false(ctx: Ctx, world: str) -> None:
    assert _of(ctx, world, "new").false_verified < _of(ctx, world, "baseline").false_verified


@then(
    parsers.parse(
        'in "{world}" the new strategy spends no redundant minutes and the existing one does'
    )
)
def redundant(ctx: Ctx, world: str) -> None:
    assert _of(ctx, world, "new").redundant == 0
    assert _of(ctx, world, "existing").redundant > 0


@then(parsers.parse('in "{world}" the new strategy rejects harm after {minutes:d} minutes'))
def rejects(ctx: Ctx, world: str, minutes: int) -> None:
    assert _of(ctx, world, "new").reject_minutes == minutes


@then(parsers.parse('in "{world}" the existing strategy gains nothing and the new strategy gains'))
def inflated(ctx: Ctx, world: str) -> None:
    assert _of(ctx, world, "existing").gain == 0
    assert _of(ctx, world, "new").gain > 0


@then(
    parsers.parse(
        'in "{world}" the new strategy without memory spends more hours than the new strategy'
    )
)
def memory(ctx: Ctx, world: str) -> None:
    assert _of(ctx, world, "new without memory").hours > _of(ctx, world, "new").hours


@then(
    parsers.parse(
        'in "{world}" the new strategy misses more than the baseline and verifies falsely less '
        "often"
    )
)
def trade(ctx: Ctx, world: str) -> None:
    new, baseline = _of(ctx, world, "new"), _of(ctx, world, "baseline")
    assert new.missed > baseline.missed
    assert new.false_verified < baseline.false_verified


@then(parsers.parse("the bad remedy is verified in at most {share:d}% of runs"))
def bad(ctx: Ctx, share: int) -> None:
    assert {c.cell: c.verified for c in ctx.cells}["bad remedy"] <= share / 100


@then(parsers.parse("the unchanged agent is verified in at most {share:d}% of runs"))
def unchanged(ctx: Ctx, share: int) -> None:
    assert {c.cell: c.verified for c in ctx.cells}["unchanged agent"] <= share / 100


@then(parsers.parse('the reading says "{words}"'))
def reading(ctx: Ctx, words: str) -> None:
    said = bottleneck(ctx.cells)
    assert said.endswith(words), said
