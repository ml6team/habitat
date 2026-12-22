"""Langfuse's side of Habitat's rubric judges, as values (design note 080). Pure.

A rubric becomes an evaluator with Habitat's own judge prompt, run by Langfuse's worker on
one observation per episode that `evalsync` sends, through an LLM connection to agentgateway
per judge role. A score comes back joined to its episode by the trace id derived from the
episode id, and to its rubric by the evaluator's name, which carries the rubric's digest.
"""

import hashlib
import math
from collections.abc import Mapping, Sequence

from habitat_core.judging import (
    INPUT_SLOT,
    EpisodeScores,
    JudgeAnswers,
    JudgeBatch,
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

EPISODE_SPAN = "habitat.episode"
EPISODE_KIND = "episode"
PREFIX = "habitat-"

Body = dict[str, JsonValue]


def connection_name(role: str) -> str:
    return f"{PREFIX}{role}"


def connection_body(role: str, key: str, gateway_url: str) -> Body:
    """One LLM connection per judge role: agentgateway issues one virtual key per role."""
    return {
        "provider": connection_name(role),
        "adapter": "openai",
        "secretKey": key,
        "baseURL": gateway_url,
        "customModels": [role],
        "withDefaultModels": False,
    }


def evaluator_name(rubric: Rubric) -> str:
    return f"{PREFIX}{rubric.name}-{rubric_digest(rubric).removeprefix('sha256:')[:12]}"


def evaluator_body(rubric: Rubric) -> Body:
    return {
        "name": evaluator_name(rubric),
        "description": f"Habitat rubric judge: {rubric.title}. Advisory only; never promotes.",
        "type": "llm_as_judge",
        "prompt": judge_template(rubric),
        "modelConfig": {"provider": connection_name(rubric.judge), "model": rubric.judge},
        "variableMapping": [{"variable": INPUT_SLOT.strip("{}"), "source": "input"}],
        "outputDefinition": {
            "dataType": "NUMERIC",
            "minValue": 0,
            "maxValue": 1,
            "scoreReasoningInstructions": "One to three sentences on what was done or missed.",
            "scoreValueInstructions": "1 when every criterion holds, 0 when none does.",
        },
    }


def rule_name(rubric: Rubric) -> str:
    return f"{evaluator_name(rubric)} on episodes"


def rule_body(rubric: Rubric, evaluator_id: str) -> Body:
    """Only `evalsync`'s episode observations: never an agent's or a judge's own model call,
    which the judge would otherwise score, and then its own scores' calls (spike 01)."""
    return {
        "name": rule_name(rubric),
        "enabled": True,
        "sampling": 1,
        "filter": [
            {"type": "stringOptions", "column": "type", "operator": "any of", "value": ["SPAN"]},
            {
                "type": "stringOptions",
                "column": "name",
                "operator": "any of",
                "value": [EPISODE_SPAN],
            },
            {
                "type": "stringObject",
                "column": "metadata",
                "key": "attributes.habitat.kind",
                "operator": "=",
                "value": EPISODE_KIND,
            },
        ],
        "evaluatorAssignments": [{"evaluatorId": evaluator_id}],
    }


def _hex(episode_id: str) -> str:
    return hashlib.sha256(f"{EPISODE_SPAN}:{episode_id}".encode()).hexdigest()


def trace_id(episode_id: str) -> str:
    """The episode's trace in Langfuse: the same episode always lands on the same trace."""
    return _hex(episode_id)[:32]


def span_id(episode_id: str) -> str:
    return _hex(episode_id)[32:48]


def _attribute(key: str, value: str) -> Body:
    return {"key": key, "value": {"stringValue": value}}


def episode_span(view: JudgeView, now_ns: int) -> Body:
    """One OTLP span per episode: the judge's view as its input, ids as attributes, nothing
    of the grade (B080.6)."""
    attributes = [
        _attribute("habitat.kind", EPISODE_KIND),
        _attribute("habitat.episode", view.episode_id),
        _attribute("habitat.agent", view.agent),
        _attribute("habitat.department", view.department),
        _attribute("habitat.task", view.task_id),
        _attribute("habitat.split", view.split),
        _attribute("langfuse.observation.input", view_text(view)),
    ]
    return {
        "traceId": trace_id(view.episode_id),
        "spanId": span_id(view.episode_id),
        "name": EPISODE_SPAN,
        "kind": 1,
        "startTimeUnixNano": str(now_ns),
        "endTimeUnixNano": str(now_ns),
        "attributes": list[JsonValue](attributes),
    }


def episode_spans(views: Sequence[JudgeView], now_ns: int) -> Body:
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attribute("service.name", "habitat-evalsync")]},
                "scopeSpans": [
                    {
                        "scope": {"name": "habitat-evalsync"},
                        "spans": [episode_span(v, now_ns) for v in views],
                    }
                ],
            }
        ]
    }


