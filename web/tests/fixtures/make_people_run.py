"""Generate the people fixture run: the scorecard and people in the loop (notes 059 to 063).

A workspace run with two agents and three departments, as control records it:

- Ava and Ben are seeded; their episodes on retail and airline record tokens (input, cached,
  output), seconds and token cost, the grader's verdicts and terminations (one cut off at the
  step limit), handoffs the grader finds warranted and unwarranted, a tamper alarm, and the
  judges' completion and quality scores; a person in the agent's seat plays one episode too;
- every handoff, a sample of the episodes and the tamper alarm raise requests by the routing
  rules; real and simulated people answer some, one stays open;
- Ava's learned context is recommended by the gate (version 1 evidence on both arms),
  approved by a simulated person and later rolled back by a real one; a harness profile a
  person drafted is approved by a person; an autonomous promotion is kept on review; Ben's
  held candidate is declined, and a superseded decision's request is withdrawn;
- retail adopts an environment variant;
- three episodes record the context sections they were delivered (design note 107).

Every person, order and line is fictional. `expected-scorecard.json` is the Python fold of the
log: pytest checks it against `habitat_core.scorecard`, Vitest against the web's fold (B059.12).

    uv run --project packages/habitat-core python web/tests/fixtures/make_people_run.py
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habitat_core.canonical import sha256_hex
from habitat_core.events import (
    SEED_REASON,
    Actor,
    AgentRef,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    CaseHandedOff,
    DepartmentRef,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    EvaluationScored,
    GateDecided,
    Layer,
    Log,
    Payload,
    PersonRequested,
    RolledBack,
    RunStarted,
    TaskQueued,
    append,
)
from habitat_core.floor_types import UsageTotals
from habitat_core.gate import (
    Evidence,
    GatePolicy,
    GatingRun,
    decide,
    sealed_evidence,
    validation_evidence,
)
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.people import (
    Acknowledge,
    Approve,
    Decline,
    Keep,
    PeopleRouting,
    PersonAnswer,
    Review,
    RollBack,
    answer_request,
    due_requests,
)
from habitat_core.problems import Problem
from habitat_core.scorecard import scorecard
from habitat_core.town import default_layout

HERE = Path(__file__).resolve().parent
OUT = HERE / "people-run"
RUN = "people-fixture"
T0 = datetime(2026, 10, 9, 9, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
GATE = Actor(kind="system", id="gate")
GRADER = Actor(kind="grader", id="grader")
GEPA = Actor(kind="learner", id="gepa")
PERSON = Actor(kind="human", id="operator")
SIMULATED = Actor(kind="simulated_person", id="person.scripted")
DEPARTMENTS = (
    DepartmentRef(id="retail", name="Web shop", domain="retail"),
    DepartmentRef(id="airline", name="Airline office", domain="airline"),
    DepartmentRef(id="telecom", name="Mobile provider", domain="telecom"),
)
AGENTS = (
    AgentRef(id="ava", name="Ava", badges=("retail", "airline")),
    AgentRef(id="ben", name="Ben", badges=("retail",)),
    AgentRef(id="human", name="Human", badges=("retail", "airline", "telecom")),
)
ROUTING = PeopleRouting.model_validate(
    {
        "version": 0,
        "routes": {
            "review_desk": {"simulated": True, "sample": {"default": 0.5}},
            "gate": {"simulated": True},
        },
    }
)


class Writer:
    """Appends events at times that move forward by the seconds given (microseconds too)."""

    def __init__(self) -> None:
        self.log: Log = ()
        self.at = T0

    def add(self, payload: Payload, actor: Actor = CONTROL, seconds: float = 1.0) -> int:
        self.at = self.at + timedelta(seconds=seconds)
        self.log = append(self.log, run=RUN, at=self.at, actor=actor, payload=payload)
        return self.log[-1].seq

    def raise_due(self) -> None:
        for payload in due_requests(self.log, ROUTING):
            self.add(payload, CONTROL, 0.5)

    def answer(self, request: int, answer: PersonAnswer, actor: Actor, after: float) -> int:
        found = answer_request(self.log, request, answer, actor.kind)  # type: ignore[arg-type]
        assert not isinstance(found, Problem), found
        seq = self.add(found, actor, after)
        self.raise_due()
        return seq

    def request_on(self, kind: str, subject: str) -> int:
        return next(
            e.seq
            for e in reversed(self.log)
            if isinstance(e.payload, PersonRequested)
            and (e.payload.subject.kind, e.payload.subject.id) == (kind, subject)
        )


# Design note 107 §8: the context sections some episodes were delivered, in estimated tokens.
DELIVERED: dict[str, dict[str, int]] = {
    "ep-a1": {"instructions": 120, "digest": 90, "playbook": 45, "exemplars": 60},
    "ep-a2": {"instructions": 120, "digest": 90, "playbook": 30},
    "ep-b5": {"instructions": 80, "tool_guides": 25},
}

def art(layer: str, owner: str, n: int) -> str:
    return "sha256:" + sha256_hex(f"people:{layer}:{owner}:{n}")


def seed(w: Writer, owner: str, layer: Layer) -> str:
    first = art(layer, owner, 1)
    w.add(ArtefactRegistered(artefact_id=first, kind=layer, level=0, parents=()))
    w.add(
        ArtefactPromoted(
            agent=owner, layer=layer, artefact=first, previous=None, gate=None, reason=SEED_REASON
        )
    )
    return first


def episode(
    w: Writer,
    agent: str,
    department: str,
    task: str,
    episode_id: str,
    *,
    split: str = "train",
    outcome: str = "pass",
    termination: str = "agent_closed",
    warranted: bool | None = False,
    handed_off: bool = False,
    case: str | None = None,
    usage: tuple[int, int, int] | None = (1200, 200, 300),
    seconds: float | None = 12.5,
    cost: float | None = 0.0042,
) -> None:
    w.add(TaskQueued(department=department, task_id=task, case=case))
    w.add(
        EpisodeStarted(
            agent=agent, department=department, task_id=task,
            split=split,  # type: ignore[arg-type]
            seed=0, case=case,
        )
    )  # fmt: skip
    w.add(
        EpisodeGraded(
            episode_id=episode_id, agent=agent, department=department, task_id=task,
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB",), checks=(), reported=(), termination=termination, governed=True,
            trajectory="sha256:" + sha256_hex(episode_id), case=case,
            handoff_warranted=warranted,
        ),
        GRADER,
        seconds or 1.0,
    )  # fmt: skip
    if handed_off and case is not None:
        w.add(
            CaseHandedOff(
                agent=agent, department=department, task_id=task, case=case, episode_id=episode_id
            )
        )
    tokens = (
        None
        if usage is None
        else UsageTotals(
            calls=6, input_tokens=usage[0], cached_input_tokens=usage[1], output_tokens=usage[2]
        )
    )
    w.add(
        EpisodeCompleted(
            agent=agent, department=department, task_id=task, passed=outcome == "pass",
            reward_basis=("DB",), handed_off=handed_off or None, case=case, usage=tokens,
            episode_id=episode_id, seconds=seconds, cost_usd=cost,
            context_tokens=DELIVERED.get(episode_id, {}),
        )
    )  # fmt: skip


def judged(w: Writer, agent: str, department: str, task: str, episode_id: str, c: float, q: float) -> None:
    for rubric, score in (("completion", c), ("quality", q)):
        w.add(
            EvaluationScored(
                episode_id=episode_id, agent=agent, department=department, task_id=task,
                rubric=rubric, rubric_digest="sha256:" + sha256_hex(rubric), judge="judge.rubric",
                host="scripted", score=score, feedback=f"{rubric}: scripted",
            )
        )  # fmt: skip


def gating_runs() -> tuple[Evidence, GatePolicy]:
    """Version 1 evidence for Ava's learned context: both arms' cost, closure and rework."""
    policy = GatePolicy.model_validate({"version": 1, "sealed": {"repeats": 2}})

    def runs(arm: str, passes: int, tokens: int, seconds: float) -> list[GatingRun]:
        return [
            GatingRun(
                department="retail", task_id=str(task),
                arm=arm,  # type: ignore[arg-type]
                outcome="pass" if task < passes else "fail", tokens=tokens,
                input_tokens=tokens - tokens // 5, cached_input_tokens=tokens // 4,
                output_tokens=tokens // 5, seconds=seconds, handoff_warranted=task != 3,
                handed_off=task in (1, 3), termination="max_steps" if task == 5 else "agent_closed",
                completion=0.8 if task < passes else 0.4,
            )
            for task in range(16)
            for _ in range(2)
        ]  # fmt: skip

    validation = validation_evidence(
        [*runs("candidate", 9, 9000, 40.0), *runs("incumbent", 6, 6000, 30.0)], policy
    )
    sealed = sealed_evidence(
        [*runs("candidate", 10, 9000, 40.0), *runs("incumbent", 6, 6000, 30.0)], policy, None
    )
    return Evidence(validation=validation, sealed=sealed), policy


def main() -> None:  # noqa: PLR0915 (one story, told in order)
    w = Writer()
    w.add(
        RunStarted(
            run_id=RUN, workspace="tau-town", profile="test", seed=0, departments=DEPARTMENTS,
            agents=AGENTS, layout=default_layout(tuple(d.id for d in DEPARTMENTS)),
        )
    )  # fmt: skip
    ava_context = seed(w, "ava", "context")
    ava_harness = seed(w, "ava", "harness")
    ben_context = seed(w, "ben", "context")

    # Episodes: tokens, seconds, cost, verdicts, terminations, warrants and handoffs.
    episode(w, "ava", "retail", "1", "ep-a1")
    episode(w, "ava", "retail", "2", "ep-a2", outcome="fail", termination="max_steps", seconds=30.25)
    episode(w, "ava", "airline", "3", "ep-a3", split="validation", warranted=True, handed_off=True,
            case="case-a3", seconds=20.125)  # fmt: skip
    episode(w, "ava", "retail", "4", "ep-a4", split="free_play", outcome="fail", handed_off=True,
            case="case-a4", termination="customer_transfer", seconds=45.0)  # fmt: skip
    episode(w, "ben", "retail", "5", "ep-b5", handed_off=True, case="case-b5", usage=(800, 0, 100),
            seconds=8.75, cost=0.0013)  # fmt: skip
    episode(w, "ben", "retail", "6", "ep-b6", usage=None, seconds=None, cost=None, warranted=None)
    episode(w, "ava", "retail", "7", "ep-a7", outcome="tamper", termination="customer_stop")
    episode(w, "human", "retail", "8", "ep-h8", usage=None, seconds=None, cost=None)
    for agent, task, ep, c, q in (
        ("ava", "1", "ep-a1", 0.9, 0.85),
        ("ava", "2", "ep-a2", 0.35, 0.5),
        ("ben", "5", "ep-b5", 0.7, 0.6),
    ):
        judged(w, agent, "retail", task, ep, c, q)
    w.raise_due()

    # People answer: a real person and a simulated one; one sampled review stays open.
    w.answer(w.request_on("case", "case-a4"), Review(verdict="rework", note="Refund missed."),
             PERSON, 45.5)  # fmt: skip
    w.answer(w.request_on("case", "case-a3"), Review(verdict="ok", note="Transfer was right."),
             SIMULATED, 3.000125)  # fmt: skip
    w.answer(w.request_on("case", "case-b5"), Review(verdict="rework", note="No handoff needed."),
             SIMULATED, 7.25)  # fmt: skip
    w.answer(w.request_on("alarm", "ep-a7"), Acknowledge(note="Looked into it."), PERSON, 120.0)
    sampled = [
        e.payload.subject.id
        for e in w.log
        if isinstance(e.payload, PersonRequested) and e.payload.reason == "autonomy_sample"
    ]
    if sampled:
        w.answer(w.request_on("episode", sampled[0]), Review(verdict="ok"), PERSON, 60.0)

    # Ava's learned context: version 1 evidence, approved by a simulated person, rolled back.
    candidate = art("context", "ava", 2)
    w.add(ArtefactRegistered(artefact_id=candidate, kind="context", level=0, parents=(ava_context,)))
    w.add(CandidateProposed(agent="ava", layer="context", candidate=candidate, parent=ava_context,
                            improver="gepa", round="r1"), GEPA)  # fmt: skip
    evidence, policy = gating_runs()
    decision = decide(policy, evidence, ())
    gate = w.add(GateDecided(agent="ava", layer="context", candidate=candidate,
                             incumbent=ava_context, outcome=decision.outcome, mode="supervised",
                             reasons=decision.reasons, validation=evidence.validation,
                             sealed=evidence.sealed), GATE)  # fmt: skip
    assert decision.outcome == "promote", decision.reasons
    w.raise_due()
    w.answer(w.request_on("decision", str(gate)), Approve(reason="Cheaper per resolved task."),
             SIMULATED, 30.0)  # fmt: skip
    w.raise_due()

    # A harness profile a person drafted, approved by a person.
    drafted = art("harness", "ava", 2)
    w.add(ArtefactRegistered(artefact_id=drafted, kind="harness", level=0, parents=(ava_harness,)))
    w.add(CandidateProposed(agent="ava", layer="harness", candidate=drafted, parent=ava_harness,
                            improver="person", round="by-hand"), PERSON)  # fmt: skip
    harness_gate = w.add(GateDecided(agent="ava", layer="harness", candidate=drafted,
                                     incumbent=ava_harness, outcome="promote", mode="supervised",
                                     reasons=decision.reasons, validation=evidence.validation,
                                     sealed=evidence.sealed), GATE)  # fmt: skip
    w.raise_due()
    w.answer(w.request_on("decision", str(harness_gate)), Approve(), PERSON, 600.0)

    # Ben: an autonomous promotion kept on review; a hold declined; a superseded decision.
    autonomous = art("context", "ben", 2)
    w.add(ArtefactRegistered(artefact_id=autonomous, kind="context", level=0, parents=(ben_context,)))
    w.add(CandidateProposed(agent="ben", layer="context", candidate=autonomous, parent=ben_context,
                            improver="gepa", round="r2"), GEPA)  # fmt: skip
    auto_gate = w.add(GateDecided(agent="ben", layer="context", candidate=autonomous,
                                  incumbent=ben_context, outcome="promote", mode="autonomous",
                                  reasons=decision.reasons, validation=evidence.validation,
                                  sealed=evidence.sealed), GATE)  # fmt: skip
    auto_promotion = w.add(ArtefactPromoted(agent="ben", layer="context", artefact=autonomous,
                                            previous=ben_context, gate=auto_gate,
                                            reason="autonomous gate"), GATE)  # fmt: skip
    w.raise_due()
    w.answer(w.request_on("promotion", str(auto_promotion)), Keep(note="Holds up."), PERSON, 900.0)
    held = art("context", "ben", 3)
    w.add(ArtefactRegistered(artefact_id=held, kind="context", level=0, parents=(autonomous,)))
    w.add(CandidateProposed(agent="ben", layer="context", candidate=held, parent=autonomous,
                            improver="gepa", round="r3"), GEPA)  # fmt: skip
    w.add(GateDecided(agent="ben", layer="context", candidate=held, incumbent=autonomous,
                              outcome="promote", mode="supervised", reasons=decision.reasons,
                              validation=evidence.validation, sealed=evidence.sealed), GATE)  # fmt: skip
    w.raise_due()
    hold_reasons = tuple(
        r.model_copy(update={"verdict": "hold", "text": "unwarranted handoffs rose"})
        if r.rule == "guard"
        else r
        for r in decision.reasons
    )
    again = w.add(GateDecided(agent="ben", layer="context", candidate=held, incumbent=autonomous,
                              outcome="hold", mode="supervised", reasons=hold_reasons,
                              validation=evidence.validation, sealed=evidence.sealed), GATE)  # fmt: skip
    w.raise_due()  # withdraws the first decision's request, raises the hold's
    w.answer(w.request_on("decision", str(again)), Decline(reason="Not with more handoffs."),
             PERSON, 1800.0)  # fmt: skip

    # Ava's learned context goes back: rolled back by a real person.
    w.add(
        RolledBack(
            agent="ava", layer="context", undone=candidate, restored=ava_context,
            reason="Customers noticed.",
        ),
        PERSON,
        3600.0,
    )  # fmt: skip
    w.raise_due()

    # Retail adopts an environment variant drafted by a search.
    variant = "sha256:" + sha256_hex("people:variant:retail:1")
    w.add(ArtefactRegistered(artefact_id=variant, kind="environment", level=0, parents=()))
    w.add(EnvironmentProposed(department="retail", task_id="1", candidate=variant, parent=None,
                              arm="abmcts", operator="write", round="e1"),
          Actor(kind="learner", id="abmcts"))  # fmt: skip
    w.add(EnvironmentScored(department="retail", task_id="1", candidate=variant, round="e1",
                            solvable=True, rollouts=4, passes=2, learnability=0.25))  # fmt: skip
    w.add(EnvironmentAdopted(department="retail", variants=(variant,), previous=(),
                             reason="Harder returns."), PERSON)  # fmt: skip

    text = export_jsonl(w.log)
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "events.jsonl").write_text(text, encoding="utf-8")
    expected = scorecard(loaded.log).model_dump(mode="json")
    (OUT / "expected-scorecard.json").write_text(
        json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"wrote {OUT}: {len(w.log)} events")


if __name__ == "__main__":
    main()
