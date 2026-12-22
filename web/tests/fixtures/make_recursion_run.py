"""Generate the recursion view's fixture run (design note 050).

The improver layer of a workspace run, as the control plane records it:

- the seed `gepa`, `reflection` and `meta` configs are registered and promoted by the system;
- a context round under the seed `gepa` config proposes context A; the gate recommends it and
  a person promotes it; a lessons round under the seed `reflection` config proposes context L,
  which the gate rejects;
- a meta round under the seed `meta` config searches the `gepa` config for Ava on seeds 0 and
  1: the seed, G1 (a minibatch of 5) and G2 (a validation limit of 2 and a budget share of 0.8)
  are probed; G1 and G2 are proposed, G2 best;
- the meta gate runs the seed and G2 on the fresh seeds 2 and 3, recommends G2, and a person
  promotes it; a context round under G2 then proposes context B;
- a level-3 round searches the meta config itself: M1 (an objective addition) is proposed by
  the meta-improver, probed with two nested meta rounds.

Every number is fictional. Note 121 retired the `reflection` kind; its seed config is written
here as Phase 7 stored it, so the run stays an old log whose improver layer names it.

    uv run --project packages/habitat-core python web/tests/fixtures/make_recursion_run.py
"""

from datetime import timedelta
from pathlib import Path
from typing import Literal

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.context import AgentContext, Lesson, context_content, context_id
from habitat_core.domain import Value
from habitat_core.events import (
    SEED_REASON,
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    GateDecided,
    Log,
    MetaEvaluated,
    Payload,
    RunStarted,
    TaskScore,
    append,
)
from habitat_core.gate import (
    ArmSummary,
    GatePolicy,
    PairedSummary,
    Reason,
    SeedPair,
)
from habitat_core.improver_kinds import META_KIND
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    IMPROVER_CONFIG_KIND,
    ImproverConfig,
    seed_config,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.meta import decide_improver, meta_evidence
from habitat_core.state import check
from habitat_core.town import default_layout
from make_desk_run import AGENTS, DEPARTMENTS, T0

HERE = Path(__file__).resolve().parent
OUT = HERE / "recursion-run"
ARTEFACTS = HERE / "artefacts"
RUN = "recursion-fixture"
CONTROL = Actor(kind="system", id="control")
GATE = Actor(kind="system", id="gate")
PERSON = Actor(kind="human", id="operator")
POLICY = GatePolicy(version=0)
HARNESS = "habitat.dspy_react"

SEED_CONTEXT = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={"triage": "Name what the customer needs.", "resolve": "Follow the policy."},
)
CONTEXT_A = SEED_CONTEXT.model_copy(
    update={"instructions": {**SEED_CONTEXT.instructions, "resolve": "Look the order up first."}}
)
CONTEXT_B = CONTEXT_A.model_copy(
    update={
        "instructions": {
            **CONTEXT_A.instructions,
            "resolve": "Look the order up first. Confirm before every write.",
        }
    }
)


# The lesson writer's instructions, the retired `reflection` seed's (note 121 removed both).
LESSON_WRITER_INSTRUCTIONS = (
    "You coach a customer service agent. From the episodes below, write at most three short,\n"
    "general lessons that would have changed the outcome of the failed ones. Each lesson is one\n"
    "sentence the agent can follow next time, about this business's tools and policy, not about\n"
    "one customer. Cite the episode ids each lesson rests on. Do not repeat a current lesson."
)


class RetiredReflection(Value):
    """The `reflection` seed config as Phase 7 stored it (note 048); note 121 retired the kind."""

    kind: Literal["reflection"] = "reflection"
    threshold: float = 5.0
    writer_instructions: str = LESSON_WRITER_INSTRUCTIONS


Config = ImproverConfig | RetiredReflection

GEPA = seed_config("gepa")
REFLECTION = RetiredReflection()
META = seed_config("meta")


def level_of(found: Config) -> int:
    return 2 if found.kind == META_KIND else 1


def content_of(found: Config) -> str:
    return canonical_json(found.model_dump(mode="json"))


def config_id(found: Config) -> str:
    return artifact_id(IMPROVER_CONFIG_KIND, level_of(found), content_of(found))


def config(kind: str, **fields: object) -> ImproverConfig:
    return CONFIG_ADAPTER.validate_python({"kind": kind, **fields})


G1 = config("gepa", minibatch=5)
G2 = config("gepa", minibatch=5, validation_limit=2, budget_share=0.8)
M1 = config("meta", objective_addition="Prefer configurations that look at failed checks first.")


def lessons_context() -> AgentContext:
    return SEED_CONTEXT.model_copy(
        update={"lessons": (Lesson(text="Look the order up before answering.", cites=("e1",)),)}
    )


