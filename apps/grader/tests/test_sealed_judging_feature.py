"""Step definitions for features/sealed_judging.feature (design note 079). Offline: the fake
env runtime and rollout of the sealed gate's tests, scripted judges or a fake model route."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.domain import ModelEndpoint
from habitat_core.judging import JudgeRequest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.api import create_app

from .test_sealed_gate_feature import Ctx, loaded, request

scenarios("sealed_judging.feature")

COMPLETION = {
    "version": 0,
    "name": "completion",
    "title": "Task completion",
    "judge": "judge.completion",
    "criteria": ["The request was handled end to end."],
}
QUALITY = {**COMPLETION, "name": "quality", "title": "Work quality", "judge": "judge.quality"}


class JudgeCtx(Ctx):
    def __init__(self, root: Path) -> None:
        super().__init__(root)
        self.rubrics: list[dict[str, object]] = []
        self.judges: dict[str, object] | None = None
        self.calls: list[tuple[ModelEndpoint, JudgeRequest]] = []
        self.model_answer = ""


@pytest.fixture
def ctx(tmp_path: Path) -> JudgeCtx:
    return JudgeCtx(tmp_path)


def endpoint(role: str) -> dict[str, object]:
    return {
        "role": role,
        "model": f"openai/{role}",
        "base_url": "http://gateway.invalid/v1",
        "api_key": "judge-key",
        "governed": True,
    }


@given(parsers.parse('a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"'))
def workspace(ctx: JudgeCtx) -> None:
    pass


@given("a candidate that passes every sealed task and an incumbent that passes none")
def arms(ctx: JudgeCtx) -> None:
    """The fake rollout cancels the order for the candidate's context only."""


@given("rubrics for completion and quality in the grader's constitution")
def both_rubrics(ctx: JudgeCtx) -> None:
    ctx.rubrics = [COMPLETION, QUALITY]


@given("a completion rubric only in the grader's constitution")
def completion_only(ctx: JudgeCtx) -> None:
    ctx.rubrics = [COMPLETION]


@given(
    "scripted judges that score completion 1.0 on passed episodes and 0.0 on failed ones, and "
    "quality 0.5"
)
def scripted(ctx: JudgeCtx) -> None:
    # The candidate's conversation holds its cancel call; the incumbent's does not. The judge
    # sees the conversation, never the verdict.
    ctx.judges = {
        "scripted": {
            "version": 0,
            "answers": [
                {"rubric": "completion", "contains": "called cancel",
                 "answer": '{"score": 1, "feedback": "SEALED-FEEDBACK cancelled"}'},
                {"rubric": "completion", "answer": '{"score": 0, "feedback": "SEALED-FEEDBACK"}'},
                {"rubric": "quality", "answer": '{"score": 0.5, "feedback": "SEALED-FEEDBACK"}'},
            ],
        }
    }  # fmt: skip


@given(parsers.parse('scripted judges that answer every rubric with "{text}"'))
def scripted_unsure(ctx: JudgeCtx, text: str) -> None:
    ctx.judges = {
        "scripted": {
            "version": 0,
            "answers": [
                {"rubric": "completion", "answer": text},
                {"rubric": "quality", "answer": text},
            ],
        }
    }


@given(parsers.parse("judge endpoints whose model answers '{answer}'"))
def endpoints(ctx: JudgeCtx, answer: str) -> None:
    ctx.model_answer = answer
    ctx.judges = {
        "endpoints": {
            "completion": endpoint("judge.completion"),
            "quality": endpoint("judge.quality"),
        }
    }


def write_rubrics(ctx: JudgeCtx) -> None:
    grader = loaded(ctx)
    directory = grader.constitution / "judges"
    directory.mkdir(parents=True, exist_ok=True)
    for rubric in ctx.rubrics:
        (directory / f"{rubric['name']}.yaml").write_text(yaml.safe_dump(rubric))


def post(ctx: JudgeCtx, body: dict[str, object]) -> None:
    write_rubrics(ctx)

    def complete(found: ModelEndpoint, judged: JudgeRequest) -> str:
        ctx.calls.append((found, judged))
        return ctx.model_answer

    app = create_app(
        loaded_with_rubrics(ctx),
        sealed_token=ctx.token,
        sealed_dir=ctx.root / "sealed",
        http=lambda: httpx.Client(transport=httpx.MockTransport(ctx.services.handle)),
        complete=complete,
    )
    ctx.response = TestClient(app).post("/gate/sealed", json=body)


def loaded_with_rubrics(ctx: JudgeCtx) -> Any:
    from habitat_grader.shell.context import GraderContext, load_context

    from .desk_pack import module

    found = load_context(ctx.root / "workspace", importer=lambda _: module())
    assert isinstance(found, GraderContext), found
    return found


@when("the grader runs the sealed evidence with the judges")
def runs_judged(ctx: JudgeCtx) -> None:
    assert ctx.judges is not None
    post(ctx, request(judges=ctx.judges))


