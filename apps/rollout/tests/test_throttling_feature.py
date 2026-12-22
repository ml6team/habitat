"""Step definitions for features/throttling.feature (design notes 069 and 071). Offline: a
model server on this machine; DSPy and LiteLLM make real HTTP calls to it."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from habitat_core.domain import Message, ModelEndpoint, ToolResult
from habitat_core.episodes import EpisodeSummary
from habitat_core.pacing import Backoff
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import EpisodeRequest, serve_episode
from habitat_rollout.core.loop import Proposal
from habitat_rollout.shell.calls import ThrottledError, is_throttled, is_unreachable
from habitat_rollout.shell.episode import AgentSpec, Opening
from habitat_rollout.shell.modules import Step, Usages, make_resolve
from habitat_rollout.shell.ports import Exchange

from .model_server import ModelServer, serving

scenarios("throttling.feature")

ROLE = "agent.ava.resolve"
STEP = Step(role_card="An agent.", policy="Be kind.", intent="inform", conversation="Customer: hi")


class Ctx:
    def __init__(self) -> None:
        self.server = ModelServer()
        self.backoff: Backoff | None = None
        self.proposals: list[Proposal] = []
        self.usage: Usages = {}
        self.error: BaseException | None = None
        self.summary: EpisodeSummary | None = None


@pytest.fixture
def ctx() -> Iterator[Ctx]:
    found = Ctx()
    with serving(found.server):
        yield found


@given("a model server on this machine")
def model_server(ctx: Ctx) -> None:
    assert ctx.server.url


@given("the server answers 429 twice and then answers")
def twice_then(ctx: Ctx) -> None:
    ctx.server.statuses = [429, 429, 200]


@given("the server answers 503 twice and then answers")
def unavailable_then(ctx: Ctx) -> None:
    ctx.server.statuses = [503, 503, 200]


@given("the server drops the connection twice and then answers")
def drops_twice(ctx: Ctx) -> None:
    ctx.server.statuses = [0, 0, 200]


@then(
    parsers.parse(
        "the resolve role records {calls:d} call, no throttled answer and the seconds it waited"
    )
)
def recorded_unthrottled(ctx: Ctx, calls: int) -> None:
    usage = ctx.usage[ROLE]
    assert (usage.calls, usage.throttled) == (calls, None)
    assert usage.waited == pytest.approx(0.01 + 0.02)


@given("the server answers 429 every time")
def always(ctx: Ctx) -> None:
    ctx.server.statuses = [429]


@given(parsers.parse("the server answers after {a:d}, {b:d} and {c:d} milliseconds"))
def delays(ctx: Ctx, a: int, b: int, c: int) -> None:
    ctx.server.delays = [a / 1000, b / 1000, c / 1000]


@given(parsers.parse("a resolve endpoint with a backoff of {attempts:d} attempts"))
def with_backoff(ctx: Ctx, attempts: int) -> None:
    ctx.backoff = Backoff(attempts=attempts, base=0.01, factor=2, cap=0.05, jitter=0)


@given("a resolve endpoint without a backoff")
def without_backoff(ctx: Ctx) -> None:
    ctx.backoff = None


def endpoint(ctx: Ctx) -> ModelEndpoint:
    # Control sets num_retries to 0 with a backoff (note 069); the rollout insists on it.
    params: dict[str, JsonValue] = {"temperature": 0}
    return ModelEndpoint(
        role=ROLE,
        model="openai/stub-agent",
        base_url=ctx.server.url,
        params=params,
        governed=False,
        retry=ctx.backoff,
    )


def steps(ctx: Ctx, n: int) -> None:
    decide = make_resolve(endpoint(ctx), ())

    async def run() -> None:
        for _ in range(n):
            proposal, ctx.usage = await decide(STEP, ctx.usage)
            ctx.proposals.append(proposal)

    try:
        asyncio.run(run())
    except ThrottledError as error:
        ctx.error = error


@when("resolve takes one step")
def one_step(ctx: Ctx) -> None:
    steps(ctx, 1)


@when(parsers.parse("resolve takes {n:d} steps"))
def n_steps(ctx: Ctx, n: int) -> None:
    steps(ctx, n)


class Desk:
    async def say(self, content: str) -> Exchange:
        return Exchange(turns=(Message(role="customer", content="ok"),), ended=True)

    async def listen(self, after: int) -> Exchange:
        return Exchange(turns=(), ended=False)


class Tools:
    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        return ToolResult(call_id=call_id, content="ok")


@asynccontextmanager
async def fake_session(_: EpisodeRequest) -> AsyncIterator[tuple[Desk, Tools]]:
    yield Desk(), Tools()


@when("an episode runs on it")
def episode(ctx: Ctx) -> None:
    request = EpisodeRequest(
        session_id="s1",
        env_url="http://env",
        mcp_url="http://mcp",
        agent=AgentSpec(id="ava", name="Ava", role_card="An agent.", modules=("resolve",)),
        opening=Opening(
            policy="Be kind.", tools=(), transcript=(Message(role="customer", content="hi"),)
        ),
        models={"resolve": endpoint(ctx)},
    )

    def complete(*_: object) -> tuple[str, dict[str, object], tuple[str, ...]]:
        raise AssertionError("no triage in this episode")

    ctx.summary = asyncio.run(serve_episode(request, complete, None, fake_session))


@then("the step proposes the server's answer")
def proposes(ctx: Ctx) -> None:
    assert ctx.error is None
    assert ctx.proposals[-1].reply == "How can I help?"


@then(parsers.parse("the server received {n:d} requests"))
@then(parsers.parse("the server received {n:d} request"))
def received(ctx: Ctx, n: int) -> None:
    assert ctx.server.received == n


@then(
    parsers.parse(
        "the resolve role records {calls:d} call, {throttled:d} throttled answers and the "
        "seconds it waited"
    )
)
def recorded(ctx: Ctx, calls: int, throttled: int) -> None:
    usage = ctx.usage[ROLE]
    assert (usage.calls, usage.throttled) == (calls, throttled)
    assert usage.waited is not None
    assert usage.waited == pytest.approx(0.01 + 0.02)
    assert (usage.input_tokens, usage.cached_input_tokens) == (5000, 4096)


@then("the step fails as throttled")
def fails(ctx: Ctx) -> None:
    assert isinstance(ctx.error, ThrottledError)


@then(parsers.parse('the summary ends with "{termination}" and names the throttling'))
def summary_throttled(ctx: Ctx, termination: str) -> None:
    assert ctx.summary is not None
    assert ctx.summary.termination == termination
    assert ctx.summary.error.startswith("ThrottledError")


@then(
    parsers.parse(
        "the resolve role records {n:d} latencies, in order, of at least {a:d}, {b:d} and "
        "{c:d} milliseconds"
    )
)
def latencies(ctx: Ctx, n: int, a: int, b: int, c: int) -> None:
    found = ctx.usage[ROLE].latencies
    assert len(found) == n
    assert [s >= m / 1000 for s, m in zip(found, (a, b, c), strict=True)] == [True] * 3
    assert found[0] > found[1]


def test_b069_the_rollout_runs_model_calls_on_its_own_pool() -> None:
    """Note 069: 32 episodes' model calls are not queued behind asyncio's default pool."""
    from fastapi.testclient import TestClient

    from habitat_rollout.api import DEFAULT_THREADS, create_app, threads_from

    assert threads_from({}) == DEFAULT_THREADS >= 64
    assert threads_from({"HABITAT_ROLLOUT_THREADS": "96"}) == 96

    async def workers() -> int:
        import threading

        seen: set[str] = set()
        barrier = threading.Barrier(40, timeout=5)

        def hold() -> None:
            seen.add(threading.current_thread().name)
            barrier.wait()

        await asyncio.gather(*(asyncio.to_thread(hold) for _ in range(40)))
        return len(seen)

    app = create_app(environ={})

    @app.get("/test-pool")
    async def pool() -> int:  # pyright: ignore[reportUnusedFunction]
        return await workers()

    with TestClient(app) as client:
        assert client.get("/test-pool").json() == 40


def test_b069_8_a_dropped_tool_connection_is_reported_not_raised() -> None:
    """The MCP client reports a dropped connection as an exception group when its session
    closes; the rollout reports it as a transport error, which control retries."""

    class ReadError(Exception):  # the MCP client's own HTTP stack names it so
        pass

    @asynccontextmanager
    async def dropping(_: EpisodeRequest) -> AsyncIterator[tuple[Desk, Tools]]:
        yield Desk(), Tools()
        raise BaseExceptionGroup("unhandled errors in a TaskGroup", [ReadError("closed")])

    request = EpisodeRequest(
        session_id="s1",
        env_url="http://env",
        mcp_url="http://mcp",
        agent=AgentSpec(id="ava", name="Ava", role_card="An agent.", modules=("resolve",)),
        opening=Opening(policy="P", tools=(), transcript=(), ended=True),
        models={
            "resolve": ModelEndpoint(role=ROLE, model="m", base_url="http://x", governed=False)
        },
    )

    def complete(*_: object) -> tuple[str, dict[str, object], tuple[str, ...]]:
        raise AssertionError("no model call")

    summary = asyncio.run(serve_episode(request, complete, None, dropping))
    assert summary.termination == "harness_error"
    assert summary.error.startswith("ReadError: closed")


def test_b069_8_a_gateway_upstream_drop_is_the_infrastructure_s() -> None:
    """Found by L2's stub check (16 Oct 2026): the gateway reused a keep-alive connection the
    environment runtime had just closed, and answered the tool call with an MCP error naming its
    upstream. That is the infrastructure's fault: the summary is a transport error, which control
    retries (note 102), never a defect that interrupts the run."""
    from habitat_core.episodes import transient_summary

    class MCPError(Exception):  # the MCP client names it so
        pass

    upstream = (
        "failed to send message: http upstream error: http request failed: upstream call "
        "failed: SendRequest: connection closed before message completed"
    )

    @asynccontextmanager
    async def dropping(_: EpisodeRequest) -> AsyncIterator[tuple[Desk, Tools]]:
        yield Desk(), Tools()
        raise BaseExceptionGroup("unhandled errors in a TaskGroup", [MCPError(upstream)])

    request = EpisodeRequest(
        session_id="s1",
        env_url="http://env",
        mcp_url="http://mcp",
        agent=AgentSpec(id="ava", name="Ava", role_card="An agent.", modules=("resolve",)),
        opening=Opening(policy="P", tools=(), transcript=(), ended=True),
        models={
            "resolve": ModelEndpoint(role=ROLE, model="m", base_url="http://x", governed=False)
        },
    )

    def complete(*_: object) -> tuple[str, dict[str, object], tuple[str, ...]]:
        raise AssertionError("no model call")

    summary = asyncio.run(serve_episode(request, complete, None, dropping))
    assert summary.termination == "harness_error"
    assert transient_summary(summary), summary.error
    assert "connection closed before message completed" in summary.error


def test_an_mcp_error_from_the_tool_itself_is_not_the_infrastructure_s() -> None:
    """A tool's own MCP error (no upstream failure named) still fails the request loudly."""
    from habitat_rollout.api import upstream_failure

    class MCPError(Exception):
        pass

    assert upstream_failure(MCPError("http upstream error: upstream call failed: closed"))
    assert not upstream_failure(MCPError("Invalid params: order_id is required"))
    assert not upstream_failure(ValueError("http upstream error"))


# --- B130.9: a 503 behind DSPy's own error (design note 130 §6) -----------------------------


class ServiceUnavailableError(Exception):
    """What LiteLLM raises for HTTP 503."""

    status_code = 503


class ServerError(Exception):
    """What DSPy raises in its place, with LiteLLM's error as the cause."""


@given(parsers.parse('a model error whose cause is the gateway\'s 503 "{text}"'))
def wrapped_503(ctx: Ctx, text: str) -> None:
    try:
        try:
            raise ServiceUnavailableError(text)
        except ServiceUnavailableError as cause:
            raise ServerError(f"litellm.ServiceUnavailableError: {text}") from cause
    except ServerError as error:
        ctx.error = error


@then("the call counts as unreachable, not throttled")
def counts_unreachable(ctx: Ctx) -> None:
    assert ctx.error is not None
    assert is_unreachable(ctx.error)
    assert not is_throttled(ctx.error)