def summary(candidate: float, incumbent: float, n: int = 4) -> PairedSummary:
    def arm(rate: float) -> ArmSummary:
        return ArmSummary(rate=rate, handoff_rate=0.0, tokens=6000, episodes=n, alarms=0)

    diff = candidate - incumbent
    return PairedSummary(
        n=n,
        repeats=1,
        confidence=0.95,
        candidate=arm(candidate),
        incumbent=arm(incumbent),
        diff=diff,
        low=max(-1.0, diff - 0.3),
        high=min(1.0, diff + 0.3),
        excluded=0,
    )


def main() -> None:
    log: Log = ()

    def add(payload: Payload, actor: Actor = CONTROL) -> int:
        nonlocal log
        log = append(log, run=RUN, at=T0 + timedelta(seconds=len(log)), actor=actor,
                     payload=payload)  # fmt: skip
        return log[-1].seq

    def register_context(found: AgentContext, parents: tuple[str, ...] = ()) -> None:
        add(ArtefactRegistered(artefact_id=context_id(found), kind="context", level=0,
                               parents=parents))  # fmt: skip

    def register_config(found: Config, parents: tuple[str, ...] = ()) -> None:
        add(ArtefactRegistered(artefact_id=config_id(found), kind=IMPROVER_CONFIG_KIND,
                               level=level_of(found), parents=parents))  # fmt: skip

    def seed(found: Config) -> None:
        register_config(found)
        add(ArtefactPromoted(agent=found.kind, layer="improver", artefact=config_id(found),
                             previous=None, gate=None, reason=SEED_REASON))  # fmt: skip

    def evaluate(found: AgentContext, verified: float, episodes: int, round_id: str,
                 producer: ImproverConfig) -> None:  # fmt: skip
        add(
            CandidateEvaluated(
                agent="ava", layer="context", candidate=context_id(found), split="validation",
                tasks=(TaskScore(department="retail", task_id="20", proxy=verified,
                                 verified=verified, episodes=episodes),),
                proxy=verified, verified=verified, episodes=episodes, round=round_id,
                tokens=6000.0, improver_config=config_id(producer),
            ),
            Actor(kind="learner", id=producer.kind),
        )  # fmt: skip

    def propose_context(found: AgentContext, parent: AgentContext, improver: str, round_id: str,
                        producer: Config) -> None:  # fmt: skip
        register_context(found, (context_id(parent),))
        add(
            CandidateProposed(
                agent="ava", layer="context", candidate=context_id(found),
                parent=context_id(parent), improver=improver, round=round_id,
                improver_config=config_id(producer),
            ),
            Actor(kind="learner", id=improver),
        )  # fmt: skip

    def gate_context(found: AgentContext, incumbent: AgentContext, gain: float) -> int:
        outcome = "promote" if gain >= POLICY.validation.min_gain else "reject"
        verdict = "pass" if outcome == "promote" else "reject"
        return add(
            GateDecided(
                agent="ava", layer="context", candidate=context_id(found),
                incumbent=context_id(incumbent), outcome=outcome, mode="supervised",
                reasons=(Reason(rule="validation", verdict=verdict,
                                text=f"validation gain {gain:+.3f}"),),
                validation=summary(0.5 + gain, 0.5), sealed=None,
            ),
            GATE,
        )  # fmt: skip

    def probe(found: ImproverConfig, seed_n: int, gain: float, rollouts: int, purpose: str,
              round_id: str, producer: ImproverConfig | None, start: str,
              best: str | None) -> None:  # fmt: skip
        add(
            MetaEvaluated(
                kind=found.kind, config=config_id(found), probe_agent="ava",
                seed=seed_n, purpose=purpose,  # type: ignore[arg-type]
                round=round_id, probe_run=f"{round_id}-s{seed_n}",
                probe_round=f"probe-{config_id(found)[7:15]}-s{seed_n}",
                start=start, best=best, gain=gain, rollouts=rollouts,
                improver_config=config_id(producer) if producer else None,
            )
        )  # fmt: skip

    add(
        RunStarted(
            run_id=RUN, workspace="tau-town", profile="fixture", seed=0, departments=DEPARTMENTS,
            agents=AGENTS, layout=default_layout(tuple(d.id for d in DEPARTMENTS)),
        )
    )  # fmt: skip
    register_context(SEED_CONTEXT)
    add(ArtefactPromoted(agent="ava", layer="context", artefact=context_id(SEED_CONTEXT),
                         previous=None, gate=None, reason=SEED_REASON))  # fmt: skip
    for found in (GEPA, REFLECTION, META):
        seed(found)

    # A context round under the seed gepa config: A promoted by a person.
    propose_context(CONTEXT_A, SEED_CONTEXT, "gepa", "context-1", GEPA)
    evaluate(SEED_CONTEXT, 0.25, 4, "context-1", GEPA)
    evaluate(CONTEXT_A, 0.5, 4, "context-1", GEPA)
    decided = gate_context(CONTEXT_A, SEED_CONTEXT, 0.25)
    add(ArtefactPromoted(agent="ava", layer="context", artefact=context_id(CONTEXT_A),
                         previous=context_id(SEED_CONTEXT), gate=decided, reason="approved"),
        PERSON)  # fmt: skip

    # A lessons round under the seed reflection config: rejected at the gate.
    lessons = lessons_context().model_copy(update={"instructions": CONTEXT_A.instructions})
    propose_context(lessons, CONTEXT_A, "reflection", "lessons-1", REFLECTION)
    gate_context(lessons, CONTEXT_A, 0.0)

    # The meta round over the gepa config, under the seed meta config.
    meta_round = "meta-20261009-010000"
    for found in (G1, G2):
        register_config(found)
    start = config_id(GEPA)
    for found, gains, rollouts in (
        (GEPA, (0.0, 0.0), (10, 11)),
        (G1, (0.25, 0.0), (12, 10)),
        (G2, (0.25, 0.25), (8, 8)),
    ):
        for seed_n, gain, spent in zip((0, 1), gains, rollouts, strict=True):
            best = None if gain == 0 else context_id(CONTEXT_B)
            probe(found, seed_n, gain, spent, "search", meta_round, META, start, best)
    for found, parent in ((G1, GEPA), (G2, G1)):
        add(
            CandidateProposed(
                agent="gepa", layer="improver", candidate=config_id(found),
                parent=config_id(parent), improver="meta", round=meta_round,
                improver_config=config_id(META),
            ),
            Actor(kind="learner", id="meta"),
        )  # fmt: skip

    # The meta gate on G2, on the fresh seeds 2 and 3; a person promotes it.
    gate_label = "metagate-20261009-020000"
    pairs: list[SeedPair] = []
    for seed_n, held, tried in ((2, (0.0, 10), (0.25, 8)), (3, (0.25, 10), (0.25, 8))):
        probe(GEPA, seed_n, held[0], held[1], "gate", gate_label, None, start, None)
        probe(G2, seed_n, tried[0], tried[1], "gate", gate_label, None, start, None)
        pairs.append(SeedPair(seed=seed_n, candidate_gain=tried[0], candidate_rollouts=tried[1],
                              incumbent_gain=held[0], incumbent_rollouts=held[1]))  # fmt: skip
    evidence = meta_evidence(pairs, POLICY.confidence)
    decision = decide_improver(POLICY, evidence, ())
    decided = add(
        GateDecided(
            agent="gepa", layer="improver", candidate=config_id(G2),
            incumbent=config_id(GEPA), outcome=decision.outcome, mode="supervised",
            reasons=decision.reasons, validation=None, sealed=None, meta=evidence,
        ),
        GATE,
    )  # fmt: skip
    add(ArtefactPromoted(agent="gepa", layer="improver", artefact=config_id(G2),
                         previous=config_id(GEPA), gate=decided, reason="approved"),
        PERSON)  # fmt: skip

    # A context round under G2: B proposed, not yet gated.
    propose_context(CONTEXT_B, CONTEXT_A, "gepa", "context-2", G2)
    evaluate(CONTEXT_A, 0.5, 2, "context-2", G2)
    evaluate(CONTEXT_B, 0.5, 2, "context-2", G2)

    # Level 3: the meta config searched by the same code path; M1 proposed.
    level_three = "meta-20261009-030000"
    register_config(M1)
    for found, gains in ((META, (0.0, 1.25)), (M1, (3.125, 3.125))):
        for seed_n, gain in zip((0, 1), gains, strict=True):
            probe(found, seed_n, gain, 40, "search", level_three, META, config_id(META),
                  None)  # fmt: skip
    add(
        CandidateProposed(
            agent="meta", layer="improver", candidate=config_id(M1),
            parent=config_id(META), improver="meta", round=level_three,
            improver_config=config_id(META),
        ),
        Actor(kind="learner", id="meta"),
    )  # fmt: skip

    problems = check(log)
    assert not problems, problems
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    assert decision.outcome == "promote"
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "events.jsonl").write_text(text, encoding="utf-8")
    ARTEFACTS.mkdir(exist_ok=True)
    for found in (GEPA, REFLECTION, META, G1, G2, M1):
        stored = {"kind": IMPROVER_CONFIG_KIND, "level": level_of(found),
                  "content": content_of(found)}  # fmt: skip
        name = config_id(found).removeprefix("sha256:") + ".json"
        (ARTEFACTS / name).write_text(canonical_json(stored), encoding="utf-8")
    for context in (SEED_CONTEXT, CONTEXT_A, CONTEXT_B, lessons):
        stored = {"kind": "context", "level": 0, "content": context_content(context)}
        name = context_id(context).removeprefix("sha256:") + ".json"
        (ARTEFACTS / name).write_text(canonical_json(stored), encoding="utf-8")
    print(f"wrote {len(log)} events and 10 artefacts to {OUT.name}")


if __name__ == "__main__":
    main()
