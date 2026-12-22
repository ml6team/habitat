"""Step definitions for features/power_suite.feature (design note 176, part 1a: the power of a
held-out design). Seeded emulations."""

from dataclasses import dataclass, field
from functools import cache

import pytest
from pydantic import ValidationError
from pytest_bdd import parsers, scenarios, then, when

from habitat_core.power_suite import (
    DESIGNS,
    HeldOutDesign,
    Objective,
    PowerResult,
    group_state,
    power,
)

scenarios("../features/power_suite.feature")


@dataclass
class Ctx:
    results: tuple[PowerResult, ...] = ()
    pair: tuple[PowerResult, ...] = ()
    refused: bool = False
    built: dict[str, object] = field(default_factory=dict[str, object])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@cache
def _every(runs: int) -> tuple[PowerResult, ...]:
    return tuple(power(d, runs=runs) for d in DESIGNS)


def _of(ctx: Ctx, name: str) -> PowerResult:
    (found,) = [r for r in ctx.results if r.design.name == name]
    return found


@when(parsers.parse("the power suite plays {runs:d} runs of every design"))
def every(ctx: Ctx, runs: int) -> None:
    ctx.results = _every(runs)


@when(
    parsers.parse(
        'the power suite plays {runs:d} runs of "{name}" as pass or fail and with a 5-value '
        "objective whose parts always move together"
    )
)
def together(ctx: Ctx, runs: int, name: str) -> None:
    (design,) = [d for d in DESIGNS if d.name == name]
    moved = design.model_copy(update={"objective": Objective(levels=5, coupling=1.0)})
    ctx.pair = (power(design, runs=runs), power(moved, runs=runs))


_FIELDS = {
    "groups": ("groups", int),
    "plays a side": ("plays", int),
    "eligible share": ("eligible", float),
    "levels": ("levels", int),
    "coupling": ("coupling", float),
}


@when(parsers.re(r"a held-out design is built with (?P<name>.+) (?P<value>\S+)$"))
def built(ctx: Ctx, name: str, value: str) -> None:
    key, kind = _FIELDS[name]
    try:
        if key in ("levels", "coupling"):
            HeldOutDesign(
                name="refused", groups=12, eligible=1.0,
                objective=Objective.model_validate({key: kind(value)}),
            )  # fmt: skip
        else:
            HeldOutDesign.model_validate(
                {"name": "refused", "groups": 12, "eligible": 1.0, key: kind(value)}
            )
    except ValidationError:
        ctx.refused = True


@then("the design is refused")
def refused(ctx: Ctx) -> None:
    assert ctx.refused


@then(
    parsers.parse(
        "with no effect every design claims at most {share:g}% of the time at note 166's line"
    )
)
def null_166(ctx: Ctx, share: float) -> None:
    for r in ctx.results:
        assert r.false_at_note_166 <= share / 100, (r.design.name, r.false_at_note_166)


@then(
    parsers.parse(
        "with no effect every design claims at most {share:g}% of the time at the registered "
        "line of 12 groups"
    )
)
def null_registered(ctx: Ctx, share: float) -> None:
    for r in ctx.results:
        assert r.false_at_registered <= share / 100, (r.design.name, r.false_at_registered)


@then(
    parsers.parse(
        "with no effect every design claims at most {share:g}% of the time at the registered "
        "threshold of its own size"
    )
)
def null_own(ctx: Ctx, share: float) -> None:
    for r in ctx.results:
        assert r.false_at_own <= share / 100, (r.design.name, r.false_at_own)


@then(parsers.parse("a group whose arms total {a:d} and {b:d} over its plays is {state}"))
def state(a: int, b: int, state: str) -> None:
    assert group_state((a,), (b,)) == state


@then("both read the same detection at every line")
def same(ctx: Ctx) -> None:
    first, second = ctx.pair
    assert (first.at_note_166, first.at_registered, first.at_own) == (
        second.at_note_166, second.at_registered, second.at_own,
    )  # fmt: skip


@then(parsers.parse("detection is within {points:d} points of the plan's:"))
def plan_table(ctx: Ctx, points: int, datatable: list[list[str]]) -> None:
    _, *rows = datatable
    for name, at_166, at_registered in rows:
        found = _of(ctx, name)
        assert abs(found.at_note_166 * 100 - int(at_166)) <= points, (name, found.at_note_166)
        assert abs(found.at_registered * 100 - int(at_registered)) <= points, (
            name, found.at_registered,
        )  # fmt: skip


@then(parsers.parse('"{a}" detects less often than "{b}" at note 166\'s line'))
def less(ctx: Ctx, a: str, b: str) -> None:
    assert _of(ctx, a).at_note_166 < _of(ctx, b).at_note_166


@then(parsers.parse('"{a}" detects more often than "{b}" at note 166\'s line'))
def more(ctx: Ctx, a: str, b: str) -> None:
    assert _of(ctx, a).at_note_166 > _of(ctx, b).at_note_166


@then(parsers.parse('"{a}" detects at least as often as "{b}" at note 166\'s line'))
def at_least(ctx: Ctx, a: str, b: str) -> None:
    assert _of(ctx, a).at_note_166 >= _of(ctx, b).at_note_166


@then(parsers.parse('"{a}" ties less often than "{b}"'))
def fewer_ties(ctx: Ctx, a: str, b: str) -> None:
    assert _of(ctx, a).ties < _of(ctx, b).ties
