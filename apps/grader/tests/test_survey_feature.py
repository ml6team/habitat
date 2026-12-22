"""Step definitions for features/survey.feature (design note 175, part A, A3 to A6). Offline:
the desk pack with a customer brief and a fake model route."""

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.domain import CustomerBrief, Message, ModelEndpoint, ToolCall
from habitat_core.episodes import EpisodeRecord
from habitat_core.judging import JudgeRequest
from habitat_core.splits import LOCK_FILE, SplitLock
from habitat_core.survey import Survey, prompt_digest, survey_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import scripted_record

from .desk_pack import DeskEnvironment, DeskSuite, make_desk_workspace

scenarios("survey.feature")

DEMO = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo" / "constitution"
GOAL = "I no longer want my pending order."


class BriefedDesk(DeskEnvironment):
    def brief(self, task_id: str) -> CustomerBrief:
        return CustomerBrief(task_id=task_id, persona="Easy", goal=GOAL)


def briefed_module() -> ModuleType:
    pack = ModuleType("desk_pack")
    pack.environment = lambda domain, options: BriefedDesk()  # type: ignore[attr-defined]
    pack.counterpart = lambda env, task_id, model: None  # type: ignore[attr-defined]
    pack.evaluation = lambda env: DeskSuite()  # type: ignore[attr-defined]
    return pack


@dataclass
class Ctx:
    root: Path
    surveyed: bool = True
    context: GraderContext | None = None
    record: EpisodeRecord | None = None
    answer: str = ""
    failure: str = ""
    calls: list[tuple[ModelEndpoint, JudgeRequest]] = field(default_factory=list)
    response: Any = None
    grades: list[str] = field(default_factory=list)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(root=tmp_path)


def _load(root: Path) -> GraderContext:
    found = load_context(root, importer=lambda _: briefed_module())
    assert isinstance(found, GraderContext), found
    return found


@given("the desk workspace with the survey of the commerce demo")
def workspace(ctx: Ctx) -> None:
    root = make_desk_workspace(ctx.root / "workspace")
    models = root / "models.yaml"
    data = yaml.safe_load(models.read_text("utf-8"))
    data["roles"] = [*data["roles"], "customer.survey"]
    models.write_text(yaml.safe_dump(data, sort_keys=False))
    shutil.copy(DEMO / "survey.yaml", root / "constitution" / "survey.yaml")
    lock = selftest.draw_splits(_load(root))
    assert isinstance(lock, SplitLock)
    (root / "constitution" / LOCK_FILE).write_text(lock.model_dump_json())
    ctx.context = _load(root)
    assert isinstance(ctx.context.survey, Survey)


@given(
    parsers.parse('a graded open visit on task "{task}" whose transcript holds an agent tool call')
)
def visit(ctx: Ctx, task: str) -> None:
    assert ctx.context is not None
    env = ctx.context.departments["desk"].environment
    found = scripted_record(env, "desk", task, (ToolCall(id="c1", name="cancel", arguments={}),))
    said = Message(role="customer", content="Hello, about my order.")
    ctx.record = found.model_copy(update={"transcript": (said, *found.transcript)})


@given(parsers.parse('the model answers "{answer}"'))
def answers_quoted(ctx: Ctx, answer: str) -> None:
    ctx.answer = answer


@given(parsers.parse("the model answers {answer}"))
def answers(ctx: Ctx, answer: str) -> None:
    ctx.answer = answer


@given(parsers.parse('the model\'s route fails with "{failure}"'))
def fails(ctx: Ctx, failure: str) -> None:
    ctx.failure = failure


@given("the workspace has no survey file")
def no_survey(ctx: Ctx) -> None:
    assert ctx.context is not None
    (ctx.context.constitution / "survey.yaml").unlink()
    ctx.context = _load(ctx.context.root)


def _endpoint(role: str, temperature: float | None = None) -> dict[str, object]:
    params: dict[str, object] = {} if temperature is None else {"temperature": temperature}
    return {
        "role": role,
        "model": "openai/survey-model",
        "base_url": "http://gateway.invalid/v1",
        "api_key": "survey-key",
        "params": params,
        "governed": True,
    }


def _post(
    ctx: Ctx,
    record: EpisodeRecord,
    endpoint: dict[str, object],
    temperature: float | None = None,
) -> None:
    assert ctx.context is not None

    def complete(found: ModelEndpoint, request: JudgeRequest) -> str:
        ctx.calls.append((found, request))
        if ctx.failure:
            raise RuntimeError(ctx.failure)
        return ctx.answer

    client = TestClient(create_app(ctx.context, complete=complete))
    body = record.model_dump(mode="json")
    ctx.grades.append(client.post("/grade", json=body).text)
    asked: dict[str, object] = {"episode_id": "e1", "record": body, "endpoint": endpoint}
    if temperature is not None:
        asked["temperature"] = temperature
    ctx.response = client.post("/survey", json=asked)
    ctx.grades.append(client.post("/grade", json=body).text)


