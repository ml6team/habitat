"""Generate the Phase 9 views' fixture run: every layer on `main` (notes 039, 055, 056, 058).

A workspace run, as the control plane records it, over several hours:

- Ava (owned model) is seeded on context, harness and model; a GEPA round promotes context A;
  two hours later a harness round promotes profile h02, which a person approves; five hours
  later a model round's adapter is held for a person (the model gate is strict);
- Cleo is seeded on context; a candidate is promoted, then rolled back; a harness candidate
  is rejected by the gate and a context candidate is declined by a person;
- retail adopts an environment variant after a search round;
- graded episodes with archives and usage between the promotions, so the frontier moves; a
  case on the floor handed off to the review desk; and one episode whose customer was a
  visitor, for principle 3's calibration.

Harness and model artefacts carry synthetic content (their real values arrive with Phases 5
and 6); every person, order and line is fictional.

    uv run --project packages/habitat-core python web/tests/fixtures/make_layers_run.py
"""

import shutil
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from habitat_core.artefacts import artifact_id
from habitat_core.canonical import canonical_json
from habitat_core.context import AgentContext, context_content, context_id
from habitat_core.environment import EnvVariant, variant_content, variant_id
from habitat_core.episodes import EpisodeArchive, archive_digest, archive_json
from habitat_core.events import (
    SEED_REASON,
    Actor,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
    CaseHandedOff,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    GateDecided,
    Layer,
    Log,
    Payload,
    PromotionDeclined,
    RolledBack,
    RunStarted,
    TaskQueued,
    TaskScore,
    append,
)
from habitat_core.gate import PairedSummary, Reason
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.town import default_layout
from make_desk_run import AGENTS, DEPARTMENTS, GRADER, T0, Episode, play, summary
from make_registry_run import HARNESS, A, SEED, a_on_7, archive, arm, seed_on_7, sealed

HERE = Path(__file__).resolve().parent
OUT = HERE / "layers-run"
ARTEFACTS = HERE / "artefacts"
RUN = "layers-fixture"
CONTROL = Actor(kind="system", id="control")
GATE = Actor(kind="system", id="gate")
GEPA = Actor(kind="learner", id="gepa")
TUNER = Actor(kind="learner", id="optimize_anything")
TRAINER = Actor(kind="learner", id="sft")
SEARCH = Actor(kind="learner", id="abmcts")
PERSON = Actor(kind="human", id="operator")

CLEO_SEED = SEED.model_copy(update={"agent": "cleo"})
CLEO_C = CLEO_SEED.model_copy(
    update={
        "instructions": {
            **CLEO_SEED.instructions,
            "resolve": CLEO_SEED.instructions["resolve"] + "\nAlways confirm the order id first.",
        }
    }
)
CLEO_D = CLEO_SEED.model_copy(
    update={
        "instructions": {
            **CLEO_SEED.instructions,
            "resolve": CLEO_SEED.instructions["resolve"] + "\nNever quote prices.",
        }
    }
)


def synthetic(kind: str, owner: str, n: int) -> str:
    """A content-addressed id for a synthetic harness profile or model route."""
    return artifact_id(kind, 0, canonical_json({"owner": owner, "version": n}))


H1, H2 = synthetic("harness", "ava", 1), synthetic("harness", "ava", 2)
M1, M2 = synthetic("model", "ava", 1), synthetic("model", "ava", 2)
CLEO_H1, CLEO_H2 = synthetic("harness", "cleo", 1), synthetic("harness", "cleo", 2)
VARIANT = EnvVariant(department="retail", task_id="7", rules="# a flaky lookup, once\n")


def paired(gain: float) -> PairedSummary:
    """Validation pairs: three tasks, one repeat, six episodes per arm."""
    return PairedSummary(
        n=3, repeats=1, confidence=0.95, candidate=arm(0.5 + gain, 0.1, 5200, 6),
        incumbent=arm(0.5, 0.1, 5200, 6), diff=gain, low=gain - 0.2, high=min(gain + 0.2, 1),
        excluded=0,
    )  # fmt: skip


