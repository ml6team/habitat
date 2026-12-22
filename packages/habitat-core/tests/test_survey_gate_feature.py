"""Step definitions for features/survey_gate.feature (design note 175, part A, A10, A11)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import CustomerSurveyed, EpisodeGraded
from habitat_core.survey_gate import (
    Answer,
    GateReading,
    ScoreReading,
    Visit,
    gate_inputs,
    read_gate,
)

scenarios("survey_gate.feature")

RUN = "exp-1"


@dataclass
class Ctx:
    visits: list[Visit] = field(default_factory=list)
    answers: list[Answer] = field(default_factory=list)
    logs: dict[str, list[Any]] = field(default_factory=dict)
    reading: GateReading | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(ctx: Ctx, name: str, outcome: str) -> None:
    ctx.visits.append(Visit(run=RUN, episode_id=name, department="telecom", outcome=outcome))


def _answer(
    ctx: Ctx, name: str, csat: int | None, recommend: int | None, temperature: float = 0.0
) -> None:
    ctx.answers.append(
        Answer(run=RUN, episode_id=name, temperature=temperature, csat=csat, recommend=recommend)
    )


@given("these graded visits and their surveys at temperature 0:")
def table(ctx: Ctx, datatable: list[list[str]]) -> None:
    for name, outcome, csat, recommend in datatable[1:]:
        _visit(ctx, name, outcome)
        if csat == "-":
            continue
        if csat == "failed":
            _answer(ctx, name, None, None)
        else:
            _answer(ctx, name, int(csat), int(recommend))


@given(
    parsers.parse(
        'visit "{name}" was asked again at temperature {temperature:f}, answering CSAT {csat:d} '
        "and recommend {recommend:d}"
    )
)
def asked_again(ctx: Ctx, name: str, temperature: float, csat: int, recommend: int) -> None:
    _answer(ctx, name, csat, recommend, temperature)


@given(
    parsers.parse("{count:d} {kind} visits surveyed with CSAT {csat:d} and recommend {recommend:d}")
)
def many(ctx: Ctx, count: int, kind: str, csat: int, recommend: int) -> None:
    outcome = {"resolved": "pass", "unresolved": "fail"}[kind]
    start = len(ctx.visits)
    for index in range(start, start + count):
        name = f"v{index}"
        _visit(ctx, name, outcome)
        _answer(ctx, name, csat, recommend)


def _measured(ctx: Ctx) -> list[Answer]:
    return [a for a in ctx.answers if a.temperature == 0]


@given(parsers.parse("each visit was asked {times:d} times again, answering as it did"))
def as_it_did(ctx: Ctx, times: int) -> None:
    for found in _measured(ctx):
        for _ in range(times):
            _answer(ctx, found.episode_id, found.csat, found.recommend, 0.7)


@given(
    parsers.parse(
        "each visit was asked again answering CSAT {c1:d}, {c2:d} and {c3:d} and recommend "
        "{r1:d}, {r2:d} and {r3:d}"
    )
)
def answering(ctx: Ctx, c1: int, c2: int, c3: int, r1: int, r2: int, r3: int) -> None:
    for found in _measured(ctx):
        for csat, recommend in ((c1, r1), (c2, r2), (c3, r3)):
            _answer(ctx, found.episode_id, csat, recommend, 0.7)


def _graded(name: str, outcome: str) -> EpisodeGraded:
    return EpisodeGraded(
        episode_id=name, agent="kai", department="telecom", task_id=f"t-{name}",
        outcome=outcome,  # type: ignore[arg-type]
        basis=("DB",), checks=(), reported=(), termination="done", governed=True,
        trajectory=f"sha256:{name}",
    )  # fmt: skip


def _surveyed(name: str, run: str, csat: int, temperature: float = 0.0) -> CustomerSurveyed:
    return CustomerSurveyed(
        episode_id=name, department="telecom", task_id=f"t-{name}", episode_run=run,
        csat=csat, recommend=csat * 2, model="m", temperature=temperature,
        survey_digest="sha256:s", prompt_digest="sha256:p",
    )  # fmt: skip


@given(
    parsers.parse('a run "{run}" whose log grades visit "{a}" as "{oa}" and visit "{b}" as "{ob}"')
)
def graded_log(ctx: Ctx, run: str, a: str, oa: str, b: str, ob: str) -> None:
    ctx.logs[run] = [_graded(a, oa), _graded(b, ob)]


@given(
    parsers.parse(
        'a run "{run}" whose log surveys "{a}" of "{ra}" with CSAT {ca:d} and "{b}" of "{rb}" '
        "with CSAT {cb:d}"
    )
)
def survey_log(ctx: Ctx, run: str, a: str, ra: str, ca: int, b: str, rb: str, cb: int) -> None:
    ctx.logs[run] = [_surveyed(a, ra, ca), _surveyed(b, rb, cb)]


@given(
    parsers.parse(
        'a run "{run}" whose log surveys "{a}" of "{ra}" at temperature {t:f} with CSAT {ca:d}'
    )
)
def repeat_log(ctx: Ctx, run: str, a: str, ra: str, t: float, ca: int) -> None:
    ctx.logs[run] = [_surveyed(a, ra, ca, t)]


@when("the gate is read")
def read(ctx: Ctx) -> None:
    ctx.reading = read_gate(tuple(ctx.visits), tuple(ctx.answers))


@when("the gate's inputs are read from the logs and the gate is read")
def read_logs(ctx: Ctx) -> None:
    visits, answers = gate_inputs(ctx.logs)
    ctx.reading = read_gate(visits, answers)


def _reading(ctx: Ctx) -> GateReading:
    assert ctx.reading is not None
    return ctx.reading


def _score(ctx: Ctx, name: str) -> ScoreReading:
    reading = _reading(ctx)
    return reading.csat if name == "CSAT" else reading.recommend


@then(parsers.parse("{name} has no separation"))
def no_separation(ctx: Ctx, name: str) -> None:
    assert _score(ctx, name).separation is None


@then(parsers.parse('{name} fails the gate because "{why}"'))
def fails(ctx: Ctx, name: str, why: str) -> None:
    score = _score(ctx, name)
    assert not score.passed
    assert why in score.why, score.why


@then(parsers.parse("{name} passes the gate"))
def passes(ctx: Ctx, name: str) -> None:
    score = _score(ctx, name)
    assert score.passed, score.why
    assert score.why == ()


@then(
    parsers.parse(
        "it reads {read:d} visits, leaving out {by_grade:d} by their grade and {no_survey:d} for "
        "no answered survey"
    )
)
def counted(ctx: Ctx, read: int, by_grade: int, no_survey: int) -> None:
    reading = _reading(ctx)
    assert (reading.read, reading.left_by_grade, reading.left_no_survey) == (
        read,
        by_grade,
        no_survey,
    )


@then(parsers.parse("{name}'s separation is {value:f}"))
def separation(ctx: Ctx, name: str, value: float) -> None:
    found = _score(ctx, name).separation
    assert found is not None
    assert round(found, 3) == value


@then(parsers.parse("{name}'s spread at the top is {value:f}"))
def spread(ctx: Ctx, name: str, value: float) -> None:
    found = _score(ctx, name).top_share
    assert found is not None
    assert round(found, 3) == value


@then(parsers.parse("{name}'s repeatability is not enough, over {visits:d} visits"))
def not_enough(ctx: Ctx, name: str, visits: int) -> None:
    score = _score(ctx, name)
    assert score.repeatability is None
    assert score.repeat_visits == visits


@then(parsers.parse("{name}'s repeatability is {value:f}, over {visits:d} visits"))
def repeatable(ctx: Ctx, name: str, value: float, visits: int) -> None:
    score = _score(ctx, name)
    assert score.repeatability is not None
    assert round(score.repeatability, 3) == value
    assert score.repeat_visits == visits


@then(parsers.parse('the goal metric is "{metric}"'))
def metric(ctx: Ctx, metric: str) -> None:
    assert _reading(ctx).metric == metric