@when(parsers.parse('the visit is surveyed with an endpoint of role "{role}"'))
def surveyed(ctx: Ctx, role: str) -> None:
    assert ctx.record is not None
    _post(ctx, ctx.record, _endpoint(role))


@when(
    parsers.parse(
        'the visit is surveyed with an endpoint of role "{role}" at temperature {temperature:f}'
    )
)
def surveyed_at(ctx: Ctx, role: str, temperature: float) -> None:
    assert ctx.record is not None
    _post(ctx, ctx.record, _endpoint(role, temperature))


@when(
    parsers.parse(
        'the visit is surveyed with an endpoint of role "{role}" and a request temperature of '
        "{temperature:f}"
    )
)
def surveyed_request_at(ctx: Ctx, role: str, temperature: float) -> None:
    assert ctx.record is not None
    _post(ctx, ctx.record, _endpoint(role), temperature)


@when(
    parsers.parse('a visit on sealed task "{task}" is surveyed with an endpoint of role "{role}"')
)
def sealed(ctx: Ctx, task: str, role: str) -> None:
    assert ctx.record is not None
    sealed_task = ctx.record.task.model_copy(update={"id": task, "split": "test"})
    _post(ctx, ctx.record.model_copy(update={"task": sealed_task}), _endpoint(role))


def _reply(ctx: Ctx) -> dict[str, Any]:
    assert ctx.response.status_code == 200, ctx.response.text
    return ctx.response.json()


@then("no model is called")
def not_called(ctx: Ctx) -> None:
    assert ctx.calls == []


@then(parsers.parse('the survey failed because "{why}"'))
def failed(ctx: Ctx, why: str) -> None:
    reply = _reply(ctx)
    assert reply.get("answer") is None
    assert reply["reason"] == why


@then("the visit grades as it did before the survey")
def same_grade(ctx: Ctx) -> None:
    before, after = ctx.grades
    assert json.loads(before) == json.loads(after)
    assert json.loads(before)["outcome"] in ("pass", "fail")


@then(
    "the model's input holds no agent tool call, no tool result of the agent's, no verdict "
    "and no gold"
)
def blind(ctx: Ctx) -> None:
    ((_, request),) = ctx.calls
    text = "\n".join(m.content for m in request.messages).lower()
    assert GOAL.lower() in text
    assert "hello, about my order." in text
    for hidden in ("cancel", "outcome", "passed", "verdict", "gold"):
        assert hidden not in text, hidden


@then(parsers.parse('the grader answers 404 naming "{name}"'))
def answers_404(ctx: Ctx, name: str) -> None:
    assert ctx.response.status_code == 404
    assert name in ctx.response.text


@then("the grader answers 403")
def answers_403(ctx: Ctx) -> None:
    assert ctx.response.status_code == 403, ctx.response.text


@then("the survey reads CSAT 4 and recommend 8 with both reasons")
def reads(ctx: Ctx) -> None:
    assert _reply(ctx)["answer"] == {
        "csat": 4, "csat_reason": "Fixed after one retry.",
        "recommend": 8, "recommend_reason": "Quick.",
    }  # fmt: skip


@then("the model was called once, at temperature 0")
def at_zero(ctx: Ctx) -> None:
    ((endpoint, request),) = ctx.calls
    assert endpoint.params["temperature"] == 0
    assert endpoint.role == request.judge == "customer.survey"


@then("the reply names the model, temperature 0, the survey's digest and the prompt's digest")
def named(ctx: Ctx) -> None:
    assert ctx.context is not None
    survey = ctx.context.survey
    assert survey is not None
    reply = _reply(ctx)
    assert reply["model"] == "openai/survey-model"
    assert reply["temperature"] == 0
    assert reply["survey_digest"] == survey_digest(survey)
    assert reply["prompt_digest"] == prompt_digest(survey)


@then("the grader refuses the request as invalid")
def invalid(ctx: Ctx) -> None:
    assert ctx.response.status_code == 422, ctx.response.text


@then(parsers.parse("the model was called once, at temperature {temperature:f}"))
def at_temperature(ctx: Ctx, temperature: float) -> None:
    ((endpoint, request),) = ctx.calls
    assert endpoint.params["temperature"] == temperature
    assert endpoint.role == request.judge == "customer.survey"


@then(parsers.parse("the reply names temperature {temperature:f}"))
def names_temperature(ctx: Ctx, temperature: float) -> None:
    assert _reply(ctx)["temperature"] == temperature
