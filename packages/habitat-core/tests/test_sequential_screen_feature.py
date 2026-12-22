"""Step definitions for features/sequential_screen.feature (design note 154 §4)."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab_types import LocatedTurn, PointAnswers, ScreenPoint, ScreenVerdict
from habitat_core.scenarios import screen_verdict
from habitat_core.sequential_screen import ALPHA, needs_more, operating

scenarios("sequential_screen.feature")


class Ctx:
    def __init__(self) -> None:
        self.points: tuple[ScreenPoint, ...] = ()
        self.answers: tuple[PointAnswers, ...] = ()
        self.wins = self.losses = self.asks = 0
        self.verdict: ScreenVerdict | None = None
        self.found: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _point(failure: bool, action: int) -> ScreenPoint:
    kind = "wrong_write" if failure else "decisive_write"
    return ScreenPoint(
        episode="e1", department="airline", task_id="t", seed=0, failure=failure,
        turn=LocatedTurn(kind=kind, action=action, turn=2 * action),
    )  # fmt: skip


@given(
    parsers.parse(
        "a screen of one failure point and one canary whose candidate won {wins:d} and lost "
        "{losses:d} in {asks:d} asks a point"
    )
)
def screen_of(ctx: Ctx, wins: int, losses: int, asks: int) -> None:
    ctx.points = (_point(True, 4), _point(False, 6))
    # At the failure point: `wins` asks right only for the candidate, then wrong for both.
    start = ("wrong_write",) * asks
    mine = ("expected_write",) * wins + ("wrong_write",) * (asks - wins)
    # At the canary: `losses` asks right only for the start, then right for both.
    canary_start = ("expected_write",) * asks
    canary_mine = ("wrong_write",) * losses + ("expected_write",) * (asks - losses)
    ctx.answers = (
        PointAnswers(point=0, asks=asks, start_right=0, candidate_right=wins,
                     start_classes=start, candidate_classes=mine),  # type: ignore[arg-type]
        PointAnswers(point=1, asks=asks, start_right=asks, candidate_right=asks - losses,
                     start_classes=canary_start, candidate_classes=canary_mine),  # type: ignore[arg-type]
    )  # fmt: skip
    ctx.wins, ctx.losses, ctx.asks = wins, losses, asks


@when("it is decided sequentially")
def decided(ctx: Ctx) -> None:
    ctx.verdict = screen_verdict(ctx.points, ctx.answers, "prompt", sequential=True)


def _verdict(ctx: Ctx) -> ScreenVerdict:
    assert ctx.verdict is not None
    return ctx.verdict


@then(
    parsers.parse(
        'it is not positive, not settled, and its reason says "not settled after {asks:d} asks '
        'a point"'
    )
)
def not_settled(ctx: Ctx, asks: int) -> None:
    verdict = _verdict(ctx)
    assert (verdict.wins, verdict.losses) == (ctx.wins, ctx.losses)
    assert not verdict.positive
    assert not verdict.settled
    assert verdict.reason.startswith(f"not settled after {asks} asks a point")


@then('its reason does not say "no gain" or "worse"')
def not_no_gain(ctx: Ctx) -> None:
    reason = _verdict(ctx).reason
    assert "no gain" not in reason
    assert "worse" not in reason


@then(
    parsers.parse(
        "it is positive on the quality route, settled, and its reason names {asks:d} asks a point"
    )
)
def positive(ctx: Ctx, asks: int) -> None:
    verdict = _verdict(ctx)
    assert verdict.positive
    assert verdict.route == "quality"
    assert verdict.settled
    assert f"sequential, {asks} asks a point" in verdict.reason


@then("a screen with these counts asks no further round")
def no_further(ctx: Ctx) -> None:
    assert not needs_more(ctx.wins, ctx.losses, ctx.asks)


@then(parsers.parse("a screen with {wins:d} wins and {losses:d} losses after {asks:d} asks {what}"))
def goes_on(wins: int, losses: int, asks: int, what: str) -> None:
    assert needs_more(wins, losses, asks) == (what == "goes on")


@then(parsers.parse("no screen goes on at {asks:d} asks"))
def none_at_cap(asks: int) -> None:
    assert not any(needs_more(w, l, asks) for w in range(8) for l in range(8))  # noqa: E741


@then(
    "for 1 to 15 discordant pairs a round, a change no better ends better in at most 5% of screens"
)
def error_rate() -> None:
    for pairs in range(1, 16):
        assert operating(pairs, 0.5)["better"] <= ALPHA, pairs


@then(
    "a change whose pairs are wins 8 times in 10 ends better in most screens with 8 or more pairs "
    "a round"
)
def power() -> None:
    for pairs in range(8, 16):
        assert operating(pairs, 0.8)["better"] > 0.5, pairs