def main() -> None:  # noqa: PLR0915 (one story, told in order)
    log: Log = ()
    clock = T0
    archives: list[EpisodeArchive] = []

    def add(payload: Payload, actor: Actor = CONTROL, minutes: float = 0.5) -> int:
        nonlocal log, clock
        clock = clock + timedelta(minutes=minutes)
        log = append(log, run=RUN, at=clock, actor=actor, payload=payload)
        return log[-1].seq

    def register(artefact: str, kind: str, parents: tuple[str, ...] = ()) -> None:
        add(ArtefactRegistered(artefact_id=artefact, kind=kind, level=0, parents=parents))

    def seed(agent: str, layer: Layer, artefact: str) -> None:
        add(
            ArtefactPromoted(
                agent=agent, layer=layer, artefact=artefact, previous=None, gate=None,
                reason=SEED_REASON,
            )
        )  # fmt: skip

    def episode(
        found: Episode,
        context: AgentContext,
        *,
        split: str = "validation",
        case: str | None = None,
        visit: str | None = None,
        handoff: bool = False,
        tokens: tuple[int, int] = (5200, 180),
    ) -> None:
        built = archive(found)
        used = summary(found, play(found), tokens).model_copy(update={"harness": HARNESS})
        built = built.model_copy(update={"summary": used})
        if visit is not None:
            built = built.model_copy(
                update={"record": built.record.model_copy(update={"counterpart": "human"})}
            )
        archives.append(built)
        grade = built.grade
        add(TaskQueued(department=found.department, task_id=found.task_id, case=case, visit=visit))
        add(
            EpisodeStarted(
                agent=found.agent, department=found.department, task_id=found.task_id,
                split=split, seed=found.seed, context=context_id(context),  # type: ignore[arg-type]
                case=case, visit=visit,
            ),
            minutes=1,
        )  # fmt: skip
        add(
            EpisodeGraded(
                episode_id=found.episode_id, agent=found.agent, department=found.department,
                task_id=found.task_id, outcome=grade.outcome, basis=grade.basis,
                checks=grade.verdict.checks if grade.verdict else (), reported=(),
                termination=built.record.termination, governed=False,
                trajectory=archive_digest(built), case=case,
            ),
            GRADER,
            minutes=4,
        )  # fmt: skip
        if handoff:
            add(
                CaseHandedOff(
                    agent=found.agent, department=found.department, task_id=found.task_id,
                    case=case, episode_id=found.episode_id,
                )
            )  # fmt: skip
        add(
            EpisodeCompleted(
                agent=found.agent, department=found.department, task_id=found.task_id,
                passed=grade.outcome == "pass", reward_basis=grade.basis, case=case,
            )
        )  # fmt: skip

    def decision(
        agent: str,
        layer: Layer,
        candidate: str,
        incumbent: str,
        outcome: str,
        mode: str,
        gain: float,
        *,
        with_sealed: bool = False,
    ) -> int:
        evidence = sealed(0.45 + gain, 0.45, gain - 0.1, gain + 0.1, (0.08, 0.1))
        return add(
            GateDecided(
                agent=agent, layer=layer, candidate=candidate, incumbent=incumbent,
                outcome=outcome, mode=mode,  # type: ignore[arg-type]
                reasons=(Reason(rule="validation", verdict="pass" if gain > 0 else "reject",
                                text=f"validation: {gain:+.3f}"),),
                validation=paired(gain),
                sealed=evidence if with_sealed else None,
            ),
            GATE,
        )  # fmt: skip

    def evaluated(agent: str, layer: Layer, candidate: str, verified: float, round_id: str) -> None:
        add(
            CandidateEvaluated(
                agent=agent, layer=layer, candidate=candidate, split="validation",
                tasks=(TaskScore(department="retail", task_id="7", proxy=verified,
                                 verified=verified, episodes=3),),
                proxy=verified, verified=verified, episodes=12, round=round_id,
            ),
            GEPA,
            minutes=6,
        )  # fmt: skip

    add(
        RunStarted(
            run_id=RUN, workspace="tau-town", profile="fixture", seed=0,
            departments=DEPARTMENTS, agents=AGENTS,
            layout=default_layout(tuple(d.id for d in DEPARTMENTS)),
        )
    )  # fmt: skip
    # Seeds: Ava on every agent layer (she owns her model), Cleo on context.
    register(context_id(SEED), "context")
    register(H1, "harness")
    register(M1, "model")
    register(context_id(CLEO_SEED), "context")
    seed("ava", "context", context_id(SEED))
    seed("ava", "harness", H1)
    seed("ava", "model", M1)
    seed("cleo", "context", context_id(CLEO_SEED))

    # Work under the seeds.
    episode(seed_on_7(), SEED, tokens=(6100, 240))
    episode(
        replace(seed_on_7(), episode_id="ep-r7-cleo", agent="cleo"), CLEO_SEED, tokens=(4300, 160)
    )

    # Ava's context round: GEPA proposes A; the autonomous gate promotes it.
    register(context_id(A), "context", (context_id(SEED),))
    add(
        CandidateProposed(
            agent="ava", layer="context", candidate=context_id(A), parent=context_id(SEED),
            improver="gepa", round="context-r1",
        ),
        GEPA,
    )  # fmt: skip
    evaluated("ava", "context", context_id(A), 0.67, "context-r1")
    gate_a = decision(
        "ava", "context", context_id(A), context_id(SEED), "promote", "autonomous", 0.17,
        with_sealed=True,
    )  # fmt: skip
    add(
        ArtefactPromoted(
            agent="ava", layer="context", artefact=context_id(A), previous=context_id(SEED),
            gate=gate_a, reason="autonomous gate",
        ),
        GATE,
    )  # fmt: skip
    episode(a_on_7(), A, tokens=(5600, 220))

    # Cleo: a candidate promoted by a person, then rolled back.
    register(context_id(CLEO_C), "context", (context_id(CLEO_SEED),))
    add(
        CandidateProposed(
            agent="cleo", layer="context", candidate=context_id(CLEO_C),
            parent=context_id(CLEO_SEED), improver="gepa", round="context-r2",
        ),
        GEPA,
    )  # fmt: skip
    evaluated("cleo", "context", context_id(CLEO_C), 0.5, "context-r2")
    gate_c = decision(
        "cleo", "context", context_id(CLEO_C), context_id(CLEO_SEED), "promote", "supervised", 0.05
    )
    add(
        ArtefactPromoted(
            agent="cleo", layer="context", artefact=context_id(CLEO_C),
            previous=context_id(CLEO_SEED), gate=gate_c, reason="approved",
        ),
        PERSON,
    )  # fmt: skip
    episode(
        replace(a_on_7(), episode_id="ep-r7-cleo-c", agent="cleo"), CLEO_C, tokens=(4800, 200)
    )
    add(
        RolledBack(
            agent="cleo", layer="context", undone=context_id(CLEO_C),
            restored=context_id(CLEO_SEED), reason="handoffs rose on the floor",
        ),
        PERSON,
        minutes=20,
    )  # fmt: skip

    # Two hours later: Ava's harness round; a person approves profile h02.
    register(H2, "harness", (H1,))
    add(
        CandidateProposed(
            agent="ava", layer="harness", candidate=H2, parent=H1, improver="optimize_anything",
            round="harness-r1",
        ),
        TUNER,
        minutes=120,
    )  # fmt: skip
    evaluated("ava", "harness", H2, 0.75, "harness-r1")
    gate_h = decision("ava", "harness", H2, H1, "promote", "supervised", 0.08, with_sealed=True)
    add(
        ArtefactPromoted(
            agent="ava", layer="harness", artefact=H2, previous=H1, gate=gate_h,
            reason="approved",
        ),
        PERSON,
        minutes=15,
    )  # fmt: skip
    episode(replace(a_on_7(), episode_id="ep-r7-a-h02"), A, tokens=(3900, 150))

    # Cleo: the gate rejects a harness candidate; a person declines a context candidate.
    register(CLEO_H1, "harness")
    seed("cleo", "harness", CLEO_H1)
    register(CLEO_H2, "harness", (CLEO_H1,))
    add(
        CandidateProposed(
            agent="cleo", layer="harness", candidate=CLEO_H2, parent=CLEO_H1,
            improver="optimize_anything", round="harness-r2",
        ),
        TUNER,
    )  # fmt: skip
    decision("cleo", "harness", CLEO_H2, CLEO_H1, "reject", "supervised", -0.04)
    register(context_id(CLEO_D), "context", (context_id(CLEO_SEED),))
    add(
        CandidateProposed(
            agent="cleo", layer="context", candidate=context_id(CLEO_D),
            parent=context_id(CLEO_SEED), improver="reflection", round="lessons-1",
        ),
        GEPA,
    )  # fmt: skip
    gate_d = decision(
        "cleo", "context", context_id(CLEO_D), context_id(CLEO_SEED), "promote", "supervised", 0.02
    )
    add(
        PromotionDeclined(
            agent="cleo", layer="context", candidate=context_id(CLEO_D), gate=gate_d,
            reason="the gain is within noise",
        ),
        PERSON,
    )  # fmt: skip

    # Retail's environment: a search round, a solvable variant, adopted by a person.
    register(variant_id(VARIANT), "environment")
    add(
        EnvironmentProposed(
            department="retail", task_id="7", candidate=variant_id(VARIANT), parent=None,
            arm="abmcts", operator="write", round="env-r1",
        ),
        SEARCH,
        minutes=30,
    )  # fmt: skip
    add(
        EnvironmentScored(
            department="retail", task_id="7", candidate=variant_id(VARIANT), round="env-r1",
            solvable=True, rollouts=8, passes=4, learnability=0.25,
        ),
        minutes=40,
    )  # fmt: skip
    add(
        EnvironmentSearched(
            department="retail", round="env-r1", arm="abmcts", seed=0, rollouts=8, designs=3,
            checks=1, curriculum=(variant_id(VARIANT),),
        ),
        SEARCH,
    )  # fmt: skip
    add(
        EnvironmentAdopted(
            department="retail", variants=(variant_id(VARIANT),), previous=(),
            reason="a recoverable tool failure keeps the agents honest",
        ),
        PERSON,
        minutes=10,
    )  # fmt: skip

    # On the floor: a case handed off to the review desk; a visitor plays a customer.
    episode(
        replace(seed_on_7(), episode_id="ep-case-0042", agent="cleo"),
        CLEO_SEED,
        split="train",
        case="case-0042",
        handoff=True,
    )
    episode(
        replace(seed_on_7(), episode_id="ep-visit-1", agent="cleo"),
        CLEO_SEED,
        split="train",
        case="case-0043",
        visit="visit-1",
    )

    # Five hours later: Ava's model round; the strict gate holds the adapter for a person.
    register(M2, "model", (M1,))
    add(
        CandidateProposed(
            agent="ava", layer="model", candidate=M2, parent=M1, improver="sft",
            round="model-r1",
        ),
        TRAINER,
        minutes=300,
    )  # fmt: skip
    evaluated("ava", "model", M2, 0.8, "model-r1")
    decision("ava", "model", M2, M1, "hold", "supervised", 0.06)

    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "trajectories").mkdir(parents=True)
    for built in archives:
        name = archive_digest(built).removeprefix("sha256:") + ".json"
        (OUT / "trajectories" / name).write_text(archive_json(built), encoding="utf-8")
    ARTEFACTS.mkdir(exist_ok=True)
    for context in (SEED, A, CLEO_SEED, CLEO_C, CLEO_D):
        stored = {"kind": "context", "level": 0, "content": context_content(context)}
        name = context_id(context).removeprefix("sha256:") + ".json"
        (ARTEFACTS / name).write_text(canonical_json(stored), encoding="utf-8")
    stored = {"kind": "environment", "level": 0, "content": variant_content(VARIANT)}
    (ARTEFACTS / (variant_id(VARIANT).removeprefix("sha256:") + ".json")).write_text(
        canonical_json(stored), encoding="utf-8"
    )
    (OUT / "events.jsonl").write_text(text, encoding="utf-8")
    print(f"wrote {len(log)} events and {len(archives)} archives to {OUT.name}")


if __name__ == "__main__":
    main()
