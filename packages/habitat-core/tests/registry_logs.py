"""Builders for runs with contexts, candidates, gate decisions and promotions (note 020)."""

from habitat_core.context import AgentContext, Lesson, context_id
from habitat_core.events import (
    SEED_REASON,
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    GateDecided,
    Log,
    RolledBack,
    RunStarted,
)
from habitat_core.gate import ArmSummary, GateMode, GateOutcome, PairedSummary, Reason
from tests.factories import AGENTS, DEPARTMENTS, RUN, add, layout

SYSTEM = Actor(kind="system", id="control")
GATE = Actor(kind="system", id="gate")
LEARNER = Actor(kind="learner", id="gepa")
PERSON = Actor(kind="human", id="operator")
HARNESS = "habitat.dspy_react"


def context(agent: str, resolve: str, lessons: tuple[Lesson, ...] = ()) -> AgentContext:
    return AgentContext(
        agent=agent,
        harness=HARNESS,
        instructions={"triage": "Name what the customer needs.", "resolve": resolve},
        lessons=lessons,
    )


SEED = context("ava", "Follow the policy.")
FIRST = context("ava", "Follow the policy. Quote order ids with their #.")
SECOND = context("ava", "Follow the policy. Confirm before every write.")


def started() -> Log:
    return add(
        (),
        RunStarted(
            run_id=RUN,
            workspace="commerce-demo",
            profile="test",
            seed=0,
            departments=DEPARTMENTS,
            agents=AGENTS,
            layout=layout(),
        ),
    )


def register(log: Log, found: AgentContext, parents: tuple[str, ...] = ()) -> Log:
    return add(
        log,
        ArtefactRegistered(artefact_id=context_id(found), kind="context", level=0, parents=parents),
        SYSTEM,
    )


def seed_active() -> Log:
    log = register(started(), SEED)
    return add(
        log,
        ArtefactPromoted(
            agent="ava",
            layer="context",
            artefact=context_id(SEED),
            previous=None,
            gate=None,
            reason=SEED_REASON,
        ),
        SYSTEM,
    )


def propose(log: Log, found: AgentContext, parent: AgentContext = SEED) -> Log:
    log = register(log, found, (context_id(parent),))
    return add(
        log,
        CandidateProposed(
            agent="ava",
            layer="context",
            candidate=context_id(found),
            parent=context_id(parent),
            improver="gepa",
            round="r1",
        ),
        LEARNER,
    )


def summary(candidate: float, incumbent: float, n: int = 10) -> PairedSummary:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.1, tokens=1000, episodes=n, alarms=0)

    diff = candidate - incumbent
    return PairedSummary(
        n=n,
        repeats=1,
        confidence=0.95,
        candidate=arm(candidate),
        incumbent=arm(incumbent),
        diff=diff,
        low=max(-1, diff - 0.1),
        high=min(1, diff + 0.1),
        excluded=0,
    )


def decide(
    log: Log,
    found: AgentContext,
    outcome: GateOutcome,
    mode: GateMode,
    incumbent: AgentContext = SEED,
) -> Log:
    return add(
        log,
        GateDecided(
            agent="ava",
            layer="context",
            candidate=context_id(found),
            incumbent=context_id(incumbent),
            outcome=outcome,
            mode=mode,
            reasons=(Reason(rule="validation", verdict="pass", text="validation gained"),),
            validation=summary(0.6, 0.5),
            sealed=None,
        ),
        GATE,
    )


def decision_seq(log: Log, found: AgentContext) -> int:
    return max(
        e.seq
        for e in log
        if isinstance(e.payload, GateDecided) and e.payload.candidate == context_id(found)
    )


def promote(
    log: Log,
    found: AgentContext,
    actor: Actor,
    previous: AgentContext | None = SEED,
    gate: int | None = None,
    reason: str = "approved",
) -> Log:
    return add(
        log,
        ArtefactPromoted(
            agent="ava",
            layer="context",
            artefact=context_id(found),
            previous=context_id(previous) if previous else None,
            gate=gate,
            reason=reason,
        ),
        actor,
    )


def roll_back(log: Log, undone: AgentContext, restored: AgentContext) -> Log:
    return add(
        log,
        RolledBack(
            agent="ava",
            layer="context",
            undone=context_id(undone),
            restored=context_id(restored),
            reason="the operator asked",
        ),
        PERSON,
    )
