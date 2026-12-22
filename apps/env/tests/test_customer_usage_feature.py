"""Step definitions for features/customer_usage.feature (design note 093). Offline: an
in-memory pack whose customer is either its own replayed script or a model customer scripted
here, which throttles and reports its tokens."""

import asyncio
from pathlib import Path
from types import ModuleType
from typing import Literal

import pytest
from habitat_core.domain import CounterpartReply, ModelEndpoint, TokenUsage, Turn
from habitat_core.episodes import EpisodeRecord
from habitat_core.pacing import Backoff
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SessionRequest

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("customer_usage.feature")


class ThrottledError(Exception):
    """What LiteLLM raises for HTTP 429: an error whose status is 429."""

    status_code = 429


class TokenCustomer:
    """A customer whose model throttles `ctx.fails` times, then answers with its tokens."""

    kind: Literal["simulator"] = "simulator"

    def __init__(self, ctx: "Ctx") -> None:
        self.ctx = ctx

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        self.ctx.asked += 1
        if self.ctx.asked <= self.ctx.fails:
            raise ThrottledError("rate limited")
        return CounterpartReply(message="I need help with an order.", usage=self.ctx.usage)


class Ctx:
    def __init__(self) -> None:
        self.model_customer = False
        self.fails = 0
        self.asked = 0
        self.usage: TokenUsage | None = None
        self.role = "customer.shop"
        self.backoff: Backoff | None = None
        self.record: EpisodeRecord | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@pytest.fixture
def runtime(ctx: Ctx, tmp_path: Path) -> Runtime:
    def pack(_: str) -> ModuleType:
        found = module()
        if ctx.model_customer:
            found.counterpart = lambda env, task, model: TokenCustomer(ctx)  # type: ignore[attr-defined]
        return found

    loaded = load_runtime(make_workspace(tmp_path / "workspace"), None, importer=pack)
    assert isinstance(loaded, Runtime), loaded
    return loaded


@given("a customer that replays a script")
def replayed(ctx: Ctx) -> None:
    ctx.model_customer = False


@given(
    parsers.parse(
        "a customer whose model answers 429 once and then reports {total:d} input tokens, "
        "{cached:d} of them cached, and {output:d} output tokens per reply"
    )
)
def model_customer(ctx: Ctx, total: int, cached: int, output: int) -> None:
    ctx.model_customer = True
    ctx.fails = 1
    ctx.usage = TokenUsage(input_tokens=total, cached_input_tokens=cached, output_tokens=output)


@given(parsers.parse('a customer endpoint for "{role}" with a backoff of {attempts:d} attempts'))
def endpoint(ctx: Ctx, role: str, attempts: int) -> None:
    ctx.role = role
    ctx.backoff = Backoff(attempts=attempts, base=0.001, factor=2, cap=0.01, jitter=0)


@when("a session opens with that customer, the agent says one thing, and the session closes")
def converse(ctx: Ctx, runtime: Runtime) -> None:
    # A replayed customer is handed an endpoint too: only a simulator's calls are counted.
    model = ModelEndpoint(
        role=ctx.role,
        model="openai/stub-customer",
        base_url="http://unused/v1",
        governed=False,
        retry=ctx.backoff,
    )
    task = runtime.department("shop").environment.catalogue()[0].id
    request = SessionRequest(
        department="shop", task_id=task, counterpart="simulator", customer_model=model
    )

    async def run() -> EpisodeRecord:
        opened = await runtime.open(request, None)
        await runtime.say(opened.session_id, "How can I help with the order?")
        return await runtime.close(opened.session_id, "agent_closed")

    ctx.record = asyncio.run(run())


@then("its record has no customer usage")
def no_usage(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_usage is None
    assert "customer_usage" not in ctx.record.model_dump(mode="json")


@then(
    parsers.parse(
        'its record\'s customer usage is on "{role}" with {calls:d} calls, {total:d} input '
        "tokens, {cached:d} of them cached, and {output:d} output tokens"
    )
)
def usage_on_record(ctx: Ctx, role: str, calls: int, total: int, cached: int, output: int) -> None:
    assert ctx.record is not None
    found = ctx.record.customer_usage
    assert found is not None
    assert (found.role, found.calls) == (role, calls)
    assert (found.input_tokens, found.cached_input_tokens, found.output_tokens) == (
        total,
        cached,
        output,
    )


@then(
    parsers.parse(
        "it lists {latencies:d} latencies, {throttled:d} throttled answer and the seconds waited"
    )
)
def timing_on_record(ctx: Ctx, latencies: int, throttled: int) -> None:
    assert ctx.record is not None
    found = ctx.record.customer_usage
    assert found is not None
    assert len(found.latencies) == latencies
    assert all(seconds >= 0 for seconds in found.latencies)
    assert found.throttled == throttled
    assert found.waited is not None
    assert found.waited >= 0.001  # the backoff's first wait: base 0.001 s, no jitter


@then(parsers.parse("B124.6 each latency has its call's {tokens:d} input tokens beside it"))
def prompts_on_record(ctx: Ctx, tokens: int) -> None:
    """Design note 124 §2: each timed call's input tokens, in order, beside its latency."""
    found = ctx.record.customer_usage if ctx.record else None
    assert found is not None
    assert found.prompts == tuple(tokens for _ in found.latencies)


@then(
    parsers.parse(
        'its record names the pool member "{member}" and its customer usage is on "{role}"'
    )
)
def member_on_record(ctx: Ctx, member: str, role: str) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_member == member
    assert ctx.record.customer_usage is not None
    assert ctx.record.customer_usage.role == role


@then("its record names no pool member")
def no_member(ctx: Ctx) -> None:
    assert ctx.record is not None
    assert ctx.record.customer_member is None
    assert "customer_member" not in ctx.record.model_dump(mode="json")