def sealed(batch: JudgeBatch) -> tuple[str, ...]:
    """The sealed episodes a request holds; any one refuses it whole (B080.1)."""
    return tuple(v.episode_id for v in batch.views if v.split == "test")


def _trace(score: Mapping[str, JsonValue]) -> str | None:
    subject = score.get("subject")
    if isinstance(subject, dict):
        found = subject.get("traceId")
        if isinstance(found, str):
            return found
    found = score.get("traceId")
    return found if isinstance(found, str) else None


def score_of(rubric: Rubric, score: Mapping[str, JsonValue]) -> JudgeScore:
    """A Langfuse score as a verdict: a number in [0, 1], or no score with the reason."""
    value = score.get("value")
    comment = score.get("comment")
    feedback = clip(comment.strip()) if isinstance(comment, str) else ""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return unscored(rubric, "langfuse", "Langfuse's score holds no number")
    if not math.isfinite(value) or not 0 <= value <= 1:
        return unscored(rubric, "langfuse", f"Langfuse's score {value:g} is outside [0, 1]")
    return JudgeScore(
        rubric=rubric.name,
        rubric_digest=rubric_digest(rubric),
        judge=rubric.judge,
        host="langfuse",
        score=float(value),
        feedback=feedback,
    )


def joined(
    batch: JudgeBatch, scores: Sequence[Mapping[str, JsonValue]]
) -> dict[tuple[str, str], JudgeScore]:
    """Each (episode, rubric) of the request with the latest score Langfuse holds for it;
    scores of other traces or other evaluators are ignored (B080.7)."""
    traces = {trace_id(v.episode_id): v.episode_id for v in batch.views}
    rubrics = {evaluator_name(r): r for r in batch.rubrics.rubrics}
    found: dict[tuple[str, str], JudgeScore] = {}
    for score in scores:
        name = score.get("name")
        trace = _trace(score)
        rubric = rubrics.get(name) if isinstance(name, str) else None
        episode = traces.get(trace) if trace is not None else None
        if rubric is not None and episode is not None:
            found[(episode, rubric.name)] = score_of(rubric, score)
    return found


def answers(
    batch: JudgeBatch, found: Mapping[tuple[str, str], JudgeScore], missing: str
) -> JudgeAnswers:
    """Every episode and rubric of the request: its score, or unscored with `missing`."""
    return JudgeAnswers(
        episodes=tuple(
            EpisodeScores(
                episode_id=v.episode_id,
                scores=tuple(
                    found.get((v.episode_id, r.name)) or unscored(r, "langfuse", missing)
                    for r in batch.rubrics.rubrics
                ),
            )
            for v in batch.views
        )
    )


def complete(batch: JudgeBatch, found: Mapping[tuple[str, str], JudgeScore]) -> bool:
    return all((v.episode_id, r.name) in found for v in batch.views for r in batch.rubrics.rubrics)
