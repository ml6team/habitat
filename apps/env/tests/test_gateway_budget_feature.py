"""Step definitions for features/gateway_budget.feature (design note 103). Offline: a
customer whose model the gateway refuses is scripted in an in-memory pack."""

import asyncio
from pathlib import Path
from types import ModuleType
from typing import Literal

import pytest
from habitat_core.domain import CounterpartReply, ModelEndpoint, Turn
from habitat_core.pacing import Backoff
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SessionOpened, SessionRequest

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("gateway_budget.feature")


class RateLimitError(Exception):
    """What LiteLLM raises for HTTP 429: its status, and the gateway's answer in its text."""

    status_code = 429


# LiteLLM's text for agentgateway's two 429s (spike 01): throttling, and a key past its budget.
THROTTLED = "litellm.RateLimitError: RateLimitError: OpenAIException - slow down"
SPENT = "litellm.RateLimitError: RateLimitError: OpenAIException - token budget exceeded"


class RefusedCustomer:
    """A customer whose model the gateway answers 429 on every attempt."""

    kind: Literal["simulator"] = "simulator"

    def __init__(self, ctx: "Ctx") -> None:
        self.ctx = ctx

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        self.ctx.asked += 1
        raise RateLimitError(self.ctx.answer)


class Ctx:
    def __init__(self) -> None:
        self.answer = THROTTLED
        self.asked = 0
        self.backoff = Backoff(attempts=3, base=0.001, factor=2, cap=0.01, jitter=0)
        self.opened: SessionOpened | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def runtime_for(ctx: Ctx, root: Path) -> Runtime:
    def pack(_: str) -> ModuleType:
        found = module()
        found.counterpart = lambda env, task, model: RefusedCustomer(ctx)  # type: ignore[attr-defined]
        return found

    loaded = load_runtime(make_workspace(root), None, importer=pack)
    assert isinstance(loaded, Runtime), loaded
    return loaded


@pytest.fixture
def runtime(ctx: Ctx, tmp_path: Path) -> Runtime:
    return runtime_for(ctx, tmp_path / "workspace")


@given("a session whose customer's model the gateway answers 429 with the budget marker")
def spent(ctx: Ctx) -> None:
    ctx.answer = SPENT


@given(
    "a session whose customer's model the gateway answers 429 without the budget marker on "
    "every attempt"
)
def throttled(ctx: Ctx) -> None:
    ctx.answer = THROTTLED


def take_turn(ctx: Ctx, runtime: Runtime) -> None:
    """Open a session: the simulated customer speaks first."""
    model = ModelEndpoint(
        role="customer.shop",
        model="openai/stub-customer",
        base_url="http://unused/v1",
        governed=False,
        retry=ctx.backoff,
    )
    task = runtime.department("shop").environment.catalogue()[0].id
    request = SessionRequest(
        department="shop", task_id=task, counterpart="simulator", customer_model=model
    )
    ctx.opened = asyncio.run(runtime.open(request, None))


@when("the customer takes its turn")
def turn(ctx: Ctx, runtime: Runtime) -> None:
    take_turn(ctx, runtime)


@then(parsers.parse('the session ended as "{termination}"'))
def ended(ctx: Ctx, termination: str) -> None:
    assert ctx.opened is not None
    assert ctx.opened.ended
    assert ctx.opened.termination == termination


@then(parsers.parse('it did not end as "{termination}"'))
def not_ended_as(ctx: Ctx, termination: str) -> None:
    assert ctx.opened is not None
    assert ctx.opened.termination != termination


@pytest.mark.parametrize(
    ("answer", "asked"), [(SPENT, 1), (THROTTLED, 3)], ids=["spent", "throttled"]
)
def test_b103_5_a_budget_refusal_is_asked_once(tmp_path: Path, answer: str, asked: int) -> None:
    """B103.5: the customer's backoff never retries a key past its budget; throttling it does."""
    found = Ctx()
    found.answer = answer
    take_turn(found, runtime_for(found, tmp_path / "workspace"))
    assert found.asked == asked
