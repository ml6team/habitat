"""Step definitions for features/handover.feature (design note 105 §7)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.handover import (
    Beta,
    DepartmentEffect,
    FrontierRecord,
    HandOver,
    RoundRecord,
    hand_over,
    proposals_per_success,
)

scenarios("handover.feature")

ROUND_EUR = 6.0
ROUND_EPISODES = 80
TASKS = 60


class Ctx:
    def __init__(self) -> None:
        self.rounds: list[RoundRecord] = []
        self.frontiers: list[FrontierRecord] = []
        self.effects: list[DepartmentEffect] = []
        self.handover: HandOver | None = None
        self.children = Beta(a=1, b=1)
        self.estimate = 0.0


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def folded(ctx: Ctx) -> HandOver:
    assert ctx.handover is not None
    return ctx.handover


@given(
    parsers.parse(
        "a finished comparison run whose {layer} round proposed {proposed:d} children and "
        "accepted {accepted:d}"
    )
)
def a_round(ctx: Ctx, layer: str, proposed: int, accepted: int) -> None:
    ctx.rounds.append(
        RoundRecord(
            layer=layer,
            proposed=proposed,
            accepted=accepted,
            candidate=True,
            spend_eur=ROUND_EUR,
            episodes=ROUND_EPISODES,
        )
    )


@given(parsers.parse("whose frontier kept {kept:d} of {played:d} arms"))
def a_frontier(ctx: Ctx, kept: int, played: int) -> None:
    ctx.frontiers.append(
        FrontierRecord(role="resolve", played=played, kept=kept, spend_eur=5.5, episodes=72)
    )


@given(
    parsers.parse("whose {layer} candidate gained {first:g} points on {d1} and {second:g} on {d2}")
)
def effects(ctx: Ctx, layer: str, first: float, d1: str, second: float, d2: str) -> None:
    ctx.effects += [
        DepartmentEffect(layer=layer, department=d1, gain=first / 100, tasks=TASKS),
        DepartmentEffect(layer=layer, department=d2, gain=second / 100, tasks=TASKS),
    ]


@when("its hand-over is folded")
def fold(ctx: Ctx) -> None:
    ctx.handover = hand_over(ctx.rounds, ctx.frontiers, ctx.effects)


@then(parsers.parse("the yield of GEPA children is Beta({a:d}, {b:d})"))
def children_yield(ctx: Ctx, a: int, b: int) -> None:
    assert folded(ctx).yields.children == Beta(a=a, b=b)


@then(parsers.parse("the yield of frontier arms is Beta({a:d}, {b:d})"))
def arms_yield(ctx: Ctx, a: int, b: int) -> None:
    assert folded(ctx).yields.arms == Beta(a=a, b=b)


@then(
    parsers.parse(
        "the effects are {first:g} points on {d1} and {second:g} on {d2}, never only their mean"
    )
)
def per_department(ctx: Ctx, first: float, d1: str, second: float, d2: str) -> None:
    found = {e.department: e.gain for e in folded(ctx).effects}
    assert found == pytest.approx({d1: first / 100, d2: second / 100})


@then(parsers.parse("the {layer} layer has one curve point with its spend and its gain"))
def curve_point(ctx: Ctx, layer: str) -> None:
    points = [p for p in folded(ctx).curve if p.layer == layer]
    assert len(points) == 1
    point = points[0]
    assert point.spend_eur == ROUND_EUR
    assert point.episodes == ROUND_EPISODES
    # Tasks weigh the departments; both played the same number here.
    assert point.gain == pytest.approx(sum(e.gain for e in ctx.effects) / len(ctx.effects))


def test_a_layer_without_a_candidate_is_zero_gain_at_its_spend() -> None:
    """B105.5 as the hand-over reads it: "none" is a curve point at zero gain."""
    stopped = RoundRecord(
        layer="harness", proposed=3, accepted=0, candidate=False, spend_eur=8.0, episodes=90
    )
    handover = hand_over([stopped], [], [])
    assert [(p.layer, p.spend_eur, p.gain) for p in handover.curve] == [("harness", 8.0, 0.0)]
    assert handover.yields.rounds == Beta(a=1, b=2)


@given(parsers.parse("a hand-over whose GEPA children yield is Beta({a:d}, {b:d})"))
def children_beta(ctx: Ctx, a: int, b: int) -> None:
    ctx.children = Beta(a=a, b=b)


@when("the next run estimates how many proposals buy one accepted child")
def estimate(ctx: Ctx) -> None:
    ctx.estimate = proposals_per_success(ctx.children)


@then(parsers.parse("it estimates {numerator:d} / {denominator:d} proposals per accepted child"))
def estimated(ctx: Ctx, numerator: int, denominator: int) -> None:
    assert ctx.estimate == pytest.approx(numerator / denominator)
