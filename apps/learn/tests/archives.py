"""Job results with small archives, for the learner's offline tests."""

from habitat_core.context import AgentContext
from habitat_core.diff import StateChange
from habitat_core.domain import Check, Message, TaskRef, ToolCall, ToolResult, Verdict
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    Outcome,
)
from habitat_core.judging import JudgeScore, ReviewNote
from habitat_core.learning import EpisodeMeasures, JobResult, LearnSplit
from habitat_core.reward import Reward

HARNESS = "habitat.dspy_react"
ACTIVE = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={"triage": "Name the need.", "resolve": "Follow the policy."},
)


def job(task_id: str, split: LearnSplit, outcome: Outcome, context: str = "sha256:x") -> JobResult:
    passed = outcome == "pass"
    record = EpisodeRecord(
        session_id=f"s-{task_id}",
        task=TaskRef(id=task_id, department="retail", split=split),
        pack="tau",
        domain="retail",
        seed=0,
        counterpart="simulator",
        transcript=(
            Message(role="customer", content="I want to exchange order #W2378156."),
            ToolCall(id="c0", name="get_order_details", arguments={"order_id": "W2378156"}),
            ToolResult(call_id="c0", content="Error: order not found", error=True),
            Message(role="agent", content="I could not find that order."),
        ),
        calls=(),
        initial="d0",
        final="d0",
        termination="customer_stop",
    )
    grade = GradeReport(
        outcome=outcome,
        basis=("DB",),
        verdict=Verdict(passed=passed, basis=("DB",), checks=(Check(name="DB", passed=passed),)),
        initial="d0",
        replayed="d0",
        gold="d1",
        reported_final="d0",
        diff=()
        if passed
        else (
            StateChange(
                path="orders.#W2378156.status", before="delivered", after="exchange requested"
            ),
        ),
    )
    archive = EpisodeArchive(
        episode_id=f"e-{task_id}",
        agent="ava",
        governed=False,
        record=record,
        grade=grade,
        summary=EpisodeSummary(
            agent="ava", harness=HARNESS, steps=3, tool_calls=1, intent="exchange"
        ),
    )
    return JobResult(
        episode_id=f"e-{task_id}",
        context=context,
        split=split,
        outcome=outcome,
        reward=Reward(
            score=1.0 if passed else 0.0,
            reasons=("passed the gate basis",) if passed else ("failed the gate basis",),
        ),
        handed_off=False,
        tokens=100,
        archive=archive,
    )


def scored_job(
    task_id: str,
    split: LearnSplit,
    outcome: Outcome,
    *,
    judges: tuple[JudgeScore, ...] = (),
    measures: EpisodeMeasures | None = None,
    reviews: tuple[ReviewNote, ...] = (),
) -> JobResult:
    """A job result with what the scorecard adds (design note 082)."""
    return job(task_id, split, outcome).model_copy(
        update={
            "judges": judges,
            "judge_host": "scripted" if judges else None,
            "measures": measures,
            "reviews": reviews,
        }
    )


def judge_score(
    rubric: str, score: float | None, feedback: str = "", reason: str = ""
) -> JudgeScore:
    return JudgeScore(
        rubric=rubric,
        rubric_digest="sha256:d",
        judge=f"judge.{rubric}",
        host="scripted",
        score=score,
        feedback=feedback,
        reason=reason,
    )
