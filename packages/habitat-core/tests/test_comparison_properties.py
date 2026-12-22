"""Properties of the comparison's statistics (design note 105: B105.7, B105.9, B105.10)."""

import math
from fractions import Fraction

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.comparison import (
    Rule,
    cost_upper,
    decide_arm,
    exact_design,
    futility_probability,
    holm,
    mcnemar_exact,
    p_better,
    simulate_design,
    tango_lower,
    tango_score,
)
from habitat_core.gate import incomplete_beta

counts = st.integers(min_value=0, max_value=120)


def test_p_better_at_a_known_value() -> None:
    """Six discordant wins and none against give exactly 1 - 1/128."""
    assert p_better(6, 0) == 0.9921875
    assert p_better(0, 0) == 0.5


@given(counts, counts)
def test_p_better_is_the_beta_tail(wins: int, losses: int) -> None:
    """P(p > 1/2) under Beta(1 + wins, 1 + losses), against the gate's continued fraction."""
    assert p_better(wins, losses) == pytest.approx(
        1 - incomplete_beta(1 + wins, 1 + losses, 0.5), abs=1e-9
    )


@given(counts, counts)
def test_mcnemar_is_the_exact_binomial_tail(wins: int, losses: int) -> None:
    """B105.9: the one-sided exact McNemar p-value is P(X >= wins), X ~ Binomial(n, 1/2)."""
    n = wins + losses
    tail = Fraction(sum(math.comb(n, k) for k in range(wins, n + 1)), 2**n)
    assert mcnemar_exact(wins, losses) == float(tail)


raw = st.dictionaries(
    st.sampled_from(["model", "prompt", "harness", "environment"]),
    st.floats(min_value=0, max_value=1),
    min_size=1,
)


@given(raw, st.sampled_from([0.01, 0.05, 0.1]))
def test_holm_is_monotone_and_never_below_the_raw_p_value(
    pvalues: dict[str, float], alpha: float
) -> None:
    """B105.9: adjusted p-values are at least the raw ones, at most 1, keep the raw order, and
    the claims that stand are those at most alpha."""
    result = holm(pvalues, alpha)
    assert set(result.adjusted) == set(pvalues)
    for name, p in pvalues.items():
        assert p <= result.adjusted[name] <= 1
    for a in pvalues:
        for b in pvalues:
            if pvalues[a] < pvalues[b]:
                assert result.adjusted[a] <= result.adjusted[b]
    assert set(result.standing) == {n for n, p in result.adjusted.items() if p <= alpha}


tables = st.integers(min_value=1, max_value=300).flatmap(
    lambda n: st.tuples(st.integers(0, n), st.integers(0, n), st.just(n)).filter(
        lambda t: t[0] + t[1] <= t[2]
    )
)


@given(tables, st.sampled_from([0.025, 0.05, 0.1]))
def test_tango_bound_lies_below_the_estimate_and_solves_the_score(
    table: tuple[int, int, int], alpha: float
) -> None:
    """B105.10: the lower bound is in [-1, the estimate], and the score statistic there is the
    normal quantile (unless the bound is -1)."""
    wins, losses, tasks = table
    lower = tango_lower(wins, losses, tasks, alpha)
    estimate = (wins - losses) / tasks
    assert -1 <= lower <= estimate + 1e-12
    if lower > -1 + 1e-9:
        z = -_inv_normal(alpha)
        assert tango_score(wins, losses, tasks, lower) == pytest.approx(z, abs=1e-6)


def _inv_normal(p: float) -> float:
    from statistics import NormalDist

    return NormalDist().inv_cdf(p)


def _constrained_p21(wins: int, losses: int, tasks: int, delta: float) -> float:
    """The constrained maximum-likelihood p21 by golden-section search, independent of the
    closed form: maximise b log(p21 + delta) + c log p21 + rest log(1 - 2 p21 - delta)."""
    rest = tasks - wins - losses
    low, high = max(0.0, -delta) + 1e-12, (1 - delta) / 2 - 1e-12

    def loglik(p: float) -> float:
        total = 0.0
        for count, prob in ((wins, p + delta), (losses, p), (rest, 1 - 2 * p - delta)):
            if count:
                total += count * math.log(max(prob, 1e-300))
        return total

    ratio = (math.sqrt(5) - 1) / 2
    for _ in range(200):
        a, b = high - ratio * (high - low), low + ratio * (high - low)
        if loglik(a) < loglik(b):
            low = a
        else:
            high = b
    return (low + high) / 2


