"""A person answers a gate decision later (design note 054, B054.10 to B054.15). Pure.

A supervised recommendation or a hold waits for a person. `answer` turns a person's yes or
no into the event the log records, `ArtefactPromoted` or `PromotionDeclined`, but only while
the decision still stands: not rejected, not answered, not superseded by a later decision on
the same candidate, and with its incumbent still active. The run's store then applies the
log's own checks (a person promotes a supervised or held decision, B020.2). The answer names
the decision's open request, when one was raised (note 061).
"""

from collections.abc import Iterable

from .domain import Value
from .events import ArtefactPromoted, Envelope, GateDecided, PromotionDeclined
from .gate import GateMode, GateOutcome
from .history import changes
from .problems import Problem
from .registry import RETIRED_LAYERS
from .requests import open_requests

Answer = ArtefactPromoted | PromotionDeclined


class Pending(Value):
    """A decision waiting for a person."""

    seq: int
    agent: str
    layer: str
    candidate: str
    incumbent: str
    outcome: GateOutcome
    mode: GateMode


def _decisions(log: tuple[Envelope, ...], agent: str, layer: str) -> list[tuple[int, GateDecided]]:
    return [
        (e.seq, e.payload)
        for e in log
        if isinstance(e.payload, GateDecided)
        and (e.payload.agent, str(e.payload.layer)) == (agent, layer)
    ]


def _active(log: tuple[Envelope, ...], agent: str, layer: str) -> str | None:
    found = [c.artefact for c in changes(log) if (c.owner, c.layer) == (agent, layer)]
    return found[-1] if found else None


def answerable(log: tuple[Envelope, ...], seq: int, decision: GateDecided) -> Problem | None:
    """Why this decision can no longer be answered, or none."""
    if str(decision.layer) in RETIRED_LAYERS:
        return Problem(
            code="retired_layer",
            message=f"the {decision.layer} layer was removed (note 121); nothing to answer",
            seq=seq,
        )
    if decision.outcome == "reject":
        return Problem(
            code="decision_rejected",
            message=f"the gate rejected {decision.candidate} at seq {seq}; there is nothing to "
            "approve or decline",
            seq=seq,
        )
    answered = any(
        isinstance(e.payload, ArtefactPromoted | PromotionDeclined) and e.payload.gate == seq
        for e in log
    )
    if answered:
        return Problem(
            code="decision_answered", message=f"the decision at seq {seq} is answered", seq=seq
        )
    superseded = any(
        isinstance(e.payload, GateDecided)
        and e.seq > seq
        and (e.payload.agent, e.payload.layer, e.payload.candidate)
        == (decision.agent, decision.layer, decision.candidate)
        for e in log
    )
    if superseded:
        return Problem(
            code="decision_superseded",
            message=f"a later gate decision on {decision.candidate} replaces seq {seq}",
            seq=seq,
        )
    active = _active(log, decision.agent, str(decision.layer))
    if active != decision.incumbent:
        return Problem(
            code="incumbent_changed",
            message=f"the decision at seq {seq} compared against {decision.incumbent}, but the "
            f"active {decision.layer} of {decision.agent} is now {active}",
            seq=seq,
        )
    return None


def pending(log: Iterable[Envelope], agent: str, layer: str) -> tuple[Pending, ...]:
    """Every decision of the agent and layer a person may still answer, oldest first."""
    envelopes = tuple(log)
    return tuple(
        Pending(
            seq=seq,
            agent=d.agent,
            layer=str(d.layer),
            candidate=d.candidate,
            incumbent=d.incumbent,
            outcome=d.outcome,
            mode=d.mode,
        )
        for seq, d in _decisions(envelopes, agent, layer)
        if answerable(envelopes, seq, d) is None
    )


def answer(
    log: Iterable[Envelope],
    agent: str,
    layer: str,
    seq: int | None,
    *,
    approve: bool,
    reason: str,
) -> Answer | Problem:
    """The event a person's answer records, or why the decision cannot be answered."""
    envelopes = tuple(log)
    decisions = _decisions(envelopes, agent, layer)
    if seq is None:
        waiting = [(s, d) for s, d in decisions if answerable(envelopes, s, d) is None]
        if not waiting:
            return Problem(
                code="nothing_waiting",
                message=f"no {layer} decision of {agent} waits for a person",
            )
        seq, decision = waiting[-1]
    else:
        found = next((d for s, d in decisions if s == seq), None)
        if found is None:
            return Problem(
                code="no_such_decision",
                message=f"seq {seq} is not a {layer} gate decision of {agent}",
                seq=seq,
            )
        decision = found
        problem = answerable(envelopes, seq, decision)
        if problem is not None:
            return problem
    # Design note 061: an answer names the open request on its decision, if one was raised.
    request = open_requests(envelopes).get(("decision", str(seq)))
    if approve:
        return ArtefactPromoted(
            agent=decision.agent, layer=decision.layer, artefact=decision.candidate,
            previous=decision.incumbent, gate=seq, reason=reason, request=request,
        )  # fmt: skip
    return PromotionDeclined(
        agent=decision.agent, layer=decision.layer, candidate=decision.candidate, gate=seq,
        reason=reason, request=request,
    )  # fmt: skip
