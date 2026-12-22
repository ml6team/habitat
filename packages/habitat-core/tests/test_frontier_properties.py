"""Laws of the model frontier and the utility (design note 106): B106.5 and B106.9 as
properties."""

import math
from itertools import pairwise

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.frontier import (
    ArmRecord,
    TaskOutcome,
    frontier_probability,
    on_frontier,
    success_eprocess,
)
from habitat_core.utility import ArmOutcome, expected_cost, h_ranges

SAMPLES = 300
costs = st.floats(1e-4, 10, allow_nan=False, allow_infinity=False)


@st.composite
def played(draw: st.DrawFn, arms: int = 4) -> list[ArmRecord]:
    """Between one and `arms` arms on the same tasks, each with its own passes and costs."""
    tasks = draw(st.integers(1, 12))
    count = draw(st.integers(1, arms))
    return [
        ArmRecord(
            arm=f"arm{k}",
            outcomes=tuple(
                TaskOutcome(task=f"t{i}", passed=draw(st.booleans()), cost=draw(costs))
                for i in range(tasks)
            ),
        )
        for k in range(count)
    ]


@settings(max_examples=60, deadline=None)
@given(played(), st.integers(0, 2**32))
def test_b106_5_probabilities_lie_in_the_unit_interval_and_cover_the_frontier(
    records: list[ArmRecord], seed: int
) -> None:
    estimate = frontier_probability(records, seed=seed, samples=SAMPLES)
    assert set(estimate) == {r.arm for r in records}
    assert all(0.0 <= p <= 1.0 for p in estimate.values())
    # Some arm lies on the frontier in every sample.
    assert sum(estimate.values()) >= 1.0 - 1e-9
    assert estimate == frontier_probability(records, seed=seed, samples=SAMPLES)


@settings(max_examples=40, deadline=None)
@given(
    played(arms=3),
    st.integers(20, 60),
    costs,
    st.floats(1.01, 100),
    st.integers(0, 2**32),
)
def test_b106_5_an_arm_dominated_in_every_sample_has_probability_zero(
    others: list[ArmRecord], tasks: int, cost: float, factor: float, seed: int
) -> None:
    """With every task resolved by one arm and none by the other, at a fixed and strictly
    lower cost, the worse arm's posterior lies below the better one's in every sample (the
    chance of one crossing is below 1e-11 per sample at 20 tasks)."""
    ids = tuple(f"t{i}" for i in range(tasks))

    def arm(name: str, passed: bool, price: float) -> ArmRecord:
        return ArmRecord(
            arm=name, outcomes=tuple(TaskOutcome(task=t, passed=passed, cost=price) for t in ids)
        )

    def on_these_tasks(record: ArmRecord) -> ArmRecord:
        first = record.outcomes[0]
        return ArmRecord(
            arm=record.arm,
            outcomes=tuple(
                TaskOutcome(task=t, passed=(i % 2 == 0) == first.passed, cost=first.cost)
                for i, t in enumerate(ids)
            ),
        )

    records = [
        arm("best", True, cost),
        arm("worst", False, cost * factor),
        *map(on_these_tasks, others),
    ]
    estimate = frontier_probability(records, seed=seed, samples=SAMPLES)
    assert estimate["worst"] == 0.0


points = st.lists(
    st.tuples(st.floats(0, 1), st.floats(-10, 10, allow_nan=False)), min_size=1, max_size=8
)


@given(points)
def test_the_frontier_is_never_empty_and_holds_no_dominated_point(
    drawn: list[tuple[float, float]],
) -> None:
    flags = on_frontier(drawn)
    assert len(flags) == len(drawn)
    assert any(flags)
    for i, (success, cost) in enumerate(drawn):
        dominated = any(s >= success and c <= cost and (s > success or c < cost) for s, c in drawn)
        assert flags[i] == (not dominated)


@given(st.lists(st.tuples(st.booleans(), st.booleans()), max_size=80))
def test_the_success_eprocess_is_positive_and_moves_only_on_discordant_pairs(
    pairs: list[tuple[bool, bool]],
) -> None:
    path = success_eprocess(pairs)
    assert len(path) == len(pairs)
    assert all(e > 0 for e in path)
    befores = (1.0, *path)[: len(path)]
    for before, after, (a, b) in zip(befores, path, pairs, strict=True):
        assert (after == before) is (a == b)


arms_ = st.lists(
    st.builds(
        ArmOutcome,
        arm=st.text("abcdefgh", min_size=1, max_size=3),
        success=st.floats(0, 1),
        cost=st.floats(0, 10),
        handoffs=st.floats(0, 5),
        minutes=st.floats(0, 30),
    ),
    min_size=1,
    max_size=7,
    unique_by=lambda a: a.arm,
)
weights = st.floats(0.01, 5)
minutes_ = st.floats(0.1, 30)


@given(arms_, weights, minutes_)
def test_b106_9_h_ranges_tile_the_half_line_and_name_the_cheapest(
    arms: list[ArmOutcome], w: float, handoff_minutes: float
) -> None:
    ranges = h_ranges(arms, w=w, handoff_minutes=handoff_minutes)
    assert set(ranges) == {a.arm for a in arms}
    held = sorted(
        ((r.low, r.high, arm) for arm, r in ranges.items() if r is not None), key=lambda t: t[0]
    )
    assert held, "no arm wins anywhere"
    assert held[0][0] == 0.0
    assert held[-1][1] is None
    for (_, high, _), (low, _, _) in pairwise(held):
        assert high == low
    for low, high, arm in held:
        assert high is None or low < high
        h = low + 1.0 if high is None else (low + high) / 2
        u = {a.arm: expected_cost(a, h=h, w=w, handoff_minutes=handoff_minutes) for a in arms}
        assert u[arm] <= min(u.values()) + 1e-9 * max(1.0, abs(u[arm]))


@given(arms_, st.floats(0, 100), st.floats(0, 100), weights, minutes_)
def test_b106_9_the_expected_cost_is_linear_in_h(
    arms: list[ArmOutcome], h1: float, h2: float, w: float, handoff_minutes: float
) -> None:
    for arm in arms:

        def u(h: float, arm: ArmOutcome = arm) -> float:
            return expected_cost(arm, h=h, w=w, handoff_minutes=handoff_minutes)

        assert math.isclose(u(h2) - u(h1), (h2 - h1) * (1 - arm.success), abs_tol=1e-9)
        assert math.isclose(u((h1 + h2) / 2), (u(h1) + u(h2)) / 2, rel_tol=1e-12, abs_tol=1e-9)
