"""The registry as a projection of a run's log (design note 020). Pure.

Artefacts with their parents, candidates with their status, evaluations, gate decisions,
the active artefact per agent and layer, and the history of promotions, declines and
rollbacks, all folded from the events. `check` (in `state`) has already refused a log in
which a promotion skipped the gate, so the fold trusts the order it is given.
"""

from typing import Literal

from pydantic import JsonValue

from .domain import Value
from .events import (
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    ExperimentStarted,
    GateDecided,
    Layer,
    Log,
    MetaEvaluated,
    PromotionDeclined,
    RolledBack,
    SealedMeasured,
    TaskScore,
)
from .gate import GateMode, GateOutcome, MetaEvidence, PairedSummary, Reason, SealedEvidence
from .improver_kinds import ImproverKind
from .problems import Problem

Status = Literal["proposed", "recommended", "held", "rejected", "declined", "promoted"]
_BY_OUTCOME: dict[GateOutcome, Status] = {
    "promote": "recommended",
    "hold": "held",
    "reject": "rejected",
}


class ArtefactNode(Value):
    id: str
    kind: str
    level: int
    parents: tuple[str, ...]
    seq: int


class CandidateRow(Value):
    seq: int
    agent: str
    layer: Layer
    candidate: str
    parent: str
    improver: str
    round: str
    status: Status
    # The improver config the round ran under (design note 048); none before Phase 7.
    improver_config: str | None = None


class EvaluationRow(Value):
    seq: int
    agent: str
    layer: Layer
    artefact: str
    split: Literal["train", "validation"]
    tasks: tuple[TaskScore, ...]
    proxy: float
    verified: float
    episodes: int
    round: str
    # Mean agent tokens per episode (design note 040); none for evaluations before Phase 5.
    tokens: float | None = None
    # The improver config the round ran under (design note 048); none before Phase 7.
    improver_config: str | None = None


class DecisionRow(Value):
    seq: int
    agent: str
    layer: Layer
    candidate: str
    incumbent: str
    outcome: GateOutcome
    mode: GateMode
    reasons: tuple[Reason, ...]
    validation: PairedSummary | None
    sealed: SealedEvidence | None
    # The meta gate's paired evidence (design note 050); none on every other layer.
    meta: MetaEvidence | None = None


class HistoryRow(Value):
    seq: int
    kind: Literal["promote", "decline", "rollback"]
    agent: str
    layer: Layer
    artefact: str
    previous: str | None
    gate: int | None
    actor: Actor
    reason: str


class ActiveRow(Value):
    agent: str
    layer: Layer
    artefact: str
    since: int


class MeasurementRow(Value):
    seq: int
    agent: str
    layer: Layer
    artefact: str
    reference: str
    purpose: Literal["promotion", "final"]
    sealed: SealedEvidence


class ProbeRow(Value):
    """One probe round of a direct meta-evaluation (design note 049)."""

    seq: int
    kind: ImproverKind
    config: str
    probe_agent: str
    seed: int
    purpose: Literal["search", "gate"]
    round: str
    probe_run: str
    probe_round: str
    start: str
    best: str | None
    gain: float
    rollouts: int
    alarms: int = 0
    improver_config: str | None = None


class ExperimentInfo(Value):
    experiment: str
    arm: str
    seed: int
    spec: str
    overrides: dict[str, JsonValue]


# Note 121: the owned model's layer is gone. Its events stay in a log's history; they set no
# active artefact, so nothing acts on a layer that no longer exists.
RETIRED_LAYERS: frozenset[str] = frozenset({"model"})


class Registry(Value):
    artefacts: tuple[ArtefactNode, ...]
    candidates: tuple[CandidateRow, ...]
    evaluations: tuple[EvaluationRow, ...]
    decisions: tuple[DecisionRow, ...]
    active: tuple[ActiveRow, ...]
    history: tuple[HistoryRow, ...]
    measurements: tuple[MeasurementRow, ...]
    experiment: ExperimentInfo | None
    # Phase 7 (design note 049): every probe round of a direct meta-evaluation in this run.
    probes: tuple[ProbeRow, ...] = ()


