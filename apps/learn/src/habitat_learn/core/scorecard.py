"""What the learners read of the scorecard (design note 082). Pure.

The judges' scores with their feedback as text (reflective learners use text best), the
episode's tokens, seconds, interventions and handoff, and people's notes on earlier train
episodes; and the objective scores GEPA tracks beside the training reward it climbs.
"""

from collections.abc import Iterable, Sequence

from habitat_core.judging import JudgeScore, ReviewNote
from habitat_core.learning import EpisodeMeasures, JobResult

TITLES = {"completion": "Task completion", "quality": "Work quality"}


def title(rubric: str) -> str:
    return TITLES.get(rubric, rubric.replace("_", " ").capitalize())


def judge_line(score: JudgeScore) -> str:
    if score.score is None:
        return f"{title(score.rubric)}: not scored ({score.reason})."
    said = f": {score.feedback}" if score.feedback else "."
    return f"{title(score.rubric)} {score.score:g}{said}"


def judge_lines(scores: Iterable[JudgeScore]) -> tuple[str, ...]:
    return tuple(judge_line(s) for s in scores)


def cost_line(measures: EpisodeMeasures) -> str:
    seconds = f", {measures.seconds:.0f} seconds" if measures.seconds is not None else ""
    return (
        f"Cost: {measures.input_tokens:,} input tokens ({measures.cached_input_tokens:,} cached), "
        f"{measures.output_tokens:,} output tokens{seconds}."
    )


def interventions_line(measures: EpisodeMeasures) -> str:
    found = ", ".join(f"{name} {n}" for name, n in sorted(measures.interventions.items()))
    return f"Interventions: {found or 'none'}."


def handoff_line(measures: EpisodeMeasures) -> str | None:
    if not measures.handed_off:
        return None
    if measures.handoff_warranted is None:
        return "The agent handed the customer to a person."
    if measures.handoff_warranted:
        return "The agent handed the customer to a person, as the policy calls for."
    return "The agent handed the customer to a person where the policy did not call for it."


def review_line(review: ReviewNote) -> str:
    who = "a person" if review.by == "human" else "a simulated person"
    said = f": {review.note}" if review.note else "."
    return f"{review.verdict} by {who}{said}"


def review_lines(reviews: Sequence[ReviewNote]) -> tuple[str, ...]:
    return tuple(review_line(r) for r in reviews)


def scorecard_lines(result: JobResult) -> tuple[str, ...]:
    """Everything the scorecard adds to a train episode's feedback (B082.4)."""
    lines: list[str] = list(judge_lines(result.judges))
    if result.measures is not None:
        lines.append(cost_line(result.measures))
        lines.append(interventions_line(result.measures))
        handoff = handoff_line(result.measures)
        if handoff is not None:
            lines.append(handoff)
    if result.reviews:
        lines.append(
            "People's reviews of earlier episodes of this task: "
            + " ".join(review_lines(result.reviews))
        )
    return tuple(lines)


def objective_scores(result: JobResult) -> dict[str, float]:
    """The training reward as `success`, and every judge score the episode has (B082.5)."""
    return {
        "success": result.reward.score,
        **{s.rubric: s.score for s in result.judges if s.score is not None},
    }
