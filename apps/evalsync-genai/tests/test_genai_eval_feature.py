"""Step definitions for features/genai_eval.feature (design note 080). Offline: no transport,
or a faked service answer."""

import json
from typing import Any

import pytest
from habitat_core.judging import (
    GenAITarget,
    JudgeBatch,
    JudgeRubrics,
    JudgeScore,
    JudgeView,
    Rubric,
    judge_template,
    view_text,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_evalsync_genai.core.evaluation import (
    SLOT,
    RequestRefused,
    evaluate_request,
    result_score,
)
from habitat_evalsync_genai.shell.client import judge

scenarios("genai_eval.feature")

COMPLETION = Rubric(
    version=0,
    name="completion",
    title="Task completion",
    judge="judge.completion",
    criteria=("The request was handled end to end.",),
)
VIEW = JudgeView(
    episode_id="e1",
    agent="ava",
    department="retail",
    task_id="3",
    split="train",
    policy="Refunds go to the original payment method.",
    conversation=("Customer: Cancel #W1.", "Agent: Done."),
    termination="customer_stop",
)


class Ctx:
    def __init__(self) -> None:
        self.request: dict[str, Any] | RequestRefused | None = None
        self.score: JudgeScore | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the completion rubric and an episode's view")
def rubric_and_view(ctx: Ctx) -> None:
    pass


@when("a request is built without a judge model")
def without_model(ctx: Ctx) -> None:
    ctx.request = evaluate_request(
        COMPLETION, VIEW, GenAITarget(project="lab", location="eu", models={})
    )


@when(
    parsers.parse(
        'a request is built for model "{model}" in project "{project}" at location "{location}"'
    )
)
def with_model(ctx: Ctx, model: str, project: str, location: str) -> None:
    target = GenAITarget(project=project, location=location, models={"completion": model})
    ctx.request = evaluate_request(COMPLETION, VIEW, target)


@when(parsers.re(r"the service answers '(?P<result>.*)'"))
def answers(ctx: Ctx, result: str) -> None:
    ctx.score = result_score(COMPLETION, json.loads(result))


@when("the adapter judges without a transport")
def no_transport(ctx: Ctx) -> None:
    batch = JudgeBatch(
        rubrics=JudgeRubrics(rubrics=(COMPLETION,)),
        views=(VIEW,),
        genai=GenAITarget(project="lab", location="eu", models={"completion": "gemini-3.5-flash"}),
    )
    (episode,) = judge(batch, transport=None).episodes
    (ctx.score,) = episode.scores


@then(parsers.parse("it is refused naming the judge model"))
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.request, RequestRefused)
    assert "judge model" in ctx.request.reason


def built(ctx: Ctx) -> dict[str, Any]:
    assert isinstance(ctx.request, dict)
    return ctx.request


@then("its metric prompt template is Habitat's judge prompt for the rubric")
def prompt(ctx: Ctx) -> None:
    spec = built(ctx)["pointwiseMetricInput"]["metricSpec"]
    assert spec["metricPromptTemplate"] == judge_template(COMPLETION, SLOT)


@then("its JSON instance holds the episode's view")
def instance(ctx: Ctx) -> None:
    found = json.loads(built(ctx)["pointwiseMetricInput"]["instance"]["jsonInstance"])
    assert found == {SLOT.strip("{}"): view_text(VIEW)}


@then(parsers.parse('its autorater model is "{model}"'))
def autorater(ctx: Ctx, model: str) -> None:
    assert built(ctx)["autoraterConfig"]["autoraterModel"] == model


@then(parsers.parse("the verdict is {expected}"))
def verdict_is(ctx: Ctx, expected: str) -> None:
    assert ctx.score is not None
    if expected.startswith("unscored: "):
        assert ctx.score.score is None
        assert expected.removeprefix("unscored: ") in ctx.score.reason
        return
    value, feedback = expected.removeprefix("score ").split(" with feedback ")
    assert ctx.score.score == float(value)
    assert ctx.score.feedback == feedback
    assert ctx.score.host == "genai_eval"


@then(parsers.parse('the episode is unscored with a reason mentioning "{text}"'))
def unscored_reason(ctx: Ctx, text: str) -> None:
    assert ctx.score is not None
    assert ctx.score.score is None
    assert text in ctx.score.reason


def test_a_bound_transport_receives_each_request_and_its_answer_is_parsed() -> None:
    """With a transport (bound in M2b), each episode and rubric is one call."""
    sent: list[tuple[str, dict[str, Any]]] = []

    def transport(url: str, body: dict[str, Any]) -> dict[str, Any]:
        sent.append((url, body))
        return {"pointwiseMetricResult": {"score": 0.5, "explanation": "Partly."}}

    batch = JudgeBatch(
        rubrics=JudgeRubrics(rubrics=(COMPLETION,)),
        views=(VIEW,),
        genai=GenAITarget(project="lab", location="eu", models={"completion": "gemini-3.5-flash"}),
    )
    (episode,) = judge(batch, transport=transport).episodes
    assert [s.score for s in episode.scores] == [0.5]
    ((url, _),) = sent
    assert url == "https://aiplatform.googleapis.com/v1/projects/lab/locations/eu:evaluateInstances"
