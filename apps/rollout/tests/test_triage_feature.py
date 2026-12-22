"""Step definitions for features/triage.feature (design note 044). Offline: a scripted model."""

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.domain import Message, ModelEndpoint, ToolResult, Turn
from habitat_core.episodes import EpisodeSummary
from habitat_core.triage import ChatMessage, Process, TriageReply
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.loop import Proposal
from habitat_rollout.shell.episode import AgentSpec, Opening, run_episode
from habitat_rollout.shell.modules import Step, Usages
from habitat_rollout.shell.ports import Exchange
from habitat_rollout.shell.triage import make_triage

scenarios("triage.feature")

ENDPOINT = ModelEndpoint(
    role="agent.ava.triage", model="openai/qwen3-0.6b", base_url="http://unused", governed=False
)
PROCESSES = (
    Process(label="cancel_order", description="Cancel a pending order"),
    Process(label="inform", description="Answer a question; change nothing"),
    Process(label="transfer", description="Hand the customer to a person"),
)
OPENING: tuple[Turn, ...] = (
    Message(role="agent", content="Hi! How can I help you today?"),
    Message(role="customer", content="I'd like to cancel my pending order, please."),
)


class ScriptedModel:
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.sent: list[tuple[ChatMessage, ...]] = []

    def __call__(
        self, endpoint: ModelEndpoint, messages: tuple[ChatMessage, ...]
    ) -> tuple[str, Mapping[str, object], tuple[str, ...]]:
        self.sent.append(messages)
        usage = {"prompt_tokens": 120, "completion_tokens": 3}
        return self.answer, {endpoint.model: usage}, ()


class Desk:
    async def say(self, content: str) -> Exchange:
        return Exchange(turns=(Message(role="customer", content="Thanks, bye."),), ended=True)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class Tools:
    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        return ToolResult(call_id=call_id, content="ok")


class Ctx:
    def __init__(self) -> None:
        self.model = ScriptedModel("")
        self.response: Any = None
        self.processes: tuple[Process, ...] = ()
        self.steps: list[Step] = []
        self.summary: EpisodeSummary | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("an opening in which the customer asks to cancel an order")
def opening(ctx: Ctx) -> None:
    """The opening is OPENING."""


@given(parsers.parse('a triage model that answers "{answer}"'))
def answers(ctx: Ctx, answer: str) -> None:
    ctx.model = ScriptedModel(answer)


@given(parsers.parse('an episode whose opening carries the processes "{a}", "{b}" and "{c}"'))
def episode_with(ctx: Ctx, a: str, b: str, c: str) -> None:
    assert (a, b, c) == tuple(p.label for p in PROCESSES)
    ctx.processes = PROCESSES


@given("an episode whose opening carries no processes")
def episode_without(ctx: Ctx) -> None:
    ctx.processes = ()


def request(processes: tuple[Process, ...]) -> dict[str, object]:
    return {
        "agent": "ava",
        "instructions": "Choose the process.",
        "processes": [p.model_dump(mode="json") for p in processes],
        "opening": [t.model_dump(mode="json") for t in OPENING],
        "model": ENDPOINT.model_dump(mode="json"),
    }


@when("triage is requested with no processes")
def no_processes(ctx: Ctx) -> None:
    client = TestClient(create_app(complete=ctx.model))
    ctx.response = client.post("/triage", json=request(()))


@when(parsers.parse('triage is requested with the processes "{a}", "{b}" and "{c}"'))
def requested(ctx: Ctx, a: str, b: str, c: str) -> None:
    client = TestClient(create_app(complete=ctx.model))
    ctx.response = client.post("/triage", json=request(PROCESSES))


@when("the episode runs")
def runs(ctx: Ctx) -> None:
    async def decide(step: Step, usage: Usages) -> tuple[Proposal, Usages]:
        ctx.steps.append(step)
        return Proposal(reply="Done."), usage

    agent = AgentSpec(id="ava", name="Ava", role_card="Retail.")
    opened = Opening(policy="Be kind.", tools=(), transcript=OPENING, processes=ctx.processes)
    triage = make_triage(ENDPOINT, None, ctx.processes, ctx.model)
    ctx.summary = asyncio.run(
        run_episode(agent, opened, decide=decide, triage=triage, desk=Desk(), tools=Tools())
    )


@then(parsers.parse("it is refused with status {status:d}"))
def refused(ctx: Ctx, status: int) -> None:
    assert ctx.response.status_code == status
    assert ctx.model.sent == []


def reply(ctx: Ctx) -> TriageReply:
    assert ctx.response.status_code == 200, ctx.response.text
    return TriageReply.model_validate(ctx.response.json())


@then(parsers.parse('the reply\'s label is "{label}"'))
def label(ctx: Ctx, label: str) -> None:
    assert reply(ctx).label == label


@then("the reply carries the raw answer and the call's usage")
def raw_and_usage(ctx: Ctx) -> None:
    found = reply(ctx)
    assert found.raw == ctx.model.answer
    assert [(u.role, u.calls, u.input_tokens) for u in found.usage] == [
        ("agent.ava.triage", 1, 120)
    ]


@then("the model was sent the triage prompt with every label")
def prompt(ctx: Ctx) -> None:
    ((system, user),) = ctx.model.sent
    assert system.content.startswith("Choose the process.")
    assert all(f"- {p.label}: {p.description}" in system.content for p in PROCESSES)
    assert "cancel my pending order" in user.content


@then("the reply has no label")
def no_label(ctx: Ctx) -> None:
    assert reply(ctx).label is None


@then(parsers.parse('resolve\'s intent is "{intent}"'))
def intent(ctx: Ctx, intent: str) -> None:
    assert ctx.steps[0].intent == intent


@then(parsers.parse('the summary\'s intent is "{label}"'))
def summary_intent(ctx: Ctx, label: str) -> None:
    assert ctx.summary is not None
    assert ctx.summary.intent == label
    assert any(u.role == "agent.ava.triage" for u in ctx.summary.usage)


@then("the triage model was not called")
def not_called(ctx: Ctx) -> None:
    assert ctx.model.sent == []


@then("resolve's intent is empty")
def empty_intent(ctx: Ctx) -> None:
    assert ctx.steps[0].intent == ""


def test_the_dspy_completion_returns_text_and_usage() -> None:
    """The live path's adapter: DSPy's LM with OpenAI-style messages, usage and the model
    version that answered (design note 119) from its history."""
    from dspy.utils import DummyLM

    from habitat_rollout.shell.triage import dspy_complete

    lm = DummyLM([{"label": "cancel_order"}])
    complete = dspy_complete(lambda _: lm)
    text, usage, returned = complete(ENDPOINT, (ChatMessage(role="user", content="Hi"),))
    assert "cancel_order" in text
    assert set(usage) == {ENDPOINT.model}
    assert isinstance(usage[ENDPOINT.model], dict)
    assert returned == ("dummy",)
