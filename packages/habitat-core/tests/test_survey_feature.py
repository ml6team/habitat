"""Step definitions for features/survey.feature (design note 175, part A, A3 to A5)."""

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import sha256_hex
from habitat_core.domain import CustomerBrief, Message, ToolCall, ToolResult, Turn
from habitat_core.events import CustomerSurveyed
from habitat_core.problems import Problems
from habitat_core.survey import (
    Survey,
    SurveyAnswer,
    SurveyResult,
    SurveyView,
    parse_survey,
    prompt_digest,
    survey_digest,
    survey_problems,
    survey_prompt,
    survey_request,
    survey_view,
    surveyable,
    surveyed,
)

scenarios("survey.feature")

DEMO = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo" / "constitution"
ROLES = ("customer.telecom", "customer.survey", "judge.quality")


@dataclass
class Ctx:
    data: dict[str, Any] = field(default_factory=dict)
    survey: Survey | None = None
    transcript: list[Turn] = field(default_factory=list)
    brief: CustomerBrief | None = None
    view: SurveyView | None = None
    text: str = ""
    parsed: SurveyAnswer | str | None = None
    found: Survey | Problems | None = None
    error: str = ""
    offered: bool | None = None
    event: CustomerSurveyed | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _survey(ctx: Ctx) -> Survey:
    assert ctx.survey is not None
    return ctx.survey


@given("the survey of the commerce demo")
def demo(ctx: Ctx) -> None:
    ctx.data = cast(dict[str, Any], yaml.safe_load((DEMO / "survey.yaml").read_text("utf-8")))
    found = survey_problems(ctx.data, ROLES)
    assert isinstance(found, Survey), found
    ctx.survey = found


# --- Answers ---------------------------------------------------------------------------------


@when(parsers.parse("the customer answers {answer}"))
def answers(ctx: Ctx, answer: str) -> None:
    ctx.parsed = parse_survey(answer)


@then(parsers.parse('the survey failed because "{why}"'))
def failed(ctx: Ctx, why: str) -> None:
    assert ctx.parsed == why


@then("it holds no score")
def no_score(ctx: Ctx) -> None:
    assert not isinstance(ctx.parsed, SurveyAnswer)


@then(
    parsers.parse(
        'the survey reads CSAT {csat:d} because "{csat_reason}" and recommend {recommend:d} '
        'because "{recommend_reason}"'
    )
)
def reads(ctx: Ctx, csat: int, csat_reason: str, recommend: int, recommend_reason: str) -> None:
    assert ctx.parsed == SurveyAnswer(
        csat=csat, csat_reason=csat_reason, recommend=recommend, recommend_reason=recommend_reason
    )


# --- The view --------------------------------------------------------------------------------


@given("a telecom visit whose transcript holds, in order:")
def transcript(ctx: Ctx, datatable: list[list[str]]) -> None:
    _, *rows = datatable
    calls: list[str] = []
    for kind, side, content in rows:
        if kind == "message":
            ctx.transcript.append(Message(role=side, content=content))  # type: ignore[arg-type]
        elif kind == "call":
            name, _, arguments = content.partition(" ")
            calls.append(f"c{len(calls)}")
            ctx.transcript.append(
                ToolCall(id=calls[-1], name=name, arguments=json.loads(arguments), side=side)  # type: ignore[arg-type]
            )
        else:
            ctx.transcript.append(ToolResult(call_id=calls[-1], content=content))


@given(
    parsers.parse(
        'the customer\'s brief says the reason "{reason}", the persona "{persona}" and the '
        'manner "{manner}"'
    )
)
def brief(ctx: Ctx, reason: str, persona: str, manner: str) -> None:
    ctx.brief = CustomerBrief(task_id="t1", persona=persona, goal=reason, manner=manner)


@when("its survey's input is built")
def built(ctx: Ctx) -> None:
    assert ctx.brief is not None
    ctx.view = survey_view("e1", "telecom", "t1", ctx.brief, tuple(ctx.transcript))
    request = survey_request(_survey(ctx), ctx.view)
    ctx.text = "\n".join(m.content for m in request.messages)


@then("the input holds the reason, the persona and the manner")
def holds_brief(ctx: Ctx) -> None:
    assert ctx.brief is not None
    for part in (ctx.brief.goal, ctx.brief.persona, ctx.brief.manner):
        assert part in ctx.text


@then(parsers.parse('it holds the messages "{a}", "{b}" and "{c}"'))
def holds_messages(ctx: Ctx, a: str, b: str, c: str) -> None:
    for message in (a, b, c):
        assert message in ctx.text


@then(parsers.parse('it holds the customer\'s call "{name}" and its result "{result}"'))
def holds_call(ctx: Ctx, name: str, result: str) -> None:
    assert name in ctx.text
    assert result in ctx.text


