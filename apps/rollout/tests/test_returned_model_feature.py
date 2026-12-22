"""Step definitions for features/returned_model.feature (design note 119). Offline: a model
stand-in on this machine answers as the given model versions; DSPy and LiteLLM make real HTTP
calls to it, as they do to the gateway. The episode runs triage once and resolve twice."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from habitat_core.domain import Message, ModelEndpoint, ToolResult
from habitat_core.episodes import EpisodeSummary
from habitat_core.triage import Process
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import EpisodeRequest, serve_episode
from habitat_rollout.shell.episode import AgentSpec, Opening
from habitat_rollout.shell.modules import language_model
from habitat_rollout.shell.ports import Exchange
from habitat_rollout.shell.triage import dspy_complete

from .model_server import ModelServer, serving

scenarios("returned_model.feature")

TRIAGE = "agent.ava.triage"
RESOLVE = "agent.ava.resolve"
PROCESSES = (
    Process(label="renew", description="Renew a loan."),
    Process(label="inform", description="Answer a question."),
)


class Ctx:
    def __init__(self) -> None:
        self.server = ModelServer()
        self.summary: EpisodeSummary | None = None


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    with serving(found.server):
        yield found


@given(parsers.re(r'a model stand-in that answers as "(?P<version>[^"]+)"'))
def answers_as(ctx: Ctx, version: str) -> None:
    ctx.server.versions = [version]


@given(
    parsers.re(
        r'a model stand-in that answers as "(?P<first>[^"]+)" and then as "(?P<second>[^"]+)"'
    )
)
def answers_as_two(ctx: Ctx, first: str, second: str) -> None:
    ctx.server.versions = [first, second]


class Desk:
    """A customer who asks one more thing and then ends: resolve is called twice."""

    def __init__(self) -> None:
        self.said = 0

    async def say(self, content: str) -> Exchange:
        self.said += 1
        words = "One more thing." if self.said == 1 else "Thanks."
        return Exchange(turns=(Message(role="customer", content=words),), ended=self.said > 1)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class Tools:
    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        return ToolResult(call_id=call_id, content="ok")


@asynccontextmanager
async def fake_session(_: EpisodeRequest) -> AsyncIterator[tuple[Desk, Tools]]:
    yield Desk(), Tools()


def endpoint(ctx: Ctx, role: str, model: str) -> ModelEndpoint:
    params: dict[str, JsonValue] = {"temperature": 0}
    return ModelEndpoint(
        role=role, model=model, base_url=ctx.server.url, params=params, governed=False
    )


@when("an episode runs")
def episode(ctx: Ctx) -> None:
    request = EpisodeRequest(
        session_id="s1",
        env_url="http://env",
        mcp_url="http://mcp",
        agent=AgentSpec(id="ava", name="Ava", role_card="An agent."),
        opening=Opening(
            policy="Be kind.",
            tools=(),
            transcript=(Message(role="customer", content="I want to renew a loan."),),
            processes=PROCESSES,
        ),
        models={
            "triage": endpoint(ctx, TRIAGE, "openai/stub-triage"),
            "resolve": endpoint(ctx, RESOLVE, "openai/stub-agent"),
        },
    )
    complete = dspy_complete(language_model)
    ctx.summary = asyncio.run(serve_episode(request, complete, None, fake_session))


def returned(ctx: Ctx) -> dict[str, tuple[str, ...]]:
    """Each role's returned model versions, after an episode that ran to its end."""
    assert ctx.summary is not None
    assert ctx.summary.error == "", ctx.summary.error
    return {usage.role: usage.returned_models for usage in ctx.summary.usage}


@then(parsers.parse('each role\'s usage names the returned model "{version}"'))
def each_role_names(ctx: Ctx, version: str) -> None:
    assert returned(ctx) == {TRIAGE: (version,), RESOLVE: (version,)}


@then("the role's usage names both returned models")
def role_names_both(ctx: Ctx) -> None:
    # Per model asked for, the stand-in answers first as one version, then as the other:
    # triage is answered once, resolve twice, by both versions in the order they answered.
    first, second = ctx.server.versions
    assert returned(ctx) == {TRIAGE: (first,), RESOLVE: (first, second)}
