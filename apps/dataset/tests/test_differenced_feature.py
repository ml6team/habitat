"""Step definitions for features/differenced.feature (design note 172, part 5: a held-out
measure may not difference an earlier one). Pure: no database."""

from dataclasses import dataclass, field

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.measure import differenced

scenarios("../features/differenced.feature")


@dataclass
class Ctx:
    earlier: list[tuple[dict[str, object], int]] = field(
        default_factory=list[tuple[dict[str, object], int]]
    )
    said: str | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _filters(text: str) -> dict[str, object]:
    pairs = (item.split("=", 1) for item in text.split(","))
    return {name.strip(): value.strip() for name, value in pairs}


@given(parsers.parse('an earlier held-out measure of {count:d} cases with the filters "{filters}"'))
def earlier(ctx: Ctx, count: int, filters: str) -> None:
    ctx.earlier.append((_filters(filters), count))


@when(parsers.parse('a held-out measure of {count:d} cases asks the filters "{filters}"'))
def asks(ctx: Ctx, count: int, filters: str) -> None:
    ctx.said = differenced(_filters(filters), count, ctx.earlier)


@then(parsers.parse('the measure is refused, saying "{words}"'))
def refused(ctx: Ctx, words: str) -> None:
    assert ctx.said == words


@then("the measure is not refused")
def answered(ctx: Ctx) -> None:
    assert ctx.said is None