@settings(max_examples=60)
@given(tables, st.floats(min_value=-0.9, max_value=0.5))
def test_tango_score_uses_the_constrained_maximum_likelihood(
    table: tuple[int, int, int], delta: float
) -> None:
    """Tango (1998)'s score at delta equals the score built from a numerically maximised
    constrained likelihood."""
    wins, losses, tasks = table
    if (wins - losses) / tasks <= delta:
        return
    p21 = _constrained_p21(wins, losses, tasks, delta)
    variance = tasks * (2 * p21 + delta * (1 - delta))
    if variance <= 1e-9:
        return
    expected = (wins - losses - tasks * delta) / math.sqrt(variance)
    assert tango_score(wins, losses, tasks, delta) == pytest.approx(expected, rel=1e-4, abs=1e-4)


@given(st.lists(st.floats(min_value=-2, max_value=2), min_size=2, max_size=60))
def test_cost_bound_is_above_the_mean(diffs: list[float]) -> None:
    assert cost_upper(diffs, 0.05) >= sum(diffs) / len(diffs) - 1e-9
    assert cost_upper(diffs, 0.01) >= cost_upper(diffs, 0.05) - 1e-9


def test_cost_bound_needs_two_tasks() -> None:
    assert cost_upper([-0.2], 0.05) == math.inf


states = st.integers(min_value=1, max_value=19).flatmap(
    lambda looks: st.tuples(
        st.integers(0, 10 * looks), st.integers(0, 10 * looks), st.just(10 * looks)
    ).filter(lambda s: s[0] + s[1] <= s[2])
)


@settings(max_examples=40, deadline=None)
@given(states, st.integers(min_value=0, max_value=3))
def test_the_futility_estimate_is_seeded_and_falls_as_the_threshold_rises(
    state: tuple[int, int, int], seed: int
) -> None:
    """B105.7: the predictive probability is a function of the state and the seed, and with
    the same draws it can only fall as the threshold rises, which the calibration's bisection
    rests on."""
    wins, losses, tasks = state
    found = [
        futility_probability(wins, losses, tasks, 0.28, 200, t, block=10, seed=seed, samples=60)
        for t in (0.95, 0.975, 0.99, 0.995, 0.999)
    ]
    assert all(0 <= p <= 1 for p in found)
    assert found == sorted(found, reverse=True)
    again = futility_probability(
        wins, losses, tasks, 0.28, 200, 0.99, block=10, seed=seed, samples=60
    )
    assert again == found[2]


@given(counts, counts, st.sampled_from([0.95, 0.99, 0.999]))
def test_an_arm_graduates_exactly_when_its_posterior_reaches_the_threshold(
    wins: int, losses: int, threshold: float
) -> None:
    rule = Rule(threshold=threshold, block=10, cap=250, futility=0.1, seed=0, samples=20)
    decision = decide_arm(rule, wins, losses, 250, discordance=0.28)
    assert (decision.outcome == "graduate") == (p_better(wins, losses) >= threshold)
    assert decision.outcome in ("graduate", "inconclusive")


def test_simulated_outcomes_add_up_and_effects_graduate_more() -> None:
    """A null and a +15 point world on the same design: every path ends one way, and a real
    gain graduates far more often than the null."""
    design = {"block": 10, "cap": 100, "futility": 0.1, "discordance": 0.28, "worlds": 300}
    null = simulate_design(0.99, **design, seed=3)
    better = simulate_design(0.99, **design, seed=3, effect=0.15)
    for found in (null, better):
        total = found.graduated + found.futile + found.inconclusive
        assert total == pytest.approx(1)
        assert 0 < found.mean_tasks <= 100
    assert better.graduated > null.graduated + 0.3


def test_the_exact_rates_agree_with_simulation() -> None:
    """The design computed over its states, with the same futility draws, is where the
    simulation's estimate scatters: within four of its standard errors, null and +15 points."""
    design = {"block": 10, "cap": 60, "futility": 0.1, "discordance": 0.28}
    for effect in (0.0, 0.15):
        rule = Rule(threshold=0.99, block=10, cap=60, futility=0.1, seed=4)
        exact = exact_design(rule, discordance=0.28, effect=effect)
        total = exact.graduated + exact.futile + exact.inconclusive + exact.pruned
        assert total == pytest.approx(1)
        assert exact.pruned < 1e-6
        found = simulate_design(0.99, **design, worlds=4000, seed=9, futility_seed=4, effect=effect)
        assert abs(found.graduated - exact.graduated) <= 4 * found.error + 1e-9
        assert found.mean_tasks == pytest.approx(exact.mean_tasks, rel=0.05)