def _status(
    candidate: CandidateProposed,
    decisions: list[DecisionRow],
    history: list[HistoryRow],
) -> Status:
    mine = (candidate.agent, candidate.layer, candidate.candidate)
    if any(h.kind == "promote" and (h.agent, h.layer, h.artefact) == mine for h in history):
        return "promoted"
    latest = next((d for d in reversed(decisions) if (d.agent, d.layer, d.candidate) == mine), None)
    if latest is None:
        return "proposed"
    declined = any(
        h.kind == "decline" and (h.agent, h.layer, h.artefact) == mine and h.seq > latest.seq
        for h in history
    )
    if declined:
        return "declined"
    return _BY_OUTCOME[latest.outcome]


def registry(log: Log) -> Registry:
    artefacts: list[ArtefactNode] = []
    proposed: list[tuple[int, CandidateProposed]] = []
    evaluations: list[EvaluationRow] = []
    decisions: list[DecisionRow] = []
    history: list[HistoryRow] = []
    active: dict[tuple[str, Layer], ActiveRow] = {}
    measurements: list[MeasurementRow] = []
    probes: list[ProbeRow] = []
    experiment: ExperimentInfo | None = None
    for envelope in log:
        seq = envelope.seq
        match envelope.payload:
            case ArtefactRegistered() as p:
                artefacts.append(
                    ArtefactNode(
                        id=p.artefact_id, kind=p.kind, level=p.level, parents=p.parents, seq=seq
                    )
                )
            case CandidateProposed() as p:
                proposed.append((seq, p))
            case CandidateEvaluated() as p:
                evaluations.append(
                    EvaluationRow(
                        seq=seq,
                        agent=p.agent,
                        layer=p.layer,
                        artefact=p.candidate,
                        split=p.split,
                        tasks=p.tasks,
                        proxy=p.proxy,
                        verified=p.verified,
                        episodes=p.episodes,
                        round=p.round,
                        tokens=p.tokens,
                        improver_config=p.improver_config,
                    )
                )
            case GateDecided() as p:
                decisions.append(
                    DecisionRow(
                        seq=seq,
                        agent=p.agent,
                        layer=p.layer,
                        candidate=p.candidate,
                        incumbent=p.incumbent,
                        outcome=p.outcome,
                        mode=p.mode,
                        reasons=p.reasons,
                        validation=p.validation,
                        sealed=p.sealed,
                        meta=p.meta,
                    )
                )
            case ArtefactPromoted() as p:
                history.append(
                    HistoryRow(
                        seq=seq,
                        kind="promote",
                        agent=p.agent,
                        layer=p.layer,
                        artefact=p.artefact,
                        previous=p.previous,
                        gate=p.gate,
                        actor=envelope.actor,
                        reason=p.reason,
                    )
                )
                if p.layer not in RETIRED_LAYERS:
                    active[(p.agent, p.layer)] = ActiveRow(
                        agent=p.agent, layer=p.layer, artefact=p.artefact, since=seq
                    )
            case PromotionDeclined() as p:
                history.append(
                    HistoryRow(
                        seq=seq,
                        kind="decline",
                        agent=p.agent,
                        layer=p.layer,
                        artefact=p.candidate,
                        previous=None,
                        gate=p.gate,
                        actor=envelope.actor,
                        reason=p.reason,
                    )
                )
            case RolledBack() as p:
                history.append(
                    HistoryRow(
                        seq=seq,
                        kind="rollback",
                        agent=p.agent,
                        layer=p.layer,
                        artefact=p.restored,
                        previous=p.undone,
                        gate=None,
                        actor=envelope.actor,
                        reason=p.reason,
                    )
                )
                if p.layer not in RETIRED_LAYERS:
                    active[(p.agent, p.layer)] = ActiveRow(
                        agent=p.agent, layer=p.layer, artefact=p.restored, since=seq
                    )
            case ExperimentStarted() as p:
                experiment = ExperimentInfo(
                    experiment=p.experiment,
                    arm=p.arm,
                    seed=p.seed,
                    spec=p.spec,
                    overrides=p.overrides,
                )
            case SealedMeasured() as p:
                measurements.append(
                    MeasurementRow(
                        seq=seq,
                        agent=p.agent,
                        layer=p.layer,
                        artefact=p.artefact,
                        reference=p.reference,
                        purpose=p.purpose,
                        sealed=p.sealed,
                    )
                )
            case MetaEvaluated() as p:
                probes.append(ProbeRow(seq=seq, **p.model_dump(exclude={"type"})))
            case _:
                pass
    candidates = tuple(
        CandidateRow(
            seq=seq,
            agent=p.agent,
            layer=p.layer,
            candidate=p.candidate,
            parent=p.parent,
            improver=p.improver,
            round=p.round,
            status=_status(p, decisions, history),
            improver_config=p.improver_config,
        )
        for seq, p in proposed
    )
    return Registry(
        artefacts=tuple(artefacts),
        candidates=candidates,
        evaluations=tuple(evaluations),
        decisions=tuple(decisions),
        active=tuple(sorted(active.values(), key=lambda a: (a.agent, a.layer))),
        history=tuple(history),
        measurements=tuple(measurements),
        experiment=experiment,
        probes=tuple(probes),
    )


