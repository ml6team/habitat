"""Step definitions for features/screen.feature (design note 141 §2)."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.lab_types import LocatedTurn, PointAnswers, ScreenPoint, TurnKind
from habitat_core.screen import chosen_variant, screen_score, screenable, screened_points

scenarios("screen.feature")


def _point(n: int, *, failure: bool, kind: TurnKind = "wrong_write") -> ScreenPoint:
    return ScreenPoint(
        episode=f"e{n}", department="retail", task_id=str(n), seed=0, failure=failure,
        turn=LocatedTurn(kind=kind if failure else "decisive_write", action=3, turn=5),
    )  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.points: list[ScreenPoint] = []
        self.answers: list[list[PointAnswers]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a screen of 4 failure points and 4 canaries")
def four_and_four(ctx: Ctx) -> None:
    ctx.points = [_point(n, failure=n < 4) for n in range(8)]


def _answers(
    points: list[ScreenPoint], better: set[int], worse: set[int], tokens: int = 500
) -> list[PointAnswers]:
    """The start right once of 3 at each point; the variant twice where `better`, never where
    `worse`, else once."""
    return [
        PointAnswers(
            point=i, asks=3, start_right=1,
            candidate_right=2 if i in better else 0 if i in worse else 1,
            start_tokens=tokens, candidate_tokens=tokens,
        )
        for i in range(len(points))
    ]  # fmt: skip


@when("a variant is right as often as the start at every point")
def as_often(ctx: Ctx) -> None:
    ctx.answers = [_answers(ctx.points, set(), set())]


@when(
    "a variant is right more often than the start at 1 failure point and less often at 2 canaries"
)
def one_and_two(ctx: Ctx) -> None:
    ctx.answers = [_answers(ctx.points, {0}, {4, 5})]


@then(parsers.parse("it has {fixes:d} fix and {breaks:d} breaks"))
@then(parsers.parse("it has {fixes:d} fixes and {breaks:d} breaks"))
def has(ctx: Ctx, fixes: int, breaks: int) -> None:
    found = screen_score(ctx.points, ctx.answers[0])
    assert (found.fixes, found.breaks) == (fixes, breaks)


@then("it is screened out")
def out(ctx: Ctx) -> None:
    assert screen_score(ctx.points, ctx.answers[0]).screened_out


@when(
    "variant 1 fixes 2 and breaks 1, variant 2 fixes 2 and breaks 0 at 900 tokens, variant 3 "
    "fixes 3 and breaks 1 at 600 tokens"
)
def three_variants(ctx: Ctx) -> None:
    ctx.answers = [
        _answers(ctx.points, {0, 1}, {4}),
        _answers(ctx.points, {0, 1}, set(), tokens=900),
        _answers(ctx.points, {0, 1, 2}, {4}, tokens=600),
    ]


@then(parsers.parse("variant {n:d} is chosen"))
def chosen(ctx: Ctx, n: int) -> None:
    scores = [screen_score(ctx.points, a) for a in ctx.answers]
    assert chosen_variant(scores) == n - 1


def _diagnosis(kinds: list[str]) -> list[ScreenPoint]:
    return [_point(n, failure=True, kind=k) for n, k in enumerate(kinds)]  # type: ignore[arg-type]


@then("a diagnosis with 1 wrong write and 3 missing writes has no screen")
def too_few() -> None:
    points = _diagnosis(["wrong_write", "missing_write", "missing_write", "missing_write"])
    assert screened_points(points) == ()


@then("a diagnosis with 1 wrong write and 1 unwarranted transfer has a screen")
def enough() -> None:
    points = [*_diagnosis(["wrong_write", "transfer"]), _point(9, failure=False)]
    found: Any = screened_points(points)
    assert len(found) == 3


@then(parsers.parse('a "{a}", "{b}" or "{c}" change is screened'))
def is_screened(a: str, b: str, c: str) -> None:
    assert all(screenable(s) for s in (a, b, c))  # type: ignore[arg-type]


@then(parsers.parse('a "{a}", "{b}" or "{c}" change is not'))
def not_screened(a: str, b: str, c: str) -> None:
    assert not any(screenable(s) for s in (a, b, c))  # type: ignore[arg-type]


@then(
    "of a team diagnosis with 2 wrong writes by gus, 2 by jun and canaries by both, the screen "
    "for gus asks at gus's 2 failure points and gus's canaries only"
)
def learnt_seat_only() -> None:
    def seated(n: int, seat: str, *, failure: bool) -> ScreenPoint:
        point = _point(n, failure=failure)
        return point.model_copy(update={"turn": point.turn.model_copy(update={"seat": seat})})

    points = [
        seated(0, "gus", failure=True), seated(1, "jun", failure=True),
        seated(2, "gus", failure=True), seated(3, "jun", failure=True),
        seated(4, "gus", failure=False), seated(5, "jun", failure=False),
    ]  # fmt: skip
    found = screened_points(points, seat="gus")
    assert [p.episode for p in found] == ["e0", "e2", "e4"]
