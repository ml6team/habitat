"""The Gen AI evaluation service's `evaluateInstances`, as values (design note 080). Pure.

One request per episode and rubric: a pointwise metric whose prompt template is Habitat's
judge prompt (the one Langfuse's evaluator holds), the episode's view as the instance, and
the judge model named explicitly, since the service's default retires on 20 Oct 2026. The
result's score becomes a verdict, failing closed like every host. Field names from the REST
reference, retrieved 9 Oct 2026; the result's to verify in M2b.
"""

import json
import math
from collections.abc import Mapping

from habitat_core.domain import Value
from habitat_core.judging import (
    GenAITarget,
    JudgeScore,
    JudgeView,
    Rubric,
    clip,
    judge_template,
    rubric_digest,
    unscored,
    view_text,
)
from pydantic import JsonValue

# The service's template variable for the episode's view.
SLOT = "{view}"
ENDPOINT = "https://aiplatform.googleapis.com/v1"


class RequestRefused(Value):
    reason: str


def location(target: GenAITarget) -> str:
    return f"projects/{target.project}/locations/{target.location}"


def url(target: GenAITarget) -> str:
    return f"{ENDPOINT}/{location(target)}:evaluateInstances"


def autorater_model(target: GenAITarget, model: str) -> str:
    return f"{location(target)}/publishers/google/models/{model}"


def evaluate_request(
    rubric: Rubric, view: JudgeView, target: GenAITarget
) -> dict[str, JsonValue] | RequestRefused:
    """The request body, or why there is none: no explicit judge model (B080.4)."""
    model = target.models.get(rubric.name)
    if not model:
        return RequestRefused(
            reason=f"no judge model for {rubric.name}: name it explicitly in the profile's "
            f"route for {rubric.judge}; the service's default model retires on 20 Oct 2026"
        )
    return {
        "pointwiseMetricInput": {
            "metricSpec": {"metricPromptTemplate": judge_template(rubric, SLOT)},
            "instance": {"jsonInstance": json.dumps({SLOT.strip("{}"): view_text(view)})},
        },
        "autoraterConfig": {"autoraterModel": autorater_model(target, model), "samplingCount": 1},
    }


def result_score(rubric: Rubric, answer: Mapping[str, JsonValue]) -> JudgeScore:
    """The service's answer as a verdict (B080.8)."""
    found = answer.get("pointwiseMetricResult")
    if not isinstance(found, dict):
        return unscored(rubric, "genai_eval", "the answer holds no metric result")
    score = found.get("score")
    explanation = found.get("explanation")
    if isinstance(score, bool) or not isinstance(score, int | float):
        return unscored(rubric, "genai_eval", "the answer holds no numeric score")
    if not math.isfinite(score) or not 0 <= score <= 1:
        return unscored(rubric, "genai_eval", f"the score {score:g} is outside [0, 1]")
    return JudgeScore(
        rubric=rubric.name,
        rubric_digest=rubric_digest(rubric),
        judge=rubric.judge,
        host="genai_eval",
        score=float(score),
        feedback=clip(explanation.strip()) if isinstance(explanation, str) else "",
    )
