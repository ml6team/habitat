"""Step definitions for features/journey_lineages.feature (note 119 amendment of 21 Oct 2026)."""

from typing import Any

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.baseline import LineageSettings, held_out_draw, held_out_name
from habitat_core.pools import PoolTask
from habitat_core.splits import SplitLock

scenarios("journey_lineages.feature")

JOURNEY = {"companies": {"retail": "gus", "airline": "dev"}}
DRAW = {"seed": 1, "size": 1, "block": 1}


class Ctx:
    def __init__(self) -> None:
        self.error = ""
        self.lineage: LineageSettings | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def refused(ctx: Ctx, body: dict[str, Any]) -> None:
    try:
        LineageSettings.model_validate(body)
    except ValidationError as error:
        ctx.error = str(error)
    else:
        ctx.error = ""


@when("a lineage over journeys holds a selection part")
def with_selection(ctx: Ctx) -> None:
    refused(ctx, {"department": "commerce", "selection": True,
                  "held_out": {"journeys": {}}, "draw": DRAW, "journey": JOURNEY})  # fmt: skip


@when("a lineage over journeys draws from a pool")
def from_split(ctx: Ctx) -> None:
    held_out = {"pool": "telecom-full"}
    refused(ctx, {"department": "commerce", "selection": False,
                  "held_out": held_out, "draw": DRAW, "journey": JOURNEY})  # fmt: skip


@when("a journeys source names a company but draws journeys")
def company_journeys(ctx: Ctx) -> None:
    refused(ctx, {"department": "airline", "selection": False,
                  "held_out": {"journeys": {"company": "airline"}}, "draw": DRAW})  # fmt: skip


@then(parsers.parse("it is refused saying {words}"))
def refused_saying(ctx: Ctx, words: str) -> None:
    expected = {
        "journeys hold no selection part": "holds no selection part",
        "it draws journeys": "draws journeys",
        "a company goes with steps": "names a company exactly when it draws steps",
    }[words]
    assert expected in ctx.error, ctx.error


@given("a lineage over the journeys' airline steps as base tasks")
def airline_steps(ctx: Ctx) -> None:
    ctx.lineage = LineageSettings.model_validate(
        {"department": "airline", "agent": "dev", "selection": False,
         "held_out": {"journeys": {"company": "airline", "form": "base"}}, "draw": DRAW}
    )  # fmt: skip


@then(parsers.parse('its draw is named "{name}"'))
def named(ctx: Ctx, name: str) -> None:
    assert ctx.lineage is not None
    assert held_out_name(ctx.lineage) == name


@then("without a listing its draw is refused, and with one it holds the listed task")
def drawn(ctx: Ctx) -> None:
    assert ctx.lineage is not None
    lock = SplitLock.model_validate({"version": 0, "policy": "p", "departments": {}})
    assert isinstance(held_out_draw(ctx.lineage, lock), tuple)
    found = held_out_draw(ctx.lineage, lock, (PoolTask(id="7", case_type="airline"),))
    assert not isinstance(found, tuple)
    assert found.blocks == (("7",),)
