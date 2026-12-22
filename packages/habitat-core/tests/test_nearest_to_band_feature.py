"""Step definitions for features/nearest_to_band.feature (design note 144, B144.32)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.environment import Scored, curriculum, nearest_to_band

scenarios("nearest_to_band.feature")


class Ctx:
    def __init__(self) -> None:
        self.scored: tuple[Scored, ...] = ()
        self.band: tuple[float, float] = (0.3, 0.7)
        self.found: tuple[str, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("scored variants")
def scored_variants(ctx: Ctx, datatable: list[list[str]]) -> None:
    header, *rows = datatable
    found: list[Scored] = []
    for row in rows:
        cells = dict(zip(header, row, strict=True))
        found.append(
            Scored(
                candidate=cells["candidate"], task_id=cells["task"],
                solvable=cells["solvable"] == "yes", rollouts=int(cells["rollouts"]),
                passes=int(cells["passes"]), touches=int(cells["touches"]),
                errors=int(cells["errors"]),
            )
        )  # fmt: skip
    ctx.scored = tuple(found)


@when(
    parsers.parse(
        "the nearest variant to the band of {low:g} to {high:g} is drawn, keeping {keep:d}"
    )
)
def drawn(ctx: Ctx, low: float, high: float, keep: int) -> None:
    ctx.band = (low, high)
    ctx.found = nearest_to_band(ctx.scored, ctx.band, keep)


@then("nothing is proposed")
def nothing(ctx: Ctx) -> None:
    assert ctx.found == ()


@then(parsers.parse("the proposal is {candidate}"))
def proposal(ctx: Ctx, candidate: str) -> None:
    assert ctx.found == (candidate,)


@then("the curriculum in that band is empty")
def empty_curriculum(ctx: Ctx) -> None:
    assert curriculum(ctx.scored, ctx.band, 1) == ()


@then(parsers.parse("the proposals are {first}, {second} and {third}, in that order"))
def proposals(ctx: Ctx, first: str, second: str, third: str) -> None:
    assert ctx.found == (first, second, third)
