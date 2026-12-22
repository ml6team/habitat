"""Generate the stage's fixture runs (design note 145 §2e): a synthetic layer comparison of
one agent and one layer, told the way the log tells it, in four endings.

Each run is a synthetic comparison (`profile: synthetic`, run id `sim-...`, as a comparison
on the synthetic world is named and labelled): registered, the context layer studied by the
lab runner (`ComparisonLayerStarted`) on a few training episodes, some of them failed, a
frozen candidate, then blocks of ten held-out tasks (`ComparisonBlockStarted`, both arms'
episodes graded, `ComparisonBlockPlayed`) until the block's rule, applied by
`habitat_core.comparison.decide_arm`, stops the arm:

- `graduated/`: the candidate graduates; then a sealed measurement, the gate's decision, a
  request to a person and the person's approval. A real gate records these in its own run;
  this fixture holds both runs' events in one log, in order of time (see
  design note 145, "Track D, the stage", "Two logs joined");
- `comparison-only/`: the same graduation without the gate: no sealed measurement and no
  request, the comparison run's own log;
- `futility/`: the candidate is no better and stops for futility;
- `cap/`: neither, inconclusive at the cap.

Every organisation, department, agent, case and line is invented; every verdict is a fixed
fiction, and the run says so: its profile is `synthetic`.
`verification-before.json` and `verification-after.json` are two invented verification maps
for the stage's last beat ("What changed for people").

    uv run --project packages/habitat-core python web/tests/fixtures/make_stage_run.py
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.comparison import Rule, decide_arm
from habitat_core.domain import Check
from habitat_core.events import (
    SEED_REASON,
    Actor,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateFrozen,
    CandidateProposed,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonBlockStarted,
    ComparisonClaimed,
    ComparisonLayerStarted,
    ComparisonRegistered,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentStarted,
    GateDecided,
    Log,
    Payload,
    PersonRequested,
    RunStarted,
    SealedMeasurementEnded,
    SealedMeasurementStarted,
    TaskQueued,
    append,
)
from habitat_core.gate import (
    Evidence,
    GatePolicy,
    GatingRun,
    decide,
    sealed_evidence,
    validation_evidence,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.lab_types import LabConfig, SpendTotal
from habitat_core.people import Approve, PeopleRouting, answer_request, due_requests
from habitat_core.problems import Problem
from habitat_core.study_types import ComparisonClaim, ComparisonPair
from habitat_core.town import office_floor
from habitat_core.verification_types import TierShare, VerificationMap, VerificationRow

HERE = Path(__file__).resolve().parent
OUT = HERE / "stage-run"
EXPERIMENT = "stage-fixture"
T0 = datetime(2026, 11, 2, 21, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
COMPARISON = Actor(kind="system", id="comparison")
GATE = Actor(kind="system", id="gate")
GRADER = Actor(kind="grader", id="grader")
LEARNER = Actor(kind="learner", id="gepa")
PERSON = Actor(kind="human", id="operator")
AGENT = "mira"
DEPARTMENT = "accounts"
DEPARTMENTS = (
    DepartmentRef(id="accounts", name="Accounts", domain="synthetic"),
    DepartmentRef(id="service", name="Service desk", domain="synthetic"),
    DepartmentRef(id="sales", name="Sales", domain="synthetic"),
    DepartmentRef(id="operations", name="Operations", domain="synthetic"),
)
AGENTS = (
    AgentRef(id="mira", name="Mira", badges=("accounts",)),
    AgentRef(id="ola", name="Ola", badges=("service",)),
    AgentRef(id="ines", name="Ines", badges=("sales",)),
    AgentRef(id="tom", name="Tom", badges=("operations",)),
)
BLOCK = 10
CAP = 50
RULE = Rule(threshold=0.99, block=BLOCK, cap=CAP, futility=0.1, seed=7, samples=200)
DISCORDANCE = 0.28
ROUTING = PeopleRouting.model_validate({"version": 0, "routes": {"gate": {"simulated": False}}})
SEED_CONTEXT = "sha256:" + sha256_hex("stage:context:mira:seed")
CANDIDATE_CONTEXT = "sha256:" + sha256_hex("stage:context:mira:candidate")
NOTE = "Match each invoice to its purchase order before approving the payment."

Ending = Literal["graduated", "comparison-only", "futility", "cap"]

# Per block, the (candidate passed, condition passed) pattern of its ten tasks: wins, losses
# and ties in a fixed order, so the rule's decision is the ending's.
PATTERNS: dict[str, tuple[tuple[bool, bool], ...]] = {
    "better": (
        (True, False),
        (True, True),
        (True, False),
        (False, False),
        (True, True),
        (True, False),
        (False, True),
        (True, True),
        (True, False),
        (False, False),
    ),
    "worse": (
        (False, True),
        (True, True),
        (False, False),
        (False, True),
        (True, False),
        (True, True),
        (False, True),
        (False, False),
        (True, True),
        (False, False),
    ),
    "close": (
        (True, False),
        (True, True),
        (False, True),
        (False, False),
        (True, False),
        (True, True),
        (False, False),
        (True, True),
        (False, False),
        (True, False),
    ),
}
PATTERN_OF: dict[str, str] = {
    "graduated": "better",
    "comparison-only": "better",
    "futility": "worse",
    "cap": "close",
}


class Writer:
    """Appends events at times that move forward by the seconds given."""

    def __init__(self, run: str) -> None:
        self.run = run
        self.log: Log = ()
        self.at = T0

    def add(self, payload: Payload, actor: Actor = CONTROL, seconds: float = 1.0) -> int:
        self.at = self.at + timedelta(seconds=seconds)
        self.log = append(self.log, run=self.run, at=self.at, actor=actor, payload=payload)
        return self.log[-1].seq


def episode(
    w: Writer,
    episode_id: str,
    task: str,
    passed: bool,
    *,
    split: Literal["train", "evaluation"],
    context: str,
    failed: Check | None = None,
) -> None:
    """One graded episode of the learning agent: queued, started, graded, completed."""
    case = f"case-{episode_id.rsplit('-', 2)[-2]}-{episode_id.rsplit('-', 1)[-1]}"
    w.add(TaskQueued(department=DEPARTMENT, task_id=task, case=case), CONTROL, 5.0)
    w.add(
        EpisodeStarted(
            agent=AGENT, department=DEPARTMENT, task_id=task, split=split, seed=0,
            context=context, case=case, episode_id=episode_id,
        ),
        CONTROL, 15.0,
    )  # fmt: skip
    checks = () if passed or failed is None else (failed,)
    w.add(
        EpisodeGraded(
            episode_id=episode_id, agent=AGENT, department=DEPARTMENT, task_id=task,
            outcome="pass" if passed else "fail", basis=("DB",), checks=checks, reported=(),
            termination="agent_closed", governed=True,
            trajectory="sha256:" + sha256_hex(episode_id), case=case,
        ),
        GRADER, 50.0,
    )  # fmt: skip
    w.add(
        EpisodeCompleted(
            agent=AGENT, department=DEPARTMENT, task_id=task, passed=passed,
            reward_basis=("DB",), case=case, episode_id=episode_id, seconds=70.0,
        ),
        CONTROL, 1.0,
    )  # fmt: skip


def registration(run: str) -> dict[str, object]:
    """The parts of a registration the stage reads (note 105's `Registration` holds more): the
    spec's agent, department and layer, the rule and the draw's blocks."""
    return {
        "experiment": EXPERIMENT,
        "seed": 0,
        "spec": {
            "name": EXPERIMENT,
            "agent": AGENT,
            "department": DEPARTMENT,
            "layers": {"prompt": {"minibatch": 3}},
            "statistics": {"block": BLOCK, "cap": CAP, "futility": RULE.futility},
        },
        "rule": {
            "family": ["prompt"],
            "primary": "prompt",
            "threshold": RULE.threshold,
            "block": BLOCK,
            "cap": CAP,
            "futility": RULE.futility,
            "discordance": DISCORDANCE,
        },
        "draw": {
            "pool": "synthetic",
            "blocks": [
                [f"{5000 + b * BLOCK + t}" for t in range(BLOCK)] for b in range(CAP // BLOCK)
            ],
        },
        "condition": {"run": run, "tasks": CAP},
    }


def gate_evidence() -> tuple[Evidence, GatePolicy]:
    """Sealed and validation evidence for the graduated candidate, both arms on 12 tasks."""
    policy = GatePolicy.model_validate({"version": 1, "sealed": {"repeats": 2}})

    def runs(arm: str, passes: int) -> list[GatingRun]:
        return [
            GatingRun(
                department=DEPARTMENT, task_id=str(task),
                arm=arm,  # type: ignore[arg-type]
                outcome="pass" if task < passes else "fail", tokens=6000,
                input_tokens=4800, cached_input_tokens=1500, output_tokens=1200, seconds=60.0,
                handoff_warranted=False, handed_off=False, termination="agent_closed",
                completion=0.8 if task < passes else 0.4,
            )
            for task in range(16)
            for _ in range(2)
        ]  # fmt: skip

    validation = validation_evidence([*runs("candidate", 11), *runs("incumbent", 6)], policy)
    sealed = sealed_evidence([*runs("candidate", 11), *runs("incumbent", 6)], policy, None)
    return Evidence(validation=validation, sealed=sealed), policy


def the_gate(w: Writer) -> None:
    """The graduated candidate under seal, at the gate, and a person's approval."""
    w.add(SealedMeasurementStarted(agent=AGENT, purpose="promotion", departments=(DEPARTMENT,)),
          GATE, 600.0)  # fmt: skip
    w.add(SealedMeasurementEnded(agent=AGENT, outcome="measured"), GATE, 1500.0)
    w.add(ArtefactRegistered(artefact_id=CANDIDATE_CONTEXT, kind="context", level=0,
                             parents=(SEED_CONTEXT,)))  # fmt: skip
    w.add(CandidateProposed(agent=AGENT, layer="context", candidate=CANDIDATE_CONTEXT,
                            parent=SEED_CONTEXT, improver="gepa", round="r1"), LEARNER)  # fmt: skip
    evidence, policy = gate_evidence()
    decision = decide(policy, evidence, ())
    assert decision.outcome == "promote", decision.reasons
    w.add(
        GateDecided(
            agent=AGENT, layer="context", candidate=CANDIDATE_CONTEXT, incumbent=SEED_CONTEXT,
            outcome=decision.outcome, mode="supervised", reasons=decision.reasons,
            validation=evidence.validation, sealed=evidence.sealed,
        ),
        GATE, 5.0,
    )  # fmt: skip
    for payload in due_requests(w.log, ROUTING):
        w.add(payload, CONTROL, 0.5)
    request = next(e.seq for e in reversed(w.log) if isinstance(e.payload, PersonRequested))
    answer = answer_request(w.log, request, Approve(reason="Holds on the sealed set."), "human")
    assert not isinstance(answer, Problem), answer
    w.add(answer, PERSON, 2400.0)
    assert isinstance(w.log[-1].payload, ArtefactPromoted)


def story(ending: Ending) -> Log:
    run = f"sim-{EXPERIMENT}-{ending}-comparison-s0"
    w = Writer(run)
    w.add(
        RunStarted(
            run_id=run, workspace="stage-fixture", profile="synthetic", seed=0,
            departments=DEPARTMENTS, agents=AGENTS,
            layout=office_floor(tuple((d.id, 3) for d in DEPARTMENTS)),
        )
    )  # fmt: skip
    w.add(ArtefactRegistered(artefact_id=SEED_CONTEXT, kind="context", level=0, parents=()))
    w.add(ArtefactPromoted(agent=AGENT, layer="context", artefact=SEED_CONTEXT, previous=None,
                           gate=None, reason=SEED_REASON))  # fmt: skip
    found = registration(run)
    w.add(ExperimentStarted(experiment=EXPERIMENT, arm="comparison", seed=0, spec="sha256:" +
                            sha256_hex("stage:spec"), overrides={}), COMPARISON)  # fmt: skip
    w.add(
        ComparisonRegistered(
            experiment=EXPERIMENT, seed=0, registration=found,  # type: ignore[arg-type]
            digest="sha256:" + sha256_hex(canonical_json(found)),
        ),
        COMPARISON,
    )  # fmt: skip

    # The lab runner studies Mira's context on training tasks, some of them failed.
    w.add(ComparisonLayerStarted(layer="prompt", agent=AGENT, department=DEPARTMENT,
                                 lab_runner="lab_runner"), COMPARISON, 30.0)  # fmt: skip
    mismatch = Check(
        name="payment_matches_order",
        passed=False,
        detail="Paid an invoice whose total differs from its purchase order.",
    )
    for n, passed in enumerate((True, False, False, True, False, True)):
        episode(w, f"{run}-train-{n}", f"{4100 + n}", passed, split="train", context=SEED_CONTEXT,
                failed=mismatch)  # fmt: skip
    w.add(
        CandidateFrozen(
            layer="prompt", candidate=LabConfig(context=CANDIDATE_CONTEXT), spend=SpendTotal(),
            round="r1", note=NOTE,
        ),
        LEARNER, 900.0,
    )  # fmt: skip

    # Blocks of ten held-out tasks, both versions on each, until the rule stops the arm.
    pattern = PATTERNS[PATTERN_OF[ending]]
    wins = losses = tasks = 0
    blocks = CAP // BLOCK
    for block in range(blocks):
        w.add(ComparisonBlockStarted(block=block, blocks=blocks, tasks=BLOCK, layers=("prompt",)),
              COMPARISON, 30.0)  # fmt: skip
        pairs: list[ComparisonPair] = []
        for t, (candidate, condition) in enumerate(pattern):
            task = f"{5000 + block * BLOCK + t}"
            new = f"{run}-b{block}-{task}-new"
            old = f"{run}-b{block}-{task}-old"
            episode(w, new, task, candidate, split="evaluation", context=CANDIDATE_CONTEXT,
                    failed=mismatch)  # fmt: skip
            episode(w, old, task, condition, split="evaluation", context=SEED_CONTEXT,
                    failed=mismatch)  # fmt: skip
            pairs.append(
                ComparisonPair(
                    layer="prompt", department=DEPARTMENT, task_id=task, candidate_episode=new,
                    candidate_passed=candidate, condition_episode=old, condition_passed=condition,
                )
            )  # fmt: skip
        w.add(ComparisonBlockPlayed(block=block, pairs=tuple(pairs), spend=SpendTotal()),
              COMPARISON, 5.0)  # fmt: skip
        wins += sum(p.candidate_passed and not p.condition_passed for p in pairs)
        losses += sum(p.condition_passed and not p.candidate_passed for p in pairs)
        tasks += len(pairs)
        decided = decide_arm(RULE, wins, losses, tasks, discordance=DISCORDANCE)
        if decided.outcome == "continue":
            continue
        decision = {"graduate": "graduated", "futile": "futile", "inconclusive": "inconclusive"}[
            decided.outcome
        ]
        w.add(
            ComparisonArmStopped(
                layer="prompt", block=block,
                decision=decision,  # type: ignore[arg-type]
                tasks=tasks, wins=wins, losses=losses, p_better=decided.p_better,
                futility=decided.predictive,
            ),
            COMPARISON, 1.0,
        )  # fmt: skip
        break
    stopped = w.log[-1].payload
    assert isinstance(stopped, ComparisonArmStopped), f"{ending}: the rule never stopped"
    expected = {"graduated": "graduated", "comparison-only": "graduated", "futility": "futile",
                "cap": "inconclusive"}[ending]  # fmt: skip
    assert stopped.decision == expected, (ending, stopped)
    w.add(
        ComparisonClaimed(
            claims=(
                ComparisonClaim(
                    layer="prompt", kind="gain" if expected == "graduated" else "none",
                    decision=stopped.decision, tasks=tasks, wins=wins, losses=losses,
                ),
            )
        ),
        COMPARISON, 2.0,
    )  # fmt: skip
    if ending == "graduated":
        the_gate(w)
    return w.log


def verification_maps() -> tuple[VerificationMap, VerificationMap]:
    """Two invented maps of one experiment: after learning, the payment's check moves from a
    person to a programmatic check; the lookup and the reply keep theirs."""

    def row(kind: str, tool: str | None, title: str | None, recommendation: str) -> VerificationRow:
        return VerificationRow.model_validate(
            {
                "department": DEPARTMENT, "kind": kind, "tool": tool, "title": title,
                "risk": "reversible", "tolerance": 0.1, "decisions": 40, "failures": 2,
                "failure_upper": 0.15,
                "tiers": [TierShare(tier="judge", measured=False).model_dump(mode="json")],
                "recommendation": recommendation,
            }
        )  # fmt: skip

    def made(run: str, payment: str) -> VerificationMap:
        return VerificationMap(
            run=run, experiment=EXPERIMENT, confidence=0.95, episodes=40,
            policy_digest="sha256:" + sha256_hex("stage:policy"),
            episodes_digest="sha256:" + sha256_hex(f"stage:episodes:{run}"), synthetic=True,
            rows=(
                row("read", "find_order", "Find a purchase order", "none"),
                row("reversible_write", "approve_payment", "Approve a payment", payment),
                row("final_reply", None, None, "judge"),
            ),
        )  # fmt: skip

    return (
        made(f"sim-{EXPERIMENT}-baseline", "person"),
        made(f"sim-{EXPERIMENT}-graduated-comparison-s0", "programmatic"),
    )


def main() -> None:
    endings: tuple[Ending, ...] = ("graduated", "comparison-only", "futility", "cap")
    for ending in endings:
        log = story(ending)
        text = export_jsonl(log)
        loaded = load(text)
        assert isinstance(loaded, Loaded), loaded
        out = OUT / ending
        out.mkdir(parents=True, exist_ok=True)
        (out / "events.jsonl").write_text(text, encoding="utf-8")
        print(f"wrote {out}: {len(log)} events")
    before, after = verification_maps()
    for name, found in (("before", before), ("after", after)):
        (OUT / f"verification-{name}.json").write_text(
            json.dumps(found.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
