"""Builders for runs with registry events on every layer (notes 055 and 056).

Artefact ids are synthetic digests: the projections under test read ids, not content. A
layer the event schema does not name yet (Phase 7's `improver`) is built with
`model_construct`, exactly as the registry will hold it once the literal widens; such logs
are for projections only and never pass `check`.
"""

from collections.abc import Sequence
from datetime import timedelta

from habitat_core.canonical import sha256_hex
from habitat_core.environment import EnvVariant, variant_id
from habitat_core.events import (
    SEED_REASON,
    Actor,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    GateDecided,
    Log,
    Payload,
    PromotionDeclined,
    RolledBack,
    RunStarted,
    SealedMeasured,
    TaskScore,
    append,
)
from habitat_core.floor_types import UsageTotals
from habitat_core.gate import (
    ArmSummary,
    GateMode,
    GateOutcome,
    PairedSummary,
    Reason,
    SealedEvidence,
)
from tests.factories import AGENTS, DEPARTMENTS, RUN, SYSTEM, T0, layout

GATE = Actor(kind="system", id="gate")
LEARNER = Actor(kind="learner", id="gepa")
PERSON = Actor(kind="human", id="operator")
GRADER = Actor(kind="grader", id="grader")
KIND = {"context": "context", "harness": "harness", "model": "model", "improver": "improver_config"}


def add(log: Log, payload: Payload, actor: Actor = SYSTEM, minutes: int = 1) -> Log:
    """One event, `minutes` after the previous one, so layers can run on different clocks."""
    at = (log[-1].at + timedelta(minutes=minutes)) if log else T0
    return append(log, run=RUN, at=at, actor=actor, payload=payload)


def art(layer: str, owner: str, n: int) -> str:
    return "sha256:" + sha256_hex(f"{layer}:{owner}:{n}")


def started(agents: Sequence[AgentRef] = AGENTS) -> Log:
    return add(
        (),
        RunStarted(
            run_id=RUN, workspace="commerce-demo", profile="test", seed=0,
            departments=DEPARTMENTS, agents=tuple(agents), layout=layout(),
        ),
    )  # fmt: skip


def _payload[T](cls: type[T], layer: str, **fields: object) -> T:
    """A registry payload on `layer`; a layer outside today's literal is constructed as is."""
    if layer in ("context", "harness", "model", "environment"):
        return cls(layer=layer, **fields)  # type: ignore[call-arg]
    return cls.model_construct(layer=layer, **fields)  # type: ignore[attr-defined, no-any-return]


def register(log: Log, artefact: str, layer: str, parents: tuple[str, ...] = ()) -> Log:
    level = 1 if layer == "improver" else 0
    return add(
        log,
        ArtefactRegistered(
            artefact_id=artefact, kind=KIND.get(layer, layer), level=level, parents=parents
        ),
    )


def seed(log: Log, owner: str, layer: str) -> Log:
    first = art(layer, owner, 1)
    log = register(log, first, layer)
    promoted = _payload(
        ArtefactPromoted, layer, agent=owner, artefact=first, previous=None, gate=None,
        reason=SEED_REASON,
    )  # fmt: skip
    return add(log, promoted)


