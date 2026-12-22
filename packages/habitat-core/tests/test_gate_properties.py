"""Properties of the paired interval and the gate (B021.12, B021.13; note 059: B059.10, B059.11)."""

import statistics

import pytest
from hypothesis import given
from hypothesis import strategies as st

from habitat_core.episodes import Outcome
from habitat_core.gate import (
    ArmSummary,
    DepartmentSummary,
    Evidence,
    GatePolicy,
    GatingRun,
    PairedSummary,
    SealedEvidence,
    decide,
    paired_interval,
    sealed_evidence,
    t_cdf,
    t_quantile,
    validation_evidence,
)
from tests import v0_gate

diffs = st.lists(st.sampled_from([-1.0, -2 / 3, -1 / 3, 0.0, 1 / 3, 2 / 3, 1.0]), min_size=2)
confidence = st.sampled_from([0.8, 0.9, 0.95, 0.99])


@given(diffs, confidence)
def test_interval_contains_the_mean_and_stays_in_bounds(found: list[float], level: float) -> None:
    mean, low, high = paired_interval(found, level)
    assert -1 <= low <= mean <= high <= 1
    assert mean == statistics.fmean(found)


@given(diffs)
def test_a_higher_confidence_never_narrows_the_interval(found: list[float]) -> None:
    _, low90, high90 = paired_interval(found, 0.90)
    _, low99, high99 = paired_interval(found, 0.99)
    assert low99 <= low90 + 1e-12
    assert high99 >= high90 - 1e-12


@given(st.integers(min_value=1, max_value=200), st.floats(min_value=0.55, max_value=0.999))
def test_the_quantile_inverts_the_cdf(df: int, p: float) -> None:
    assert t_cdf(t_quantile(p, df), df) == pytest.approx(p, abs=1e-9)


def arm(rate: float, handoff: float, tokens: float) -> ArmSummary:
    return ArmSummary(rate=rate, handoff_rate=handoff, tokens=tokens, episodes=30, alarms=0)


rates = st.floats(min_value=0, max_value=1)


@given(
    incumbent=rates,
    drop=st.floats(min_value=0.0001, max_value=1),
    spread=st.floats(min_value=0, max_value=0.5),
    margin=st.floats(min_value=0, max_value=0.3),
    validation_gain=st.floats(min_value=-1, max_value=1),
    handoff=rates,
    tokens=st.floats(min_value=1, max_value=10_000),
)
def test_the_gate_never_promotes_on_sealed_evidence_below_the_margin(
    incumbent: float,
    drop: float,
    spread: float,
    margin: float,
    validation_gain: float,
    handoff: float,
    tokens: float,
) -> None:
    """B021.13: a mean sealed difference below -margin is never promoted, whatever else holds."""
    diff = max(-1.0, -margin - drop)
    candidate = max(0.0, incumbent + diff)
    diff = candidate - incumbent
    if diff >= -margin:
        return
    sealed = PairedSummary(
        n=40,
        repeats=3,
        confidence=0.95,
        candidate=arm(candidate, handoff, tokens),
        incumbent=arm(incumbent, handoff, tokens),
        diff=diff,
        low=max(-1.0, diff - spread),
        high=min(1.0, diff + spread),
        excluded=0,
    )
    validation = sealed.model_copy(update={"diff": max(-1.0, min(1.0, validation_gain))})
    policy = GatePolicy.model_validate({"version": 0, "sealed": {"margin": margin}})
    evidence = Evidence(
        validation=validation,
        sealed=SealedEvidence(
            pooled=sealed,
            departments=(
                DepartmentSummary(
                    department="retail", n=40, candidate=candidate, incumbent=incumbent
                ),
            ),
        ),
    )
    assert decide(policy, evidence, ()).outcome != "promote"


# --- Note 059 --------------------------------------------------------------------------------

outcomes: st.SearchStrategy[Outcome] = st.sampled_from(
    ["pass", "pass", "fail", "fail", "tamper", "ungradable"]
)


