"""Judging a batch with the Gen AI evaluation service (design note 080).

The call itself is a port: a transport takes the URL and the body and returns the answer.
None is bound until the Google Cloud project exists (M2b), which also decides how it
authenticates (Google's credentials library, or the SDK), inside this project only.
"""

from collections.abc import Callable
from typing import Any

from habitat_core.judging import EpisodeScores, JudgeAnswers, JudgeBatch, JudgeScore, unscored

from habitat_evalsync_genai.core.evaluation import (
    RequestRefused,
    evaluate_request,
    result_score,
    url,
)

Transport = Callable[[str, dict[str, Any]], dict[str, Any]]
NO_PROJECT = (
    "the Gen AI evaluation service is not configured: it needs the Google Cloud project (M2b)"
)


def judge(batch: JudgeBatch, transport: Transport | None) -> JudgeAnswers:
    """Each episode and rubric as one evaluation; unscored with the reason when there is no
    transport, no target, no explicit judge model, or the call fails (B080.9)."""
    found: list[EpisodeScores] = []
    for view in batch.views:
        scores: list[JudgeScore] = []
        for rubric in batch.rubrics.rubrics:
            if transport is None or batch.genai is None:
                scores.append(unscored(rubric, "genai_eval", NO_PROJECT))
                continue
            body = evaluate_request(rubric, view, batch.genai)
            if isinstance(body, RequestRefused):
                scores.append(unscored(rubric, "genai_eval", body.reason))
                continue
            try:
                answer = transport(url(batch.genai), body)
            except Exception as error:  # a failed call scores nothing; the reason says why
                scores.append(
                    unscored(rubric, "genai_eval", f"the call failed: {type(error).__name__}")
                )
                continue
            scores.append(result_score(rubric, answer))
        found.append(EpisodeScores(episode_id=view.episode_id, scores=tuple(scores)))
    return JudgeAnswers(episodes=tuple(found))
