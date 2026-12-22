"""Step definitions for features/judge_calibration.feature (design note 081), with a
Hypothesis property for B081.5."""

import pytest
from hypothesis import given as hypothesis_given
from hypothesis import settings
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import Actor, EpisodeReviewed, EvaluationScored, Log, ReviewVerdict
from habitat_core.gate import JudgeCalibration
from habitat_core.judging import (
    CalibrationReport,
    JudgeRubrics,
    Rubric,
    calibration,
    calibration_report,
    rubric_digest,
)
from tests import layer_logs as lg

scenarios("judge_calibration.feature")

PERSON = Actor(kind="human", id="jonas")
SIMULATED = Actor(kind="simulated_person", id="person.desk_reviewer")
COMPLETION = Rubric(
    version=0,
    name="completion",
    title="Task completion",
    judge="judge.completion",
    criteria=("The request was handled end to end.",),
)
QUALITY = COMPLETION.model_copy(
    update={"name": "quality", "title": "Work quality", "judge": "judge.quality"}
)
RUBRICS = {"completion": COMPLETION, "quality": QUALITY}
OUTCOMES = {"failed": "fail", "passed": "pass", "ungradable": "ungradable"}


def graded(log: Log, episode: str, outcome: str = "pass") -> Log:
    return lg.episode(
        log, "ava", f"t-{episode}", outcome == "pass", graded=episode, outcome=outcome
    )


def scored(log: Log, episode: str, score: float, rubric: Rubric = COMPLETION) -> Log:
    return lg.add(
        log,
        EvaluationScored(
            episode_id=episode, agent="ava", department="retail", task_id=f"t-{episode}",
            rubric=rubric.name, rubric_digest=rubric_digest(rubric), judge=rubric.judge,
            host="scripted", score=score, feedback="",
        ),
    )  # fmt: skip


def reviewed(log: Log, episode: str, verdict: str, actor: Actor = PERSON) -> Log:
    return lg.add(
        log,
        EpisodeReviewed(
            episode_id=episode, agent="ava", department="retail", task_id=f"t-{episode}",
            verdict=verdict,  # type: ignore[arg-type]
            note="",
        ),
        actor,
    )  # fmt: skip


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.found: JudgeCalibration | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _pairs(text: str) -> list[tuple[str, str]]:
    """'0.9 on "e1", 0.1 on "e2" and 0.6 on "e3"' or '"e1" as "ok" and "e2" as "rework"'."""
    parts = [p.strip() for p in text.replace(" and ", ", ").split(",") if p.strip()]
    found: list[tuple[str, str]] = []
    for part in parts:
        if " on " in part:
            value, episode = part.split(" on ")
            found.append((episode.strip('"'), value))
        else:
            episode, value = part.split(" as ")
            found.append((episode.strip('"'), value.strip('"')))
    return found


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse("completion scores {scores}"))
def completion_scores(ctx: Ctx, scores: str) -> None:
    for episode, value in _pairs(scores):
        ctx.log = scored(graded(ctx.log, episode), episode, float(value))


@given(parsers.parse("a simulated person reviewed {reviews}"))
def simulated_reviews(ctx: Ctx, reviews: str) -> None:
    for episode, verdict in _pairs(reviews):
        ctx.log = reviewed(ctx.log, episode, verdict, SIMULATED)


@given(
    parsers.re(
        r'a real person reviewed "(?P<episode>\w+)" as "(?P<first>\w+)" and later as '
        r'"(?P<second>\w+)"'
    )
)
def reviewed_twice(ctx: Ctx, episode: str, first: str, second: str) -> None:
    ctx.log = reviewed(reviewed(ctx.log, episode, first), episode, second)


@given(
    parsers.re(
        r"a real person reviewed (?P<reviews>\"\w+\" as \"\w+\"(?:,? (?:and )?\"\w+\" as "
        r"\"\w+\")*)$"
    )
)
def real_reviews(ctx: Ctx, reviews: str) -> None:
    for episode, verdict in _pairs(reviews):
        ctx.log = reviewed(ctx.log, episode, verdict)


@given(parsers.parse("{count:d} episodes a real person reviewed, on all of which the judge agrees"))
def all_agree(ctx: Ctx, count: int) -> None:
    agree_on(ctx, count, count)


@given(
    parsers.parse(
        "{count:d} episodes a real person reviewed, on {agreed:d} of which the judge agrees"
    )
)
def some_agree(ctx: Ctx, count: int, agreed: int) -> None:
    agree_on(ctx, count, agreed)