def summary(gain: float, episodes: int, base: float = 0.5) -> PairedSummary:
    """Paired evidence over `episodes` episodes in all, half per arm."""

    def arm(rate: float) -> ArmSummary:
        return ArmSummary(
            rate=rate, handoff_rate=0.1, tokens=1000, episodes=episodes // 2, alarms=0
        )

    return PairedSummary(
        n=max(1, episodes // 2), repeats=1, confidence=0.95, candidate=arm(base + gain),
        incumbent=arm(base), diff=gain, low=gain - 0.05, high=gain + 0.05, excluded=0,
    )  # fmt: skip


def sealed(candidate: float, incumbent: float, episodes: int = 40) -> SealedEvidence:
    pooled = summary(candidate - incumbent, episodes * 2, base=incumbent)
    return SealedEvidence(pooled=pooled, departments=())


def propose(
    log: Log, owner: str, layer: str, candidate: str, parent: str, round_id: str = "r1"
) -> Log:
    log = register(log, candidate, layer, (parent,))
    proposed = _payload(
        CandidateProposed, layer, agent=owner, candidate=candidate, parent=parent,
        improver="gepa", round=round_id,
    )  # fmt: skip
    return add(log, proposed, LEARNER)


def evaluate(
    log: Log, owner: str, layer: str, candidate: str, episodes: int, round_id: str = "r1"
) -> Log:
    score = TaskScore(department="retail", task_id="1", proxy=0.5, verified=0.5, episodes=1)
    evaluated = _payload(
        CandidateEvaluated, layer, agent=owner, candidate=candidate, split="validation",
        tasks=(score,), proxy=0.5, verified=0.5, episodes=episodes, round=round_id,
    )  # fmt: skip
    return add(log, evaluated, SYSTEM)


def decide(
    log: Log,
    owner: str,
    layer: str,
    candidate: str,
    incumbent: str,
    outcome: GateOutcome,
    *,
    mode: GateMode = "supervised",
    gain: float | None = 0.1,
    episodes: int = 20,
    evidence: SealedEvidence | None = None,
) -> Log:
    decided = _payload(
        GateDecided, layer, agent=owner, candidate=candidate, incumbent=incumbent,
        outcome=outcome, mode=mode,
        reasons=(Reason(rule="validation", verdict="pass", text="validation gained"),),
        validation=None if gain is None else summary(gain, episodes), sealed=evidence,
    )  # fmt: skip
    return add(log, decided, GATE)


def last_seq(log: Log) -> int:
    return log[-1].seq


def promote(log: Log, owner: str, layer: str, artefact: str, previous: str, gate: int) -> Log:
    promoted = _payload(
        ArtefactPromoted, layer, agent=owner, artefact=artefact, previous=previous, gate=gate,
        reason="approved",
    )  # fmt: skip
    return add(log, promoted, PERSON)


def decline(log: Log, owner: str, layer: str, candidate: str, gate: int) -> Log:
    declined = _payload(
        PromotionDeclined, layer, agent=owner, candidate=candidate, gate=gate, reason="not now"
    )
    return add(log, declined, PERSON)


def roll_back(log: Log, owner: str, layer: str, undone: str, restored: str) -> Log:
    rolled = _payload(
        RolledBack, layer, agent=owner, undone=undone, restored=restored, reason="asked"
    )
    return add(log, rolled, PERSON)


def improve(
    log: Log,
    owner: str,
    layer: str,
    parent: str,
    n: int,
    *,
    gain: float = 0.1,
    evaluated: int = 0,
    episodes: int = 20,
    round_id: str | None = None,
    evidence: SealedEvidence | None = None,
    minutes: int = 1,
) -> tuple[Log, str]:
    """Propose, evaluate, gate and promote a new artefact by a person; return it."""
    candidate = art(layer, owner, n)
    rid = round_id or f"{layer}-r{n}"
    log = propose(log, owner, layer, candidate, parent, rid)
    if evaluated:
        log = evaluate(log, owner, layer, candidate, evaluated, rid)
    log = decide(log, owner, layer, candidate, parent, "promote", gain=gain, episodes=episodes,
                 evidence=evidence)  # fmt: skip
    gate = last_seq(log)
    promoted = _payload(
        ArtefactPromoted, layer, agent=owner, artefact=candidate, previous=parent, gate=gate,
        reason="approved",
    )  # fmt: skip
    return add(log, promoted, PERSON, minutes), candidate


def measure(log: Log, owner: str, layer: str, artefact: str, reference: str, rate: float) -> Log:
    measured = _payload(
        SealedMeasured, layer, agent=owner, artefact=artefact, reference=reference,
        purpose="final", sealed=sealed(rate, rate),
    )  # fmt: skip
    return add(log, measured)


def variant(department: str, task: str, n: int) -> EnvVariant:
    return EnvVariant(department=department, task_id=task, rules=f"# rule {n}\n")


def adoptable(log: Log, department: str, found: EnvVariant) -> Log:
    """Register, propose and score a variant solvable, so a person may adopt it."""
    vid = variant_id(found)
    log = add(log, ArtefactRegistered(artefact_id=vid, kind="environment", level=0, parents=()))
    log = add(
        log,
        EnvironmentProposed(
            department=department, task_id=found.task_id, candidate=vid, parent=None,
            arm="abmcts", operator="write", round="e1",
        ),
    )  # fmt: skip
    return add(
        log,
        EnvironmentScored(
            department=department, task_id=found.task_id, candidate=vid, round="e1",
            solvable=True, rollouts=4, passes=2, learnability=0.25,
        ),
    )  # fmt: skip


def adopt(log: Log, department: str, variants: tuple[str, ...], previous: tuple[str, ...]) -> Log:
    adopted = EnvironmentAdopted(
        department=department, variants=variants, previous=previous, reason="harder returns"
    )
    return add(log, adopted, PERSON)


def episode(
    log: Log,
    agent: str,
    task: str,
    passed: bool,
    *,
    tokens: int | None = None,
    graded: str | None = None,
    department: str = "retail",
    split: str = "train",
    visit: str | None = None,
    outcome: str | None = None,
) -> Log:
    """One episode: started, optionally graded with `graded` as its id, then completed."""
    log = add(
        log,
        EpisodeStarted(
            agent=agent, department=department, task_id=task, split=split,  # type: ignore[arg-type]
            seed=0, visit=visit,
        ),
    )  # fmt: skip
    if graded is not None:
        log = add(
            log,
            EpisodeGraded(
                episode_id=graded, agent=agent, department=department, task_id=task,
                outcome=outcome or ("pass" if passed else "fail"),  # type: ignore[arg-type]
                basis=("DB",), checks=(), reported=(), termination="agent_closed",
                governed=False, trajectory="sha256:" + sha256_hex(graded),
            ),
            GRADER,
        )  # fmt: skip
    usage = (
        None
        if tokens is None
        else UsageTotals(calls=2, input_tokens=tokens - tokens // 4, output_tokens=tokens // 4)
    )
    return add(
        log,
        EpisodeCompleted(
            agent=agent, department=department, task_id=task, passed=passed,
            reward_basis=("DB",), usage=usage,
        ),
    )  # fmt: skip
