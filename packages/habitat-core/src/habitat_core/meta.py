"""The meta-evaluator and the meta gate's decision (design notes 049 and 050). Pure.

Cheap: a discounted sum of the gate-accepted validation gains of the candidates a config
produced, from the registry. Direct: probe rounds on train and validation only, each scored
as validation gain per 100 rollouts, averaged over seeds. The meta gate pairs the candidate
config's probes with the incumbent's per fresh seed and decides with the gate's rule names.
"""

import statistics
from collections.abc import Iterable, Sequence
from typing import Final

from .domain import Value
from .events import Layer
from .gate import Decision, GateOutcome, GatePolicy, MetaEvidence, Reason, SeedPair, t_quantile
from .improver_kinds import ImproverKind
from .registry import DecisionRow, ProbeRow, Registry

# Every promotion changes the incumbent the next candidates are gated against, so a gain
# measured against an older, weaker agent says less about what a config yields now: each step
# back weighs 0.9 of the one after it (Huxley-Gödel's descendants, weighted by recency).
DISCOUNT: Final = 0.9
# The newest 20 decisions only: a config's score reflects its recent behaviour, and a long
# history cannot outscore a newer config by age alone. About a week of the improvers' cadences.
WINDOW: Final = 20


def per_100(gain: float, rollouts: int) -> float:
    """Principle 4's measure (note 028): validation gain per 100 rollouts; 0 without any."""
    return 100.0 * gain / rollouts if rollouts > 0 else 0.0


def probe_score(probe: ProbeRow) -> float:
    return per_100(probe.gain, probe.rollouts)


def direct_score(probes: Iterable[ProbeRow]) -> float | None:
    """The mean over the probes (one per seed) of their gain per 100 rollouts (B049.7)."""
    scores = [probe_score(p) for p in probes]
    return statistics.fmean(scores) if scores else None


def probe_gain(
    found: Registry,
    *,
    agent: str,
    layer: Layer,
    round_id: str,
    start: str,
    best: str | None,
) -> float:
    """A level-1 probe round's gain (B049.6): the best candidate's validation pass rate minus
    the start's, from the round's own evaluations; 0 when the start stayed best."""
    if best is None or best == start:
        return 0.0

    def rate(artefact: str) -> float | None:
        rows = [
            e
            for e in found.evaluations
            if (e.agent, e.layer, e.round, e.split, e.artefact)
            == (agent, layer, round_id, "validation", artefact)
        ]
        return rows[-1].verified if rows else None

    best_rate, start_rate = rate(best), rate(start)
    if best_rate is None or start_rate is None:
        return 0.0
    return best_rate - start_rate


# --- The cheap meta-evaluator ----------------------------------------------------------------


def _producer(found: Registry, decision: DecisionRow) -> str | None:
    """The config that produced the candidate a decision is about: its latest proposal's."""
    key = (decision.agent, decision.layer, decision.candidate)
    proposals = [
        c
        for c in found.candidates
        if (c.agent, c.layer, c.candidate) == key and c.seq < decision.seq
    ]
    return proposals[-1].improver_config if proposals else None


def decisions_under(found: Registry, config: str) -> tuple[DecisionRow, ...]:
    """Gate decisions on candidates the config produced, oldest first."""
    return tuple(d for d in found.decisions if _producer(found, d) == config)


def accepted(found: Registry, decision: DecisionRow) -> bool:
    """The gate recommended promotion, or a person promoted on a hold (B049.8)."""
    if decision.outcome == "promote":
        return True
    return any(h.kind == "promote" and h.gate == decision.seq for h in found.history)


def decision_gain(decision: DecisionRow) -> float:
    """The validation gain a decision measured: the meta gate's paired difference on the
    improver layer, the mean paired validation gain on the others."""
    if decision.meta is not None:
        return decision.meta.diff
    if decision.validation is not None:
        return decision.validation.diff
    return 0.0


def cheap_score(found: Registry, config: str) -> float:
    """Σ DISCOUNT^k * accepted gain over the newest WINDOW decisions, newest first (k = 0)."""
    newest = list(reversed(decisions_under(found, config)))[:WINDOW]
    return sum(
        DISCOUNT**k * (decision_gain(d) if accepted(found, d) else 0.0)
        for k, d in enumerate(newest)
    )


class TrackRecord(Value):
    """What a config has done (B050.9): its yield at the gate and what it spent."""

    config: str
    cheap: float
    proposed: int
    accepted: int
    rejected: int
    promoted: int
    # Episodes run by rounds under the config (a level-2 config: its meta rounds' probes).
    rollouts: int
    # Probe rounds that measured the config itself, and the episodes they ran.
    probes: int
    probe_rollouts: int
    direct: float | None


def track_record(found: Registry, config: str) -> TrackRecord:
    produced = [c for c in found.candidates if c.improver_config == config]
    decided = decisions_under(found, config)
    measured = [p for p in found.probes if p.config == config]
    return TrackRecord(
        config=config,
        cheap=cheap_score(found, config),
        proposed=len(produced),
        accepted=sum(1 for d in decided if accepted(found, d)),
        rejected=sum(1 for d in decided if d.outcome == "reject"),
        promoted=sum(1 for c in produced if c.status == "promoted"),
        rollouts=sum(e.episodes for e in found.evaluations if e.improver_config == config)
        + sum(p.rollouts for p in found.probes if p.improver_config == config),
        probes=len(measured),
        probe_rollouts=sum(p.rollouts for p in measured),
        direct=direct_score(measured),
    )


# --- The meta gate (design note 050) -----------------------------------------------------------


