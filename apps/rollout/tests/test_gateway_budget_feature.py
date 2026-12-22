"""Step definitions for features/gateway_budget.feature (design note 103). Offline: a single
call is a scripted stand-in whose waits are recorded, not slept; an episode's model is a model
server on this machine, so DSPy and LiteLLM report the gateway's refusal as they would."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from habitat_core.domain import Message, ModelEndpoint, ToolResult
from habitat_core.episodes import (
    GATEWAY_BUDGET_ERROR,
    EpisodeSummary,
    budget_summary,
    transient_summary,
)
from habitat_core.pacing import Backoff
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import EpisodeRequest, serve_episode
from habitat_rollout.shell.calls import GatewayBudgetError, timed
from habitat_rollout.shell.episode import AgentSpec, Opening
from habitat_rollout.shell.ports import Exchange

from .model_server import BUDGET_SPENT, ModelServer, serving

scenarios("gateway_budget.feature")

ROLE = "agent.ava.resolve"
ANSWER = "How can I help?"


class RateLimitError(Exception):
    """What LiteLLM raises for HTTP 429: its status, and the gateway's answer in its text."""

    status_code = 429


# LiteLLM's text for agentgateway's two 429s (spike 01): throttling, and a key past its budget.
THROTTLED = "litellm.RateLimitError: RateLimitError: OpenAIException - slow down"
SPENT = "litellm.RateLimitError: RateLimitError: OpenAIException - token budget exceeded"


class Ctx:
    def __init__(self) -> None:
        self.answers: list[str | RateLimitError] = []
        self.made = 0
        self.waits: list[float] = []
        self.backoff: Backoff | None = None
        self.value: str | None = None
        self.error: BaseException | None = None
        self.server = ModelServer()
        self.summary: EpisodeSummary | None = None


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    with serving(found.server):
        yield found


@given("a model call that the gateway answers 429 with the budget marker")
def spent(ctx: Ctx) -> None:
    ctx.answers = [RateLimitError(SPENT)]


@given("a model call that the gateway answers 429 without the budget marker twice, then answers")
def throttled_twice(ctx: Ctx) -> None:
    ctx.answers = [RateLimitError(THROTTLED), RateLimitError(THROTTLED), ANSWER]


@given(parsers.parse("a backoff of {attempts:d} attempts"))
def with_backoff(ctx: Ctx, attempts: int) -> None:
    ctx.backoff = Backoff(attempts=attempts, base=0.01, factor=2, cap=0.05, jitter=0)


@when("the call is made")
def call_made(ctx: Ctx) -> None:
    def call() -> str:
        answer = ctx.answers[min(ctx.made, len(ctx.answers) - 1)]
        ctx.made += 1
        if isinstance(answer, RateLimitError):
            raise answer
        return answer

    async def record(seconds: float) -> None:
        ctx.waits.append(seconds)

    try:
        ctx.value, _ = asyncio.run(timed(call, ctx.backoff, role=ROLE, sleep=record))
    except GatewayBudgetError as error:
        ctx.error = error


@then("it was made once")
def made_once(ctx: Ctx) -> None:
    assert (ctx.made, ctx.waits) == (1, [])


@then("it fails with a gateway budget error naming the role")
def fails_on_budget(ctx: Ctx) -> None:
    assert isinstance(ctx.error, GatewayBudgetError)
    assert ROLE in str(ctx.error)
    assert type(ctx.error).__name__ == GATEWAY_BUDGET_ERROR


@then(parsers.parse("it was made {n:d} times with backoff waits between them"))
def made_with_waits(ctx: Ctx, n: int) -> None:
    assert ctx.made == n
    assert ctx.waits == pytest.approx([0.01, 0.02])


@then("it answers")
def answers(ctx: Ctx) -> None:
    assert (ctx.value, ctx.error) == (ANSWER, None)


@given("an agent whose second model call the gateway answers 429 with the budget marker")
def second_call_spent(ctx: Ctx) -> None:
    ctx.server.statuses = [200, 429]
    ctx.server.refusal = BUDGET_SPENT
    ctx.backoff = Backoff(attempts=5, base=0.01, factor=2, cap=0.05, jitter=0)


class Desk:
    """A customer who keeps talking, so the agent makes a second model call."""

    async def say(self, content: str) -> Exchange:
        return Exchange(turns=(Message(role="customer", content="One more thing."),), ended=False)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class Tools:
    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        return ToolResult(call_id=call_id, content="ok")


@asynccontextmanager
async def fake_session(_: EpisodeRequest) -> AsyncIterator[tuple[Desk, Tools]]:
    yield Desk(), Tools()


@when("the episode runs")
def episode(ctx: Ctx) -> None:
    # Control sets num_retries to 0 with a backoff (note 069); the rollout insists on it.
    params: dict[str, JsonValue] = {"temperature": 0}
    resolve = ModelEndpoint(
        role=ROLE,
        model="openai/stub-agent",
        base_url=ctx.server.url,
        params=params,
        governed=False,
        retry=ctx.backoff,
    )
    request = EpisodeRequest(
        session_id="s1",
        env_url="http://env",
        mcp_url="http://mcp",
        agent=AgentSpec(id="ava", name="Ava", role_card="An agent.", modules=("resolve",)),
        opening=Opening(
            policy="Be kind.", tools=(), transcript=(Message(role="customer", content="hi"),)
        ),
        models={"resolve": resolve},
    )

    def complete(*_: object) -> tuple[str, dict[str, object], tuple[str, ...]]:
        raise AssertionError("no triage in this episode")

    ctx.summary = asyncio.run(serve_episode(request, complete, None, fake_session))


@then("the summary's error names the spent gateway budget and the role")
def names_budget(ctx: Ctx) -> None:
    assert ctx.summary is not None
    assert budget_summary(ctx.summary), ctx.summary
    assert ROLE in ctx.summary.error
    assert "budget exceeded" in ctx.summary.error


@then("the summary is not transient")
def not_transient(ctx: Ctx) -> None:
    assert not transient_summary(ctx.summary)
