"""Builders for runs with improver configs, the candidates they produced, gate decisions and
probe rounds (design notes 048 to 050)."""

from habitat_core.context import AgentContext, context_id
from habitat_core.events import (
    SEED_REASON,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    GateDecided,
    Log,
    MetaEvaluated,
    TaskScore,
)
from habitat_core.gate import GateOutcome, MetaEvidence, Reason, SeedPair
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    IMPROVER_CONFIG_KIND,
    ImproverConfig,
    config_level,
    improver_config_id,
    seed_config,
)
from habitat_core.registry import active_artefact, registry
from habitat_core.state import check
from tests.factories import add
from tests.registry_logs import GATE, LEARNER, PERSON, SEED, SYSTEM, context, seed_active, summary


def config(kind: str, **fields: object) -> ImproverConfig:
    return CONFIG_ADAPTER.validate_python({"kind": kind, **fields})


def register_config(log: Log, found: ImproverConfig, parents: tuple[str, ...] = ()) -> Log:
    return add(
        log,
        ArtefactRegistered(
            artefact_id=improver_config_id(found),
            kind=IMPROVER_CONFIG_KIND,
            level=config_level(found.kind),
            parents=parents,
        ),
        SYSTEM,
    )


def seed_kind(log: Log, kind: ImproverKind) -> Log:
    seed = seed_config(kind)
    log = register_config(log, seed)
    return add(
        log,
        ArtefactPromoted(
            agent=kind,
            layer="improver",
            artefact=improver_config_id(seed),
            previous=None,
            gate=None,
            reason=SEED_REASON,
        ),
        SYSTEM,
    )


def with_seeds() -> Log:
    """Ava's seed context, and the seed `gepa` and `meta` configs, all active."""
    return seed_kind(seed_kind(seed_active(), "gepa"), "meta")


def candidate(index: int) -> AgentContext:
    return context("ava", f"Follow the policy. Rule {index}.")


def propose_under(log: Log, found: AgentContext, producer: str, round_id: str = "r1") -> Log:
    log = add(
        log,
        ArtefactRegistered(
            artefact_id=context_id(found), kind="context", level=0, parents=(context_id(SEED),)
        ),
        SYSTEM,
    )
    return add(
        log,
        CandidateProposed(
            agent="ava",
            layer="context",
            candidate=context_id(found),
            parent=context_id(SEED),
            improver="gepa",
            round=round_id,
            improver_config=producer,
        ),
        LEARNER,
    )


def evaluated_under(
    log: Log, found: AgentContext, producer: str, episodes: int, round_id: str = "r1"
) -> Log:
    return add(
        log,
        CandidateEvaluated(
            agent="ava",
            layer="context",
            candidate=context_id(found),
            split="validation",
            tasks=(TaskScore(department="retail", task_id="7", proxy=0, verified=0, episodes=1),),
            proxy=0,
            verified=0,
            episodes=episodes,
            round=round_id,
            improver_config=producer,
        ),
        LEARNER,
    )


def gated(log: Log, found: AgentContext, outcome: GateOutcome, gain: float) -> Log:
    active = active_artefact(registry(log), "ava", "context")
    assert active is not None
    return add(
        log,
        GateDecided(
            agent="ava",
            layer="context",
            candidate=context_id(found),
            incumbent=active,
            outcome=outcome,
            mode="supervised",
            reasons=(Reason(rule="validation", verdict="pass", text="validation"),),
            validation=summary(0.5 + gain, 0.5),
            sealed=None,
        ),
        GATE,
    )


def promoted_by_person(log: Log, found: AgentContext) -> Log:
    decision = max(
        e.seq
        for e in log
        if isinstance(e.payload, GateDecided) and e.payload.candidate == context_id(found)
    )
    return add(
        log,
        ArtefactPromoted(
            agent="ava",
            layer="context",
            artefact=context_id(found),
            previous=context_id(SEED),
            gate=decision,
            reason="approved",
        ),
        PERSON,
    )


def probe(
    log: Log,
    found: ImproverConfig,
    seed: int,
    gain: float,
    rollouts: int,
    *,
    purpose: str = "search",
    round_id: str = "meta-1",
    producer: str | None = None,
    alarms: int = 0,
) -> Log:
    return add(
        log,
        MetaEvaluated.model_validate(
            {
                "kind": found.kind,
                "config": improver_config_id(found),
                "probe_agent": "ava",
                "seed": seed,
                "purpose": purpose,
                "round": round_id,
                "probe_run": f"{round_id}-s{seed}",
                "probe_round": f"probe-{seed}",
                "start": context_id(SEED),
                "best": None,
                "gain": gain,
                "rollouts": rollouts,
                "alarms": alarms,
                "improver_config": producer,
            }
        ),
        SYSTEM,
    )


def propose_config(log: Log, found: ImproverConfig, round_id: str, producer: str) -> Log:
    parent = improver_config_id(seed_config(found.kind))
    log = register_config(log, found, (parent,))
    return add(
        log,
        CandidateProposed(
            agent=found.kind,
            layer="improver",
            candidate=improver_config_id(found),
            parent=parent,
            improver="meta",
            round=round_id,
            improver_config=producer,
        ),
        LEARNER,
    )


def meta_round_run() -> tuple[Log, ImproverConfig]:
    """A meta round under the seed `meta` config: the seed `gepa` config and a new one probed on
    seeds 0 and 1, the new one proposed; then context candidates under each config, the seed's
    accepted at the gate, and the new config's evaluated."""
    seed_gepa = seed_config("gepa")
    seed_meta = improver_config_id(seed_config("meta"))
    better = config("gepa", minibatch=5)
    log = with_seeds()
    log = register_config(log, better)
    for seed in (0, 1):
        log = probe(log, seed_gepa, seed, 0.0, 10, producer=seed_meta)
        log = probe(log, better, seed, 0.25, 10, producer=seed_meta)
    log = propose_config(log, better, "meta-1", seed_meta)
    first, second = candidate(1), candidate(2)
    log = propose_under(log, first, improver_config_id(seed_gepa))
    log = evaluated_under(log, first, improver_config_id(seed_gepa), 4)
    log = gated(log, first, "promote", 0.25)
    log = propose_under(log, second, improver_config_id(better), "r2")
    log = evaluated_under(log, second, improver_config_id(better), 6, "r2")
    assert check(log) == (), check(log)
    return log, better


def evidence(
    candidate: tuple[float, float],
    incumbent: tuple[float, float],
    rollouts: tuple[int, int],
    alarms: int = 0,
) -> MetaEvidence:
    from habitat_core.meta import meta_evidence

    pairs = tuple(
        SeedPair(
            seed=index,
            candidate_gain=c,
            candidate_rollouts=rollouts[0],
            incumbent_gain=i,
            incumbent_rollouts=rollouts[1],
        )
        for index, (c, i) in enumerate(zip(candidate, incumbent, strict=True))
    )
    return meta_evidence(pairs, 0.95, alarms)
