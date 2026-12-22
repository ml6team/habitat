"""`habitat gate --layer improver`: the meta gate on fresh seeds (design note 050).

The layer-generic gate on the improver layer. Before any probe round: the candidate must be
proposed for the kind, and the envelope may reject it. Then, per fresh seed (one no direct
evaluation of the kind has used), the incumbent's and the candidate's probe rounds run in
the same probe run; the pairs decide with the gate's rule names, and the decision, a
person's answer or the autonomous promotion are recorded like every other layer's.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from habitat_core.events import Actor, ArtefactPromoted, GateDecided
from habitat_core.gate import Decision, GateMode, MetaEvidence, SeedPair
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import MetaConfig
from habitat_core.meta import decide_improver, fresh_seeds, meta_evidence
from habitat_core.registry import active_artefact, registry

from habitat_control.ports import EventStore
from habitat_control.shell.artefacts import get_config
from habitat_control.shell.gate import (
    Approve,
    GateRefusedError,
    answer_now,
    gate_policy,
    people_routing,
)
from habitat_control.shell.improve import round_name
from habitat_control.shell.improvers import envelope_problems, resolve_config
from habitat_control.shell.meta import Learners, Probe, probe, probe_event
from habitat_control.shell.people import raise_due
from habitat_control.shell.runner import Settings, artefact_store, ensure_run
from habitat_control.shell.services import Registry

GATE = Actor(kind="system", id="gate")
SYSTEM = Actor(kind="system", id="control")


@dataclass(frozen=True, slots=True)
class MetaGateRun:
    decision: Decision
    seq: int
    evidence: MetaEvidence | None
    seeds: tuple[int, ...]
    label: str | None
    promoted: bool
    declined: bool


def run_improver_gate(
    settings: Settings,
    services: Registry,
    *,
    kind: ImproverKind,
    candidate: str,
    probe_agent: str,
    run_id: str,
    approve: Approve,
    person: Actor,
    learners: Learners,
    probe_kind: ImproverKind | None = None,
    mode: GateMode | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> MetaGateRun:
    store = ensure_run(settings, run_id)
    found = registry(store.read())
    incumbent_id = active_artefact(found, kind, "improver")
    if incumbent_id is None:
        raise GateRefusedError(f"no {kind} config is active yet: run a round of it first")
    if not any(
        (c.agent, c.layer, c.candidate) == (kind, "improver", candidate) for c in found.candidates
    ):
        raise GateRefusedError(f"{candidate} was not proposed for {kind} (improver)")
    configs = artefact_store(settings)
    challenger = get_config(configs, candidate)
    incumbent = get_config(configs, incumbent_id)
    policy = gate_policy(settings)
    routing = people_routing(settings)
    chosen_mode = mode or policy.mode

    def record(decision: Decision, evidence: MetaEvidence | None) -> int:
        event = GateDecided(
            agent=kind,
            layer="improver",
            candidate=candidate,
            incumbent=incumbent_id,
            outcome=decision.outcome,
            mode=chosen_mode,
            reasons=decision.reasons,
            validation=None,
            sealed=None,
            meta=evidence,
        )
        seq = store.append(event, GATE, datetime.now(UTC)).seq
        raise_due(store, routing)  # note 061: a recommendation or a hold raises its request
        return seq

    outside = envelope_problems(settings, challenger, incumbent)
    if outside:
        decision = decide_improver(policy, None, outside)
        return MetaGateRun(decision, record(decision, None), None, (), None, False, False)
    meta = resolve_config(settings, store, "meta")
    assert isinstance(meta, MetaConfig)
    seeds = fresh_seeds(found, kind, meta.seeds)
    label = round_name("metagate")
    pairs: list[SeedPair] = []
    alarms = 0
    for seed in seeds:
        measured: list[Probe] = []
        for arm, config in (("incumbent", incumbent), ("candidate", challenger)):
            progress(f"meta gate: {arm} on fresh seed {seed}")
            found_probe = probe(
                settings, services, config=config, probe_agent=probe_agent, seed=seed,
                label=label, meta=meta, learners=learners, source_run=run_id,
                probe_kind=probe_kind, client=client, progress=progress,
            )  # fmt: skip
            store.append(
                probe_event(
                    found_probe,
                    probe_agent=probe_agent,
                    purpose="gate",
                    round_id=label,
                    producer=None,
                ),
                SYSTEM,
                datetime.now(UTC),
            )
            measured.append(found_probe)
        held, tried = measured
        alarms += held.alarms + tried.alarms
        pairs.append(
            SeedPair(
                seed=seed,
                candidate_gain=tried.gain,
                candidate_rollouts=tried.rollouts,
                incumbent_gain=held.gain,
                incumbent_rollouts=held.rollouts,
            )
        )
    evidence = meta_evidence(pairs, policy.confidence, alarms)
    decision = decide_improver(policy, evidence, ())
    seq = record(decision, evidence)
    promoted = declined = False
    if decision.outcome == "promote" and chosen_mode == "autonomous":
        promoted = _promote(store, kind, candidate, incumbent_id, seq, GATE, "autonomous gate")
        raise_due(store, routing)  # note 061: the autonomous promotion goes for review
    elif decision.outcome in ("promote", "hold"):
        promoted, declined = answer_now(
            store, (kind, "improver", seq), approve(decision), person, routing
        )
    return MetaGateRun(decision, seq, evidence, seeds, label, promoted, declined)


def _promote(
    store: EventStore,
    kind: str,
    candidate: str,
    previous: str,
    seq: int,
    actor: Actor,
    reason: str,
) -> bool:
    store.append(
        ArtefactPromoted(
            agent=kind,
            layer="improver",
            artefact=candidate,
            previous=previous,
            gate=seq,
            reason=reason,
        ),
        actor,
        datetime.now(UTC),
    )
    return True
