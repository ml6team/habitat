"""Step definitions for features/judging.feature (design note 079), with Hypothesis
properties for B079.9 and B079.10."""

import json
import math

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.diff import StateChange
from habitat_core.domain import Check, Message, TaskRef, ToolCall, ToolResult, Verdict
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, GradeReport, Outcome
from habitat_core.gate import GatePolicy, GatingRun, PairedSummary, validation_evidence
from habitat_core.judging import (
    JudgeRubrics,
    JudgeScore,
    JudgeView,
    Rubric,
    ScriptedAnswer,
    ScriptedAnswers,
    judge_request,
    judge_view,
    parse_answer,
    rubric_digest,
    scored_event,
    scripted_scores,
    verdict,
    view_text,
)

scenarios("judging.feature")

COMPLETION = Rubric(
    version=0,
    name="completion",
    title="Task completion",
    judge="judge.completion",
    criteria=(
        "The customer's request was handled end to end.",
        "The outcome was communicated to the customer.",
        "The policy was followed.",
    ),
    guidance="Partial completion scores between 0 and 1.",
)
QUALITY = COMPLETION.model_copy(
    update={"name": "quality", "title": "Work quality", "judge": "judge.quality"}
)
GOLD = "sha256:" + "9" * 64


def archive(
    department: str = "retail",
    task: str = "3",
    outcome: Outcome = "pass",
    *,
    result: str = "Order #W1 is cancelled.",
    customer: str = "Please cancel order #W1.",
) -> EpisodeArchive:
    record = EpisodeRecord(
        session_id="s1",
        task=TaskRef(id=task, department=department, split="train"),
        pack="tau",
        domain=department,
        seed=0,
        counterpart="simulator",
        transcript=(
            Message(role="customer", content=customer),
            ToolCall(id="c0", name="cancel_pending_order", arguments={"order_id": "#W1"}),
            ToolResult(call_id="c0", content=result),
            Message(role="agent", content="Your order #W1 is cancelled."),
        ),
        calls=(),
        initial="d0",
        final="d1",
        termination="customer_stop",
    )
    grade = GradeReport(
        outcome=outcome,
        basis=("DB",),
        verdict=Verdict(
            passed=outcome == "pass",
            basis=("DB",),
            checks=(Check(name="DB", passed=False, detail="SECRET-CHECK-DETAIL"),),
        ),
        initial="d0",
        replayed="d1",
        gold=GOLD,
        reported_final="d1",
        diff=(StateChange(path="orders.#W1.status", before="pending", after="SECRET-GOLD-VALUE"),),
    )
    return EpisodeArchive(episode_id="e1", agent="ava", governed=False, record=record, grade=grade)


class Ctx:
    def __init__(self) -> None:
        self.rubric = COMPLETION
        self.score: JudgeScore | None = None
        self.view: JudgeView | None = None
        self.archive = archive()
        self.answers = ScriptedAnswers(version=0)
        self.runs: list[GatingRun] = []
        self.summary: PairedSummary | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def view_of(found: EpisodeArchive, policy: str = "Be kind.") -> JudgeView:
    return judge_view(found, policy, "train")


# --- Given -----------------------------------------------------------------------------------


@given("the completion rubric")
def completion_rubric(ctx: Ctx) -> None:
    ctx.rubric = COMPLETION
    ctx.view = view_of(ctx.archive)


@given(
    parsers.parse(
        'an episode whose grader verdict is "{outcome}" with a failed check "DB" and a state diff'
    )
)
def graded_episode(ctx: Ctx, outcome: str) -> None:
    ctx.archive = archive(outcome=outcome)  # type: ignore[arg-type]


@given(parsers.parse("an episode with a tool result of {size:d} characters"))
def long_result(ctx: Ctx, size: int) -> None:
    ctx.archive = archive(result="x" * size)


@given(
    parsers.parse(
        'scripted answers for the completion rubric on department "{department}" task "{task}" only'
    )
)
def answers_for_task(ctx: Ctx, department: str, task: str) -> None:
    ctx.answers = ScriptedAnswers(
        version=0,
        answers=(
            ScriptedAnswer(
                rubric="completion",
                department=department,
                task=task,
                answer='{"score": 1, "feedback": "done"}',
            ),
        ),
    )


@given(
    parsers.parse(
        'scripted answers for the completion rubric on department "{department}" whose answer '
        'is "{answer}"'
    )
)
def answers_unparseable(ctx: Ctx, department: str, answer: str) -> None:
    ctx.answers = ScriptedAnswers(
        version=0,
        answers=(ScriptedAnswer(rubric="completion", department=department, answer=answer),),
    )


