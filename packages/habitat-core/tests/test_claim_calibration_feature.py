"""Step definitions for features/claim_calibration.feature (design note 167, part 10: the
exact error rates of a look schedule). The three rates of today's threshold are those of the
review of 16 Dec 2026."""

from dataclasses import dataclass

import pytest
from pytest_bdd import parsers, scenarios, then, when

from habitat_core.claim_calibration import Design, crossing, design, family_rate, thresholds

scenarios("../features/claim_calibration.feature")


@dataclass
class Ctx:
    design: Design | None = None
    rate: float = 0.0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _looks(looks: str) -> list[int]:
    return [int(n) for n in looks.split(",")]


def _design(ctx: Ctx) -> Design:
    assert ctx.design is not None
    return ctx.design


@when(
    parsers.parse(
        'a design of looks at "{looks}" untied tasks is calibrated for a change that wins '
        "{win:d} percent"
    )
)
def calibrated(ctx: Ctx, looks: str, win: int) -> None:
    ctx.design = design(_looks(looks), effect_win=win / 100)


@when(
    parsers.parse(
        'a design of looks at "{looks}" untied tasks is calibrated for {candidates:d} candidates'
    )
)
def calibrated_for(ctx: Ctx, looks: str, candidates: int) -> None:
    ctx.design = design(_looks(looks), effect_win=0.8, candidates=candidates)


@when(
    parsers.parse(
        'a change of no effect is read at the threshold {alpha:f} after "{looks}" untied tasks'
    )
)
def read(ctx: Ctx, alpha: float, looks: str) -> None:
    ctx.rate = crossing(_looks(looks), alpha)


@then(parsers.parse("the chance it crosses is {percent:f} percent"))
def crosses(ctx: Ctx, percent: float) -> None:
    assert round(100 * ctx.rate, 3) == percent


@then(parsers.parse("its false-claim rate is within {limit:d} percent"))
def within(ctx: Ctx, limit: int) -> None:
    found = _design(ctx)
    assert found.alpha is not None
    assert 0 < found.false_claim <= limit / 100


@then("it is not sufficient")
def not_sufficient(ctx: Ctx) -> None:
    assert not _design(ctx).sufficient


@then("it is sufficient")
def sufficient(ctx: Ctx) -> None:
    assert _design(ctx).sufficient
    assert "not relaxed" not in _design(ctx).text


@then(parsers.parse('it says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    assert words in _design(ctx).text


@then(parsers.parse("its threshold is below the one for {candidates:d} candidate"))
def below(ctx: Ctx, candidates: int) -> None:
    found = _design(ctx)
    other = design(found.looks, effect_win=0.8, candidates=candidates)
    assert found.alpha is not None
    assert other.alpha is not None
    assert found.alpha < other.alpha


@then(parsers.parse("the next larger threshold would exceed {limit:d} percent"))
def next_exceeds(ctx: Ctx, limit: int) -> None:
    found = _design(ctx)
    assert found.alpha is not None
    larger = next(a for a in thresholds(found.looks[-1]) if a > found.alpha)
    assert family_rate(crossing(found.looks, larger), found.candidates) > limit / 100
