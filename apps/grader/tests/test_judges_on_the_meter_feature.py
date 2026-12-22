"""Step definitions for features/judges_on_the_meter.feature (design note 103). Offline: the
judges' model is a stand-in gateway on this machine, reached through the grader's own judge
route (tau2's LiteLLM call), that answers as scripted and keeps every request's headers;
sealed episodes come from the fake env runtime and rollout of the sealed gate's tests."""

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.domain import ModelEndpoint
from habitat_core.judging import JudgeRubrics, JudgeView, Rubric, SealedJudges
from habitat_core.traces import METER_HEADER, SEALED_HEADER, metered_endpoint
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.judging import Judged, judge_sealed, judging_stopped, tau_complete

from .desk_pack import SEALED, module
from .judge_server import BUDGET_SPENT, THROTTLED, JudgeServer, serving
from .test_sealed_gate_feature import Ctx, loaded, request

scenarios("judges_on_the_meter.feature")

COMPLETION = {
    "version": 0,
    "name": "completion",
    "title": "Task completion",
    "judge": "judge.completion",
    "criteria": ["The request was handled end to end."],
}
RUBRICS = JudgeRubrics(rubrics=(Rubric.model_validate(COMPLETION),))


class MeterCtx(Ctx):
    def __init__(self, root: Path, gateway: JudgeServer) -> None:
        super().__init__(root)
        self.repeats = 1
        self.gateway = gateway
        self.judges = SealedJudges(endpoints={"completion": judge_endpoint(gateway.url)})
        self.view = view("ep0")
        self.body: dict[str, object] = {}
        self.judged: dict[str, Judged] = {}
        self.slept: list[float] = []


@pytest.fixture
def ctx(tmp_path: Path) -> Iterator[MeterCtx]:
    with serving(JudgeServer()) as gateway:
        yield MeterCtx(tmp_path, gateway)


def judge_endpoint(url: str) -> ModelEndpoint:
    return ModelEndpoint(
        role="judge.completion",
        model="openai/judge.completion",
        base_url=url,
        api_key="judge-key",
        governed=True,
    )


def view(episode: str) -> JudgeView:
    return JudgeView(
        episode_id=episode,
        agent="robin",
        department="desk",
        task_id="v1",
        split="validation",
        policy="Cancel the pending order.",
        conversation=("Customer: Cancel my order, please.", "Agent called cancel({})"),
        termination="agent_closed",
    )


def with_rubrics(ctx: MeterCtx) -> GraderContext:
    """The sealed gate's workspace with a completion rubric in the grader's constitution."""
    directory = loaded(ctx).constitution / "judges"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "completion.yaml").write_text(yaml.safe_dump(COMPLETION))
    found = load_context(ctx.root / "workspace", importer=lambda _: module())
    assert isinstance(found, GraderContext), found
    return found


# --- Given ---------------------------------------------------------------------------------


@given(
    parsers.parse(
        'a judging request for episode "{episode}" whose judge endpoint control tagged "{tag}"'
    )
)
def tagged_judging(ctx: MeterCtx, episode: str, tag: str) -> None:
    ctx.view = view(episode)
    ctx.judges = SealedJudges(
        endpoints={"completion": metered_endpoint(judge_endpoint(ctx.gateway.url), tag)}
    )


@given(parsers.parse('a sealed measurement request tagged "{tag}" with judging on'))
def judged_measurement(ctx: MeterCtx, tag: str) -> None:
    endpoints = {"completion": judge_endpoint(ctx.gateway.url).model_dump(mode="json")}
    ctx.body = request("measure", meter=tag, judges={"endpoints": endpoints})


@given("a judge whose model the gateway answers 429 with the budget marker")
def budget_spent(ctx: MeterCtx) -> None:
    ctx.gateway.statuses = [429]
    ctx.gateway.refusal = BUDGET_SPENT


@given("a judge whose model the gateway answers 429 without the budget marker once, then answers")
def throttled_once(ctx: MeterCtx) -> None:
    ctx.gateway.statuses = [429, 200]
    ctx.gateway.refusal = THROTTLED


@given("a judge whose model the gateway answers 503 once, then answers")
def unavailable_once(ctx: MeterCtx) -> None:
    ctx.gateway.statuses = [503, 200]
    ctx.gateway.refusal = {"error": {"message": "upstream call failed", "code": 503}}


# --- When ----------------------------------------------------------------------------------


def judge(ctx: MeterCtx) -> None:
    ctx.judged = judge_sealed(RUBRICS, ctx.judges, ctx.view, tau_complete, sleep=ctx.slept.append)


@when("the grader judges the episode")
def judges_the_episode(ctx: MeterCtx) -> None:
    judge(ctx)


@when("the grader judges an episode")
def judges_an_episode(ctx: MeterCtx) -> None:
    judge(ctx)


@when("the grader judges a sealed episode")
def judges_sealed(ctx: MeterCtx) -> None:
    app = create_app(
        with_rubrics(ctx),
        sealed_token=ctx.token,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
        complete=tau_complete,
    )
    ctx.response = TestClient(app).post("/gate/sealed", json=ctx.body)


# --- Then ----------------------------------------------------------------------------------


@then(parsers.parse('every judge call sent the tag "{tag}"'))
def sent_tag(ctx: MeterCtx, tag: str) -> None:
    assert ctx.gateway.headers
    assert all(found.get(METER_HEADER) == tag for found in ctx.gateway.headers)


@then(parsers.parse('every judge call sent the tag "{tag}" and the sealed mark'))
def sent_tag_and_mark(ctx: MeterCtx, tag: str) -> None:
    assert ctx.response.status_code == 200, ctx.response.text
    # One call per sealed episode: the completion rubric, both arms, every task, one repeat.
    assert ctx.gateway.received == len(SEALED) * 2 * ctx.repeats
    for found in ctx.gateway.headers:
        assert found.get(METER_HEADER) == tag
        assert found.get(SEALED_HEADER) == "true"


@then("the call was made once")
def made_once(ctx: MeterCtx) -> None:
    assert ctx.gateway.received == 1
    assert ctx.slept == []


@then(parsers.parse('the episode\'s judging is incomplete with the cause "{cause}"'))
def incomplete(ctx: MeterCtx, cause: str) -> None:
    stopped = judging_stopped(ctx.judged)
    assert stopped is not None
    assert stopped.startswith(f"{cause}:"), stopped


@then("no score was given for that rubric")
def no_score(ctx: MeterCtx) -> None:
    assert not isinstance(ctx.judged.get("completion"), float)


@then("the judge's score is given")
def scored(ctx: MeterCtx) -> None:
    assert ctx.judged == {"completion": 0.8}
    assert ctx.gateway.received == 2
    assert len(ctx.slept) == 1
    assert judging_stopped(ctx.judged) is None


def test_b103_5_a_sealed_request_whose_judge_meets_a_spent_budget_stops(tmp_path: Path) -> None:
    """The feature's "the run stops", in the grader: the sealed request answers 409 naming
    `gateway_budget`, never evidence whose means leave the unjudged episode out."""
    with serving(JudgeServer(statuses=[429], refusal=BUDGET_SPENT)) as gateway:
        ctx = MeterCtx(tmp_path, gateway)
        judged_measurement(ctx, "run-a/measure/-")
        judges_sealed(ctx)
    assert ctx.response.status_code == 409, ctx.response.text
    assert ctx.response.json()["detail"].startswith("gateway_budget: ")