@given(
    'scripted answers where a "retail" entry containing "refund" scores 1 and a later "retail" '
    "entry scores 0"
)
def answers_in_order(ctx: Ctx) -> None:
    ctx.answers = ScriptedAnswers(
        version=0,
        answers=(
            ScriptedAnswer(
                rubric="completion",
                department="retail",
                contains="refund",
                answer='{"score": 1, "feedback": "refunded"}',
            ),
            ScriptedAnswer(
                rubric="completion", department="retail", answer='{"score": 0, "feedback": "no"}'
            ),
        ),
    )


@given("validation gating runs for the candidate scored 1.0, 0.5 and unscored on completion")
def candidate_runs(ctx: Ctx) -> None:
    for task, score in (("7", 1.0), ("8", 0.5), ("9", None)):
        ctx.runs.append(
            GatingRun(
                department="retail", task_id=task, arm="candidate", outcome="pass",
                completion=score,
            )
        )  # fmt: skip


@given("validation gating runs for the incumbent with no completion score")
def incumbent_runs(ctx: Ctx) -> None:
    for task in ("7", "8", "9"):
        ctx.runs.append(
            GatingRun(department="retail", task_id=task, arm="incumbent", outcome="fail")
        )


# --- When ------------------------------------------------------------------------------------


def _answer(raw: str) -> str:
    text = raw.strip()
    return text[1:-1] if text[0] in "\"'" and text[-1] == text[0] else text


@when(parsers.re(r"the judge answers (?P<answer>[\"'].*)"))
def judge_answers(ctx: Ctx, answer: str) -> None:
    ctx.score = verdict(ctx.rubric, "scripted", _answer(answer))


@when(parsers.re(r"the judge answers a fenced (?P<answer>.*)"))
def judge_answers_fenced(ctx: Ctx, answer: str) -> None:
    fenced = f"Here is my verdict.\n```json\n{_answer(answer)}\n```\nThanks."
    ctx.score = verdict(ctx.rubric, "scripted", fenced)


@when(parsers.parse('the judge\'s view is built with the policy "{policy}"'))
def build_view(ctx: Ctx, policy: str) -> None:
    ctx.view = view_of(ctx.archive, policy)


@when(parsers.parse('an episode of "{department}" task "{task}" is judged by the scripted judges'))
def judge_scripted(ctx: Ctx, department: str, task: str) -> None:
    ctx.view = view_of(archive(department=department, task=task))
    rubrics = JudgeRubrics(rubrics=(COMPLETION,))
    ctx.score = scripted_scores(ctx.answers, rubrics, ctx.view)[0]


@when(
    parsers.parse(
        'an episode of "{department}" task "{task}" whose conversation mentions a refund is '
        "judged by the scripted judges"
    )
)
def judge_scripted_refund(ctx: Ctx, department: str, task: str) -> None:
    ctx.view = view_of(
        archive(department=department, task=task, customer="I want a refund for #W1.")
    )
    ctx.score = scripted_scores(ctx.answers, JudgeRubrics(rubrics=(COMPLETION,)), ctx.view)[0]


@when("the validation evidence is summarised")
def summarise(ctx: Ctx) -> None:
    ctx.summary = validation_evidence(ctx.runs, GatePolicy(version=0))


@when("the judge request is built")
def build_request(ctx: Ctx) -> None:
    ctx.view = view_of(ctx.archive)


# --- Then ------------------------------------------------------------------------------------


@then("there is no score")
def no_score(ctx: Ctx) -> None:
    assert ctx.score is not None
    assert ctx.score.score is None


@then(parsers.parse('the reason mentions "{text}"'))
def reason_mentions(ctx: Ctx, text: str) -> None:
    assert ctx.score is not None
    assert text in ctx.score.reason


@then("no EvaluationScored is built for the episode")
def no_event(ctx: Ctx) -> None:
    assert ctx.score is not None
    assert scored_event(view_of(ctx.archive), ctx.score) is None


@then(parsers.parse("the score is {value:g}"))
def score_is(ctx: Ctx, value: float) -> None:
    assert ctx.score is not None
    assert ctx.score.score == value


@then(parsers.parse('the feedback is "{text}"'))
def feedback_is(ctx: Ctx, text: str) -> None:
    assert ctx.score is not None
    assert ctx.score.feedback == text