def agree_on(ctx: Ctx, count: int, agreed: int) -> None:
    for n in range(count):
        episode = f"e{n}"
        ctx.log = scored(graded(ctx.log, episode), episode, 0.9)
        ctx.log = reviewed(ctx.log, episode, "ok" if n < agreed else "rework")


@given(parsers.parse('a {outcome} episode "{episode}" with {rubric} score {score:g}'))
def outcome_episode(ctx: Ctx, outcome: str, episode: str, rubric: str, score: float) -> None:
    ctx.log = scored(graded(ctx.log, episode, OUTCOMES[outcome]), episode, score, RUBRICS[rubric])


@given(
    parsers.parse(
        'episodes "{a}", "{b}" and "{c}" reviewed by a real person as "{x}", "{y}" and "{z}"'
    )
)
def real_three(ctx: Ctx, a: str, b: str, c: str, x: str, y: str, z: str) -> None:
    for episode, verdict in ((a, x), (b, y), (c, z)):
        ctx.log = reviewed(graded(ctx.log, episode), episode, verdict)


@given(parsers.parse('the same episodes reviewed by a simulated person as "{x}", "{y}" and "{z}"'))
def simulated_three(ctx: Ctx, x: str, y: str, z: str) -> None:
    for episode, verdict in (("e1", x), ("e2", y), ("e3", z)):
        ctx.log = reviewed(ctx.log, episode, verdict, SIMULATED)


# --- When ----------------------------------------------------------------------------------


@when(parsers.parse("the {rubric} judge's calibration is computed"))
def compute(ctx: Ctx, rubric: str) -> None:
    ctx.found = calibration(ctx.log, RUBRICS[rubric])


@when("the calibration report is built")
def report(ctx: Ctx) -> None:
    pass


def built(ctx: Ctx) -> CalibrationReport:
    return calibration_report(ctx.log, JudgeRubrics(rubrics=(COMPLETION, QUALITY)))


# --- Then ----------------------------------------------------------------------------------


@then(parsers.re(r"it has (?P<labels>\d+) labels and (?:no agreement|agreement (?P<value>[\w.]+))"))
def has(ctx: Ctx, labels: str, value: str | None) -> None:
    assert ctx.found is not None
    assert ctx.found.labels == int(labels)
    if value is None or value == "none":
        assert ctx.found.agreement is None
    else:
        assert ctx.found.agreement == pytest.approx(float(value), abs=1e-4)


@then(parsers.parse("the report gives simulated people {labels:d} labels at agreement {value:g}"))
def simulated_row(ctx: Ctx, labels: int, value: float) -> None:
    row = built(ctx).rows[0]
    assert (row.simulated.labels, row.simulated.agreement) == (labels, value)
    assert row.real.labels == 0


@then("the completion row says the floor is not met")
def floor_not_met(ctx: Ctx) -> None:
    assert built(ctx).rows[0].floor_met is False


@then("the completion row says the floor is met")
def floor_met(ctx: Ctx) -> None:
    assert built(ctx).rows[0].floor_met is True


@then(parsers.parse("the completion row has agreement {value:g}"))
def row_agreement(ctx: Ctx, value: float) -> None:
    assert built(ctx).rows[0].real.agreement == pytest.approx(value)


@then(
    parsers.parse(
        "the simulated person agrees with real people on {agreed:d} of {total:d} episodes"
    )
)
def simulated_with_real(ctx: Ctx, agreed: int, total: int) -> None:
    found = built(ctx).simulated_with_real
    assert found.labels == total
    assert found.agreement == pytest.approx(agreed / total)


VERDICTS: tuple[ReviewVerdict, ...] = ("ok", "rework")


@then(
    "for any scores and reviews, agreement lies in [0, 1] and is 1 when every judge verdict "
    "equals the person's label"
)
def agreement_property() -> None:
    @settings(max_examples=60, deadline=None)
    @hypothesis_given(
        st.lists(
            st.tuples(st.floats(min_value=0, max_value=1), st.sampled_from(VERDICTS)),
            min_size=1,
            max_size=12,
        ),
        st.booleans(),
    )
    def law(items: list[tuple[float, ReviewVerdict]], matched: bool) -> None:
        log = lg.started()
        for n, (score, verdict) in enumerate(items):
            episode = f"e{n}"
            if matched:
                score = 0.9 if verdict == "ok" else 0.1
            log = reviewed(scored(graded(log, episode), episode, score), episode, verdict)
        found = calibration(log, COMPLETION)
        assert found.labels == len(items)
        assert found.agreement is not None
        assert 0 <= found.agreement <= 1
        if matched:
            assert found.agreement == 1

    law()