@then(parsers.parse('it holds no "{a}", no "{b}" and no "{c}"'))
def holds_none(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert ctx.view is not None
    shown = ctx.view.model_dump_json()
    for hidden in (a, b, c):
        assert hidden not in ctx.text
        assert hidden not in shown


@then(
    "the input's fields are only the episode, the department, the task, the brief and the "
    "conversation"
)
def fields(ctx: Ctx) -> None:
    assert set(SurveyView.model_fields) == {
        "episode_id", "department", "task_id", "brief", "conversation",
    }  # fmt: skip


# --- The file --------------------------------------------------------------------------------


def _changed(data: dict[str, Any], change: str) -> dict[str, Any]:
    changed = json.loads(json.dumps(data))
    if change.startswith("the role "):
        changed["role"] = change.removeprefix("the role ").strip('"')
    elif change == "a csat scale of 0 to 5":
        changed["csat"]["low"] = 0
    elif change == "a recommend scale of 1 to 10":
        changed["recommend"]["low"] = 1
    elif change == "no recommend question":
        del changed["recommend"]
    else:
        raise AssertionError(f"unknown change: {change}")
    return changed


@when(parsers.parse("the survey file holds {change}"))
def file_holds(ctx: Ctx, change: str) -> None:
    ctx.found = survey_problems(_changed(ctx.data, change), ROLES)


@then(parsers.parse('it is refused naming "{file}" and "{why}"'))
def refused(ctx: Ctx, file: str, why: str) -> None:
    assert isinstance(ctx.found, tuple), ctx.found
    assert ctx.found
    rendered = " ".join(p.render() for p in ctx.found)
    assert file in rendered
    assert why in rendered


# --- Digests ---------------------------------------------------------------------------------


@then("the survey's digest changes when a question's words change")
def digest_changes(ctx: Ctx) -> None:
    survey = _survey(ctx)
    reworded = survey.model_copy(
        update={"csat": survey.csat.model_copy(update={"words": "How was it, from 1 to 5?"})}
    )
    assert survey_digest(reworded) != survey_digest(survey)
    assert survey_digest(survey) == survey_digest(survey.model_copy())


@then("the prompt's digest is the digest of the survey's instructions")
def prompt_is(ctx: Ctx) -> None:
    survey = _survey(ctx)
    assert prompt_digest(survey) == "sha256:" + sha256_hex(survey_prompt(survey))


# --- The event -------------------------------------------------------------------------------

EVENT_CONTENT: dict[str, dict[str, object]] = {
    "CSAT 4 and no recommend": {"csat": 4},
    "CSAT 4, recommend 8 and a reason": {"csat": 4, "recommend": 8, "reason": "no answer"},
    "no score and no reason": {},
    "CSAT 6 and recommend 8": {"csat": 6, "recommend": 8},
}


@when(parsers.parse("a survey event is built with {content}"))
def event_built(ctx: Ctx, content: str) -> None:
    base = {
        "episode_id": "e1", "department": "telecom", "task_id": "t1", "model": "m",
        "temperature": 0, "survey_digest": "sha256:a", "prompt_digest": "sha256:b",
    }  # fmt: skip
    try:
        CustomerSurveyed.model_validate({**base, **EVENT_CONTENT[content]})
    except ValidationError as error:
        ctx.error = str(error)


@then(parsers.parse('it is refused because "{why}"'))
def event_refused(ctx: Ctx, why: str) -> None:
    assert why in ctx.error


COUNTERPARTS = {
    "a person": "human",
    "a replay": "replay",
    "absent": "none",
    "a simulator": "simulator",
}


@when(
    parsers.parse("a visit whose customer is {customer} on a {split} task is offered to the survey")
)
def offered(ctx: Ctx, customer: str, split: str) -> None:
    from habitat_core.domain import TaskRef
    from habitat_core.episodes import EpisodeRecord

    record = EpisodeRecord(
        session_id="s1", task=TaskRef(id="t1", department="telecom", split=split),  # type: ignore[arg-type]
        pack="tau", domain="telecom", seed=0, counterpart=COUNTERPARTS[customer],  # type: ignore[arg-type]
        transcript=(), calls=(), initial="a", final="a", termination="customer_stop",
    )  # fmt: skip
    ctx.offered = surveyable(record)


@then(parsers.re(r"it is (?P<surveyed_or_not>surveyed|not surveyed)$"))
def is_surveyed(ctx: Ctx, surveyed_or_not: str) -> None:
    assert ctx.offered is (surveyed_or_not == "surveyed")


@when(
    parsers.parse(
        'the answer CSAT {csat:d} and recommend {recommend:d} for episode "{episode}" of run '
        '"{run}" is recorded in a backfill'
    )
)
def recorded(ctx: Ctx, csat: int, recommend: int, episode: str, run: str) -> None:
    survey = _survey(ctx)
    answer = SurveyAnswer(csat=csat, csat_reason="a", recommend=recommend, recommend_reason="b")
    result = SurveyResult(
        answer=answer, model="openai/m", temperature=0,
        survey_digest=survey_digest(survey), prompt_digest=prompt_digest(survey),
    )  # fmt: skip
    ctx.event = surveyed(episode, "telecom", "t1", result, episode_run=run)


@then(
    parsers.parse(
        "the event holds CSAT {csat:d}, recommend {recommend:d}, the model, temperature 0 and "
        "both digests"
    )
)
def event_holds(ctx: Ctx, csat: int, recommend: int) -> None:
    survey = _survey(ctx)
    assert ctx.event is not None
    assert (ctx.event.csat, ctx.event.recommend) == (csat, recommend)
    assert (ctx.event.csat_reason, ctx.event.recommend_reason) == ("a", "b")
    assert (ctx.event.model, ctx.event.temperature) == ("openai/m", 0)
    assert ctx.event.survey_digest == survey_digest(survey)
    assert ctx.event.prompt_digest == prompt_digest(survey)


@then(parsers.parse('it names the episode\'s run "{run}"'))
def names_run(ctx: Ctx, run: str) -> None:
    assert ctx.event is not None
    assert ctx.event.episode_run == run