@when("the grader runs the sealed evidence")
def runs_plain(ctx: JudgeCtx) -> None:
    post(ctx, request())


def arm(ctx: JudgeCtx, name: str) -> dict[str, Any]:
    assert ctx.response.status_code == 200, ctx.response.text
    return ctx.response.json()["pooled"][name]


@then(
    parsers.parse(
        "the candidate's completion is {candidate:g} and the incumbent's is {incumbent:g}"
    )
)
def completions(ctx: JudgeCtx, candidate: float, incumbent: float) -> None:
    assert arm(ctx, "candidate")["completion"] == candidate
    assert arm(ctx, "incumbent")["completion"] == incumbent


@then(parsers.parse("both arms' quality is {value:g}"))
def qualities(ctx: JudgeCtx, value: float) -> None:
    assert arm(ctx, "candidate")["quality"] == value
    assert arm(ctx, "incumbent")["quality"] == value


@then(parsers.parse("both arms' completion is {value:g}"))
def both_completions(ctx: JudgeCtx, value: float) -> None:
    assert arm(ctx, "candidate")["completion"] == value
    assert arm(ctx, "incumbent")["completion"] == value


@then("no sealed task id, digest, transcript or judge feedback appears in the answer")
def nothing_per_episode(ctx: JudgeCtx) -> None:
    text = ctx.response.text
    for secret in ("s1", "s2", "s3", "sha256:", "cancel", "SEALED-FEEDBACK", "feedback"):
        assert secret not in text, secret


@then("neither arm has a completion or a quality")
def unjudged(ctx: JudgeCtx) -> None:
    for name in ("candidate", "incumbent"):
        found = arm(ctx, name)
        assert "completion" not in found
        assert "quality" not in found


@then("neither arm has a quality")
def no_quality(ctx: JudgeCtx) -> None:
    for name in ("candidate", "incumbent"):
        assert "quality" not in arm(ctx, name)


@then(
    "every judge call named the rubric's judge role and carried the episode's view, not its grade"
)
def judge_calls(ctx: JudgeCtx) -> None:
    assert len(ctx.calls) == 2 * 2 * 3 * 3  # rubrics x arms x tasks x repeats
    for found, judged in ctx.calls:
        assert found.role == judged.judge == f"judge.{judged.rubric}"
        user = judged.messages[1].content
        assert "Policy:\nCancel the pending order." in user
        dumped = json.dumps(judged.model_dump(mode="json"))
        assert "pass" not in dumped.lower().replace("passed", "")
        assert "gold" not in dumped.lower()


# --- Design note 097: only the rubric's judge role, every call marked sealed -----------------


@given(
    parsers.parse(
        'judge endpoints for "{completion}" on completion and "{quality}" on quality, whose '
        "model answers '{answer}'"
    )
)
def other_roles(ctx: JudgeCtx, completion: str, quality: str, answer: str) -> None:
    ctx.model_answer = answer
    ctx.judges = {"endpoints": {"completion": endpoint(completion), "quality": endpoint(quality)}}


@then("no judge call was made")
def no_calls(ctx: JudgeCtx) -> None:
    assert ctx.calls == []


@then("every judge call carried the sealed header")
def calls_marked(ctx: JudgeCtx) -> None:
    from habitat_core.traces import is_sealed

    assert ctx.calls
    for found, _ in ctx.calls:
        assert is_sealed(found), found.params


def test_tau_complete_sends_the_request_through_the_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The live judge route (note 079): the request's two messages through tau2's LiteLLM
    call, to the endpoint's address with its key and every parameter the route sets."""
    from habitat_core.judging import JudgeMessage
    from tau2.data_model.message import AssistantMessage
    from tau2.utils import llm_utils

    from habitat_grader.shell.judging import tau_complete

    seen: dict[str, Any] = {}

    def generate(model: str, messages: list[Any], **kwargs: Any) -> AssistantMessage:
        seen.update(model=model, messages=messages, **kwargs)
        return AssistantMessage(role="assistant", content='{"score": 1, "feedback": "ok"}')

    monkeypatch.setattr(llm_utils, "generate", generate)
    found = ModelEndpoint.model_validate(
        {
            **endpoint("judge.completion"),
            "params": {"temperature": 0, "allowed_openai_params": ["reasoning_effort"]},
        }
    )
    request = JudgeRequest(
        rubric="completion",
        rubric_digest="sha256:d",
        judge="judge.completion",
        messages=(
            JudgeMessage(role="system", content="Judge it."),
            JudgeMessage(role="user", content="The episode."),
        ),
    )
    assert tau_complete(found, request) == '{"score": 1, "feedback": "ok"}'
    assert seen["model"] == "openai/judge.completion"
    assert (seen["api_base"], seen["api_key"], seen["temperature"]) == (
        "http://gateway.invalid/v1",
        "judge-key",
        0,
    )
    assert seen["allowed_openai_params"] == ["reasoning_effort"]
    assert [m.content for m in seen["messages"]] == ["Judge it.", "The episode."]
