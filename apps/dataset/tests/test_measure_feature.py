"""Step definitions for features/measure.feature (design note 159, B159.26, B159.34).
Offline."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_dataset.core.filters import Where
from habitat_dataset.core.measure import Group, Measure, answer, measure_of, measure_sql, suppressed
from habitat_dataset.core.query import Refused, one_select

scenarios("measure.feature")


class Ctx:
    def __init__(self) -> None:
        self.groups: list[Group] = []
        self.kept: tuple[Group, ...] = ()
        self.left_out = 0
        self.asked: Measure | Refused = Refused("")


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("groups of 12, 5, 4 and 1 cases")
def _(ctx: Ctx) -> None:
    ctx.groups = [Group({"agent": f"a{n}"}, n, {"rate": 0.5}) for n in (12, 5, 4, 1)]


@when("small groups are suppressed")
def _(ctx: Ctx) -> None:
    ctx.kept, ctx.left_out = suppressed(ctx.groups)


@then("the groups of 12 and 5 cases are kept")
def _(ctx: Ctx) -> None:
    assert [g.cases for g in ctx.kept] == [12, 5]


@then("the answer says 2 groups were left out")
def _(ctx: Ctx) -> None:
    assert ctx.left_out == 2
    said = answer(Measure("completion_rate", ("agent",), Where(), "learning", "step"), ctx.groups)
    assert said["left_out"] == 2
    assert [g["agent"] for g in said["groups"]] == ["a12", "a5"]
    assert "a4" not in str(said)
    assert "2 group(s) of fewer than 5 cases left out" in said["note"]


@when(
    parsers.re(
        r'a measure of "(?P<name>\w+)" by "(?P<by>\w+)" with the filter "(?P<given>\w*)" '
        r"is asked on the (?P<partition>learning|held-out) partition"
    )
)
def _(ctx: Ctx, name: str, by: str, given: str, partition: str) -> None:
    where = Where(case="case-1") if given == "case" else Where()
    ctx.asked = measure_of(name, [by], where, partition.replace("-", "_"))


@then(parsers.parse('it is refused, saying "{reason}"'))
def _(ctx: Ctx, reason: str) -> None:
    assert isinstance(ctx.asked, Refused), ctx.asked
    assert reason in ctx.asked.reason


@then(parsers.parse('its unit is "{unit}"'))
def _(ctx: Ctx, unit: str) -> None:
    assert isinstance(ctx.asked, Measure)
    assert ctx.asked.unit == unit
    statement, values = measure_sql(ctx.asked)
    # The measure is itself one SELECT over the contract's views, with no schema named.
    assert not isinstance(one_select(statement.replace("%s", "NULL")), Refused)
    assert "analysis" not in statement
    assert "record." not in statement
    assert values == ()