@st.composite
def gating_runs(draw: st.DrawFn, arm: str) -> list[GatingRun]:
    """One arm's runs over a few tasks, with every field note 059 adds drawn too."""
    count = draw(st.integers(min_value=0, max_value=12))
    return [
        GatingRun(
            department=draw(st.sampled_from(["retail", "airline"])),
            task_id=str(draw(st.integers(min_value=0, max_value=5))),
            arm=arm,  # type: ignore[arg-type]
            outcome=draw(outcomes),
            handed_off=draw(st.booleans()),
            tokens=draw(st.integers(min_value=0, max_value=50_000)),
            seconds=draw(st.floats(min_value=0, max_value=600)),
            handoff_warranted=draw(st.none() | st.booleans()),
            completion=draw(st.none() | st.floats(min_value=0, max_value=1)),
            quality=draw(st.none() | st.floats(min_value=0, max_value=1)),
            termination=draw(st.none() | st.sampled_from(["agent_closed", "max_steps"])),
        )
        for _ in range(count)
    ]


@given(
    gating_runs("candidate"),
    gating_runs("incumbent"),
    gating_runs("candidate"),
    gating_runs("incumbent"),
    st.none() | st.integers(min_value=1, max_value=4),
    st.lists(st.text(min_size=1, max_size=8), max_size=2),
    st.booleans(),
    st.sampled_from(["as_specified", "validation_only"]),
)
def test_a_version_0_policy_gives_every_reason_as_before(
    vc: list[GatingRun],
    vi: list[GatingRun],
    sc: list[GatingRun],
    si: list[GatingRun],
    sampled: int | None,
    envelope: list[str],
    strict: bool,
    rule: str,
) -> None:
    """B059.11: under version 0, the new fields on the runs change no reason, byte for byte."""
    policy = GatePolicy(version=0)
    evidence = Evidence(
        validation=validation_evidence([*vc, *vi], policy),
        sealed=sealed_evidence([*sc, *si], policy, sampled) if sc or si else None,
    )
    found = decide(policy, evidence, tuple(envelope), rule, strict=strict)  # type: ignore[arg-type]
    expected = v0_gate.decide(policy, evidence, tuple(envelope), rule, strict=strict)  # type: ignore[arg-type]
    assert found.model_dump_json() == expected.model_dump_json()


def summary_of(candidate: tuple[int, int, int], incumbent: tuple[int, int, int]) -> PairedSummary:
    """Sealed evidence from (passes, episodes, tokens per episode) per arm, one task each."""

    def runs(arm: str, passes: int, episodes: int, tokens: int) -> list[GatingRun]:
        return [
            GatingRun(
                department="retail", task_id=str(i), arm=arm,  # type: ignore[arg-type]
                outcome="pass" if i < passes else "fail", tokens=tokens,
            )
            for i in range(episodes)
        ]  # fmt: skip

    policy = GatePolicy(version=1)
    return sealed_evidence(
        [*runs("candidate", *candidate), *runs("incumbent", *incumbent)], policy, None
    ).pooled


arms_drawn = st.integers(min_value=1, max_value=30).flatmap(
    lambda episodes: st.tuples(
        st.integers(min_value=0, max_value=episodes),
        st.just(episodes),
        st.integers(min_value=1, max_value=40_000),
    )
)


@given(arms_drawn, arms_drawn)
def test_cost_per_resolved_task_and_its_rule(
    candidate: tuple[int, int, int], incumbent: tuple[int, int, int]
) -> None:
    """B059.10: total over passes, none (infinite) without a pass, and the edge cases."""
    pooled = summary_of(candidate, incumbent)
    for arm, (passes, episodes, tokens) in (
        (pooled.candidate, candidate),
        (pooled.incumbent, incumbent),
    ):
        assert arm.passes == passes
        if passes == 0:
            assert arm.tokens_per_resolved is None
        else:
            assert arm.tokens_per_resolved == pytest.approx(episodes * tokens / passes)
    evidence = Evidence(
        validation=pooled.model_copy(update={"diff": 0.5, "low": 0.4, "high": 0.6}),
        sealed=SealedEvidence(pooled=pooled, departments=()),
    )
    cost = next(r for r in decide(GatePolicy(version=1), evidence, ()).reasons if r.rule == "cost")
    cp, ip = candidate[0], incumbent[0]
    if cp == 0 and ip > 0:
        assert cost.verdict == "reject"
        assert "no resolved task" in cost.text
    elif cp == 0:
        assert cost.verdict == "skip"
    elif ip == 0:
        assert cost.verdict == "pass"
    else:
        ratio = (candidate[1] * candidate[2] / cp) / (incumbent[1] * incumbent[2] / ip)
        assert cost.verdict == ("reject" if ratio > 1.25 else "pass")