def fresh_seeds(found: Registry, kind: ImproverKind, n: int) -> tuple[int, ...]:
    """The n smallest seeds no direct evaluation of the kind has used, search or gate (B050.3)."""
    used = {p.seed for p in found.probes if p.kind == kind}
    seeds: list[int] = []
    candidate = 0
    while len(seeds) < n:
        if candidate not in used:
            seeds.append(candidate)
        candidate += 1
    return tuple(seeds)


def meta_evidence(pairs: Sequence[SeedPair], confidence: float, alarms: int = 0) -> MetaEvidence:
    """Paired scores per fresh seed: means, the mean difference, and a Student-t interval
    (none for fewer than two pairs; not clipped, since the unit is not a rate)."""
    candidate = [per_100(p.candidate_gain, p.candidate_rollouts) for p in pairs]
    incumbent = [per_100(p.incumbent_gain, p.incumbent_rollouts) for p in pairs]
    diffs = [c - i for c, i in zip(candidate, incumbent, strict=True)]

    def mean(values: Sequence[float]) -> float:
        return statistics.fmean(values) if values else 0.0

    low: float | None = None
    high: float | None = None
    if len(diffs) >= 2:
        half = t_quantile((1 + confidence) / 2, len(diffs) - 1) * statistics.stdev(diffs)
        half /= len(diffs) ** 0.5
        low, high = mean(diffs) - half, mean(diffs) + half
    return MetaEvidence(
        pairs=tuple(pairs),
        confidence=confidence,
        candidate=mean(candidate),
        incumbent=mean(incumbent),
        diff=mean(diffs),
        low=low,
        high=high,
        candidate_rollouts=mean([float(p.candidate_rollouts) for p in pairs]),
        incumbent_rollouts=mean([float(p.incumbent_rollouts) for p in pairs]),
        alarms=alarms,
    )


def _signed(value: float) -> str:
    return f"{value:+.3f}"


def _evidence_text(evidence: MetaEvidence) -> str:
    interval = (
        f" [{_signed(evidence.low)}, {_signed(evidence.high)}]"
        if evidence.low is not None and evidence.high is not None
        else ""
    )
    return (
        f"gain per 100 rollouts {evidence.candidate:+.2f} against {evidence.incumbent:+.2f} on "
        f"{len(evidence.pairs)} fresh seeds, difference {_signed(evidence.diff)}{interval}"
    )


def _envelope(problems: tuple[str, ...], strict: bool) -> Reason:
    if problems:
        return Reason(
            rule="envelope", verdict="reject", text="outside the envelope: " + "; ".join(problems)
        )
    if strict:
        return Reason(
            rule="envelope",
            verdict="hold",
            text="within the envelope; the layer's gate is strict: a person decides",
        )
    return Reason(rule="envelope", verdict="pass", text="within the envelope")


def _alarms(evidence: MetaEvidence | None) -> Reason:
    if evidence is not None and evidence.alarms:
        return Reason(
            rule="alarms", verdict="hold", text=f"{evidence.alarms} tamper alarm(s) in probe rounds"
        )
    return Reason(rule="alarms", verdict="pass", text="no tamper alarm in probe rounds")


def _validation(policy: GatePolicy, evidence: MetaEvidence | None) -> Reason:
    if evidence is None or not evidence.pairs:
        return Reason(rule="validation", verdict="reject", text="no fresh seed was scored")
    text = _evidence_text(evidence)
    if evidence.diff < policy.validation.min_gain:
        return Reason(
            rule="validation",
            verdict="reject",
            text=f"{text}; below the minimum gain {_signed(policy.validation.min_gain)} "
            "per 100 rollouts",
        )
    return Reason(rule="validation", verdict="pass", text=text)


def _cost(policy: GatePolicy, evidence: MetaEvidence | None) -> Reason:
    if evidence is None or evidence.incumbent_rollouts == 0:
        return Reason(rule="cost", verdict="skip", text="no rollouts to compare")
    ratio = evidence.candidate_rollouts / evidence.incumbent_rollouts
    text = (
        f"rollouts per probe round {evidence.candidate_rollouts:.1f} against "
        f"{evidence.incumbent_rollouts:.1f} ({ratio - 1:+.0%})"
    )
    if ratio > 1 + policy.cost.max_increase:
        return Reason(
            rule="cost",
            verdict="reject",
            text=f"{text}; above the limit +{policy.cost.max_increase:.0%}",
        )
    return Reason(rule="cost", verdict="pass", text=text)


SEALED_SKIP: Final = (
    "improver configs are measured on train and validation only; the artefacts they produce "
    "meet the sealed set at their own gate"
)


def decide_improver(
    policy: GatePolicy,
    evidence: MetaEvidence | None,
    envelope: tuple[str, ...],
    *,
    strict: bool = False,
) -> Decision:
    """Every rule, one reason each (note 050): reject anywhere rejects, otherwise a hold
    holds, otherwise promote."""
    reasons = (
        _envelope(envelope, strict),
        _alarms(evidence),
        _validation(policy, evidence),
        Reason(rule="sealed", verdict="skip", text=SEALED_SKIP),
        _cost(policy, evidence),
        Reason(rule="guard", verdict="skip", text="no handoffs at the meta level"),
        Reason(rule="sample", verdict="pass", text="no sealed sample"),
    )
    verdicts = {r.verdict for r in reasons}
    outcome: GateOutcome = (
        "reject" if "reject" in verdicts else "hold" if "hold" in verdicts else "promote"
    )
    return Decision(outcome=outcome, reasons=reasons)