def active_artefact(found: Registry, agent: str, layer: Layer) -> str | None:
    return next((a.artefact for a in found.active if (a.agent, a.layer) == (agent, layer)), None)


def rollback_target(found: Registry, agent: str, layer: Layer, to: str | None) -> str | Problem:
    """Where a rollback goes: `to`, or the artefact active before the current one."""
    current = active_artefact(found, agent, layer)
    if current is None:
        return Problem(code="nothing_active", message=f"{agent} has no active {layer}")
    promoted = [
        h.artefact
        for h in found.history
        if h.kind == "promote" and (h.agent, h.layer) == (agent, layer)
    ]
    if to is not None:
        if to == current or to not in promoted:
            return Problem(
                code="rollback_target_unknown",
                message=f"{to} was never promoted for {agent} ({layer}), or is active now",
            )
        return to
    # Walk back through promotions only: seed -> A -> B rolls back to A, then to the seed.
    earlier = [
        h.previous
        for h in reversed(found.history)
        if h.kind == "promote"
        and (h.agent, h.layer) == (agent, layer)
        and h.artefact == current
        and h.previous
    ]
    if not earlier:
        return Problem(
            code="nothing_to_roll_back_to",
            message=f"{agent}'s active {layer} is its first; there is nothing earlier",
        )
    return earlier[0]


def sealed_evaluations(found: Registry, agent: str, layer: Layer | None = None) -> int:
    """Gate decisions that consulted the sealed set: the looks counted against the limit.
    Without a layer, the looks on every layer (design note 040: one limit per agent)."""
    return sum(
        1
        for d in found.decisions
        if d.agent == agent and layer in (None, d.layer) and d.sealed is not None
    )


def lineage(found: Registry, agent: str, layer: Layer) -> tuple[ArtefactNode, ...]:
    """The artefacts of one agent and layer: every one ever promoted, proposed or evaluated."""
    mine = {
        *(c.candidate for c in found.candidates if (c.agent, c.layer) == (agent, layer)),
        *(c.parent for c in found.candidates if (c.agent, c.layer) == (agent, layer)),
        *(h.artefact for h in found.history if (h.agent, h.layer) == (agent, layer)),
        *(e.artefact for e in found.evaluations if (e.agent, e.layer) == (agent, layer)),
    }
    return tuple(a for a in found.artefacts if a.id in mine)