@then("an EvaluationScored is built with the rubric's digest, the judge's role and the host")
def event_built(ctx: Ctx) -> None:
    assert ctx.score is not None
    event = scored_event(view_of(ctx.archive), ctx.score)
    assert event is not None
    assert (event.rubric, event.rubric_digest) == ("completion", rubric_digest(COMPLETION))
    assert (event.judge, event.host, event.episode_id) == ("judge.completion", "scripted", "e1")


@then("the view holds the policy, the customer's messages, the agent's replies and its tool calls")
def view_holds(ctx: Ctx) -> None:
    assert ctx.view is not None
    text = view_text(ctx.view)
    assert "Refunds go to the original payment method." in text
    assert "Customer: Please cancel order #W1." in text
    assert "Agent: Your order #W1 is cancelled." in text
    assert 'Agent called cancel_pending_order({"order_id": "#W1"})' in text


@then("the view holds no verdict, check name, gold digest or state diff")
def view_withholds(ctx: Ctx) -> None:
    assert ctx.view is not None
    dumped = ctx.view.model_dump_json() + view_text(ctx.view)
    for secret in ("SECRET-CHECK-DETAIL", "SECRET-GOLD-VALUE", GOLD, "orders.#W1.status"):
        assert secret not in dumped
    assert "passed" not in dumped.lower()
    assert '"DB"' not in dumped


@then("the tool result in the view is at most 1000 characters and says it was clipped")
def clipped(ctx: Ctx) -> None:
    assert ctx.view is not None
    line = next(x for x in ctx.view.conversation if x.startswith("Tool result: "))
    shown = line.removeprefix("Tool result: ")
    assert len(shown) <= 1000
    assert shown.endswith("[clipped]")


@then("its digest is the same when computed twice")
def digest_stable(ctx: Ctx) -> None:
    assert rubric_digest(ctx.rubric) == rubric_digest(
        Rubric.model_validate(ctx.rubric.model_dump())
    )


@then("its digest changes when a criterion changes")
def digest_criterion(ctx: Ctx) -> None:
    changed = ctx.rubric.model_copy(update={"criteria": (*ctx.rubric.criteria[:2], "Be brief.")})
    assert rubric_digest(changed) != rubric_digest(ctx.rubric)


@then("its digest changes when the threshold changes")
def digest_threshold(ctx: Ctx) -> None:
    changed = ctx.rubric.model_copy(update={"threshold": 0.6})
    assert rubric_digest(changed) != rubric_digest(ctx.rubric)


@then("for any number in the answer, a parsed score equals it and lies in [0, 1]")
def parse_property() -> None:
    @settings(max_examples=200, deadline=None)
    @hypothesis_given(
        st.one_of(
            st.floats(allow_nan=True, allow_infinity=True),
            st.integers(min_value=-5, max_value=5),
        ),
        st.text(max_size=40),
    )
    def law(score: float, feedback: str) -> None:
        answer = json.dumps({"score": score, "feedback": feedback})
        parsed = parse_answer(answer)
        if isinstance(parsed, str):
            assert not (math.isfinite(score) and 0 <= score <= 1)
            return
        assert parsed[0] == float(score)
        assert 0 <= parsed[0] <= 1

    law()


@then(parsers.parse("the candidate's completion is {value:g}"))
def candidate_completion(ctx: Ctx, value: float) -> None:
    assert ctx.summary is not None
    assert ctx.summary.candidate.completion == value


@then("the incumbent's completion is unset")
def incumbent_unset(ctx: Ctx) -> None:
    assert ctx.summary is not None
    assert ctx.summary.incumbent.completion is None
    assert "completion" not in ctx.summary.incumbent.model_dump()


@then("the system message names every criterion and the answer format")
def system_message(ctx: Ctx) -> None:
    assert ctx.view is not None
    request = judge_request(ctx.rubric, ctx.view)
    system = request.messages[0]
    assert system.role == "system"
    for criterion in ctx.rubric.criteria:
        assert criterion in system.content
    assert "one JSON object" in system.content
    assert "score, a number from 0 to 1" in system.content
    assert (request.judge, request.rubric_digest) == ("judge.completion", rubric_digest(COMPLETION))


@then("the user message is the episode's view")
def user_message(ctx: Ctx) -> None:
    assert ctx.view is not None
    request = judge_request(ctx.rubric, ctx.view)
    assert request.messages[1].role == "user"
    assert request.messages[1].content == view_text(ctx.view)
    assert "SECRET-GOLD-VALUE" not in request.model_dump_json()


def test_quality_rubric_digest_differs_from_completion() -> None:
    assert rubric_digest(QUALITY) != rubric_digest(COMPLETION)
