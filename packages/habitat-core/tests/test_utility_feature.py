"""Step definitions for features/utility.feature (design note 106). Pure: utility files and
arms' outcomes built in the test."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.problems import Problems
from habitat_core.utility import (
    UTILITY_FILE,
    ArmOutcome,
    HRange,
    UtilityManifest,
    Weight,
    expected_cost,
    h_ranges,
    load_utility,
    pick,
)

scenarios("utility.feature")

# The outline varies h and w; w's own sensitivity stays at the reference file's values.
W_LOW, W_HIGH = 0.375, 1.5


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, object] = {}
        self.loaded: UtilityManifest | Problems | None = None
        self.h = 0.0
        self.w = 0.0
        self.handoff_minutes = 0.0
        self.arms: list[ArmOutcome] = []
        self.cost = -1.0
        self.ranges: dict[str, HRange | None] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def manifest(h: float, w: float, handoff_minutes: float) -> UtilityManifest:
    """Half and double as sensitivity values, as plan decision 5 suggests."""
    return UtilityManifest(
        version=0,
        h=Weight(eur=h, low=h / 2, high=h * 2),
        w=Weight(eur=w, low=w / 2, high=w * 2),
        handoff_minutes=handoff_minutes,
    )


# --- B106.2: the file ---------------------------------------------------------------------


@given(parsers.parse("a utility file with h {h:g}, w {w:g}, h's sensitivity {low:g} to {high:g}"))
def utility_file(ctx: Ctx, h: float, w: float, low: float, high: float) -> None:
    ctx.data = {
        "version": 0,
        "h": {"eur": h, "low": low, "high": high},
        "w": {"eur": w, "low": W_LOW, "high": W_HIGH},
        "handoff_minutes": 8,
    }


@when("it is loaded")
def load(ctx: Ctx) -> None:
    ctx.loaded = load_utility(ctx.data, UTILITY_FILE)


@then(parsers.parse('it is refused naming "{field}"'))
def refused_naming(ctx: Ctx, field: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert ctx.loaded, "refused without a problem"
    assert all(p.file == UTILITY_FILE for p in ctx.loaded), ctx.loaded
    assert all((p.path or "").split(".")[0] == field for p in ctx.loaded), ctx.loaded


def test_a_missing_utility_file_is_refused_naming_it() -> None:
    """B106.2: a frontier run without `utility.yaml` is refused naming the file."""
    loaded = load_utility(None, UTILITY_FILE)
    assert isinstance(loaded, tuple)
    assert [(p.code, p.file) for p in loaded] == [("missing_file", UTILITY_FILE)]


def test_the_reference_utility_loads() -> None:
    """The reference workspace's utility file holds plan decision 5's values (note 106)."""
    import yaml

    from .workspaces import REFERENCE

    path = REFERENCE / "constitution" / UTILITY_FILE
    loaded = load_utility(yaml.safe_load(path.read_text(encoding="utf-8")), UTILITY_FILE)
    assert loaded == manifest(4.0, 0.75, 8.0)


# --- B106.9: the expected cost and the pick ------------------------------------------------


@given(parsers.parse("h {h:g} euros, w {w:g} euros and {minutes:g} minutes per handoff"))
def h_w_minutes(ctx: Ctx, h: float, w: float, minutes: float) -> None:
    ctx.h, ctx.w, ctx.handoff_minutes = h, w, minutes


@given(parsers.parse("w {w:g} euros and {minutes:g} minutes per handoff"))
def w_minutes(ctx: Ctx, w: float, minutes: float) -> None:
    ctx.w, ctx.handoff_minutes = w, minutes


@given(
    parsers.parse(
        "an arm resolving {percent:d}% of cases at {cost:g} euros a case with {handoffs:g} "
        "handoffs a case"
    )
)
def an_arm(ctx: Ctx, percent: int, cost: float, handoffs: float) -> None:
    ctx.arms.append(ArmOutcome(arm="arm", success=percent / 100, cost=cost, handoffs=handoffs))


@given(
    parsers.parse('arm "{name}" resolving {percent:d}% at {cost:g} euros a case with no handoffs')
)
def named_arm(ctx: Ctx, name: str, percent: int, cost: float) -> None:
    ctx.arms.append(ArmOutcome(arm=name, success=percent / 100, cost=cost, handoffs=0))


@when("its expected cost is computed")
def compute_cost(ctx: Ctx) -> None:
    (arm,) = ctx.arms
    ctx.cost = expected_cost(arm, h=ctx.h, w=ctx.w, handoff_minutes=ctx.handoff_minutes)


@then(parsers.parse("it is {cost:g} + {w:g} x {minutes:g} + {fail:g} x {h:g} = {total:g} euros"))
def cost_is(
    ctx: Ctx, cost: float, w: float, minutes: float, fail: float, h: float, total: float
) -> None:
    (arm,) = ctx.arms
    # The scenario's terms are the arm's and the utility's own.
    assert (cost, w, h) == (arm.cost, ctx.w, ctx.h)
    assert minutes == pytest.approx(arm.handoffs * ctx.handoff_minutes + arm.minutes)
    assert fail == pytest.approx(1 - arm.success)
    assert ctx.cost == pytest.approx(total)


@when("the h-ranges are computed")
def compute_ranges(ctx: Ctx) -> None:
    ctx.ranges = h_ranges(ctx.arms, w=ctx.w, handoff_minutes=ctx.handoff_minutes)


@then(
    parsers.parse(
        '"{first}" wins for h from {low:g} to {cross:g} euros and "{second}" from {cross2:g} '
        "euros on"
    )
)
def two_ranges(ctx: Ctx, first: str, low: float, cross: float, second: str, cross2: float) -> None:
    one, two = ctx.ranges[first], ctx.ranges[second]
    assert one is not None
    assert two is not None
    assert one.low == low
    assert one.high == pytest.approx(cross)
    assert two.low == one.high
    assert two.low == pytest.approx(cross2)
    assert two.high is None


@then(parsers.parse('at h {h:g} euros the pick is "{name}"'))
def pick_is(ctx: Ctx, h: float, name: str) -> None:
    chosen = pick(ctx.arms, manifest(h, ctx.w, ctx.handoff_minutes))
    assert chosen.arm == name
    winner = next(u for u in chosen.arms if u.arm == name)
    assert chosen.expected == winner.expected == min(u.expected for u in chosen.arms)


@then(parsers.parse('"{name}" has no range'))
def no_range(ctx: Ctx, name: str) -> None:
    assert name in ctx.ranges
    assert ctx.ranges[name] is None
    assert all(r is not None for arm, r in ctx.ranges.items() if arm != name)


def test_the_pick_records_each_sensitivity_value() -> None:
    """B106.9 and note 106 §3: the record holds U at each sensitivity value and each arm's
    h-range."""
    arm = ArmOutcome(arm="a", success=0.5, cost=0.1, handoffs=0.5, minutes=1.0)
    utility = manifest(4.0, 0.75, 8.0)
    (only,) = pick([arm], utility).arms

    def u(h: float, w: float) -> float:
        return expected_cost(arm, h=h, w=w, handoff_minutes=8.0)

    assert only.expected == u(4.0, 0.75)
    assert (only.at_h_low, only.at_h_high) == (u(2.0, 0.75), u(8.0, 0.75))
    assert (only.at_w_low, only.at_w_high) == (u(4.0, 0.375), u(4.0, 1.5))
    assert only.h_range == HRange(low=0.0, high=None)
