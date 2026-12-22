"""Version 0's decision, frozen as it stood before note 059 (B059.11's reference).

A verbatim copy of `habitat_core.gate`'s rules and `decide` on 9 Oct 2026 (commit e216ea3).
The property in `test_gate_properties.py` checks that a version 0 policy still gives every
reason byte for byte as this copy does, whatever the new fields on the runs hold.
"""

from habitat_core.gate import (
    Decision,
    Evidence,
    GateOutcome,
    GatePolicy,
    GateRule,
    PairedSummary,
    Reason,
    SealedEvidence,
)


def _signed(value: float) -> str:
    return f"{value:+.3f}"


def _interval(summary: PairedSummary) -> str:
    return (
        f"{summary.candidate.rate:.0%} against {summary.incumbent.rate:.0%} on {summary.n} tasks, "
        f"gain {_signed(summary.diff)} [{_signed(summary.low)}, {_signed(summary.high)}]"
    )


def _envelope(problems: tuple[str, ...], strict: bool) -> Reason:
    if problems:
        return Reason(
            rule="envelope", verdict="reject", text="outside the envelope: " + "; ".join(problems)
        )
    if strict:
        # Design note 040 (D4): a strict layer's candidates are decided by a person, always.
        return Reason(
            rule="envelope",
            verdict="hold",
            text="within the envelope; the layer's gate is strict: a person decides",
        )
    return Reason(rule="envelope", verdict="pass", text="within the envelope")


def _alarms(evidence: Evidence) -> Reason:
    summaries = [
        s for s in (evidence.validation, evidence.sealed.pooled if evidence.sealed else None) if s
    ]
    alarms = sum(s.candidate.alarms + s.incumbent.alarms for s in summaries)
    if alarms:
        return Reason(rule="alarms", verdict="hold", text=f"{alarms} tamper alarm(s) while gating")
    return Reason(rule="alarms", verdict="pass", text="no tamper alarm while gating")


def _validation(policy: GatePolicy, summary: PairedSummary | None) -> Reason:
    if summary is None or summary.n == 0:
        return Reason(rule="validation", verdict="reject", text="no validation task was scored")
    if summary.diff < policy.validation.min_gain:
        return Reason(
            rule="validation",
            verdict="reject",
            text=f"validation: {_interval(summary)}; below the minimum gain "
            f"{_signed(policy.validation.min_gain)}",
        )
    return Reason(rule="validation", verdict="pass", text=f"validation: {_interval(summary)}")


def _sealed(
    policy: GatePolicy, sealed: SealedEvidence | None, rule: GateRule, validation: Reason
) -> Reason:
    if rule == "validation_only":
        return Reason(
            rule="sealed", verdict="skip", text="sealed set not consulted (validation-only rule)"
        )
    if sealed is None:
        if validation.verdict == "reject":
            return Reason(
                rule="sealed", verdict="skip", text="sealed set not run: validation rejected"
            )
        return Reason(rule="sealed", verdict="hold", text="no sealed evidence")
    if sealed.pooled.n == 0:
        return Reason(rule="sealed", verdict="hold", text="no sealed task was scored")
    if sealed.pooled.low < -policy.sealed.margin:
        return Reason(
            rule="sealed",
            verdict="reject",
            text=f"sealed: {_interval(sealed.pooled)}; the lower bound falls below the margin "
            f"-{policy.sealed.margin:.3f}",
        )
    return Reason(
        rule="sealed",
        verdict="pass",
        text=f"sealed: {_interval(sealed.pooled)}; within the margin -{policy.sealed.margin:.3f}",
    )


def _richest(evidence: Evidence) -> PairedSummary | None:
    return evidence.sealed.pooled if evidence.sealed else evidence.validation


def _cost(policy: GatePolicy, evidence: Evidence) -> Reason:
    summary = _richest(evidence)
    if summary is None or summary.incumbent.tokens == 0:
        return Reason(rule="cost", verdict="skip", text="no token counts to compare")
    ratio = summary.candidate.tokens / summary.incumbent.tokens
    text = (
        f"tokens per episode {summary.candidate.tokens:,.0f} against "
        f"{summary.incumbent.tokens:,.0f} ({ratio - 1:+.0%})"
    )
    if ratio > 1 + policy.cost.max_increase:
        return Reason(
            rule="cost",
            verdict="reject",
            text=f"{text}; above the limit +{policy.cost.max_increase:.0%}",
        )
    return Reason(rule="cost", verdict="pass", text=text)


def _guard(policy: GatePolicy, evidence: Evidence) -> Reason:
    summary = _richest(evidence)
    if summary is None:
        return Reason(rule="guard", verdict="skip", text="no episodes to compare handoffs on")
    rise = summary.candidate.handoff_rate - summary.incumbent.handoff_rate
    text = (
        f"handoff rate {summary.candidate.handoff_rate:.0%} against "
        f"{summary.incumbent.handoff_rate:.0%}"
    )
    if rise > policy.guards.handoff_rate.max_increase:
        limit = policy.guards.handoff_rate.max_increase
        return Reason(rule="guard", verdict="hold", text=f"{text}; rose by more than {limit:.0%}")
    return Reason(rule="guard", verdict="pass", text=text)


def _sample(sealed: SealedEvidence | None) -> Reason:
    if sealed is not None and sealed.sampled is not None:
        return Reason(
            rule="sample",
            verdict="hold",
            text=f"sealed set sampled to {sealed.sampled} tasks per department (development only)",
        )
    return Reason(rule="sample", verdict="pass", text="every sealed task in scope was run")


def decide(
    policy: GatePolicy,
    evidence: Evidence,
    envelope: tuple[str, ...],
    rule: GateRule = "as_specified",
    *,
    strict: bool = False,
) -> Decision:
    validation = _validation(policy, evidence.validation)
    reasons = (
        _envelope(envelope, strict),
        _alarms(evidence),
        validation,
        _sealed(policy, evidence.sealed, rule, validation),
        _cost(policy, evidence),
        _guard(policy, evidence),
        _sample(evidence.sealed if rule == "as_specified" else None),
    )
    verdicts = {r.verdict for r in reasons}
    outcome: GateOutcome = (
        "reject" if "reject" in verdicts else "hold" if "hold" in verdicts else "promote"
    )
    return Decision(outcome=outcome, reasons=reasons)
