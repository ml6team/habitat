"""Step definitions for features/customer_throttling.feature (design note 069). Offline: a
customer whose model answers 429 is scripted in an in-memory pack."""

import asyncio
from pathlib import Path
from types import ModuleType
from typing import Literal

import pytest
from habitat_core.domain import CounterpartReply, Message, ModelEndpoint, Turn
from habitat_core.pacing import Backoff
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.config import load_runtime
from habitat_env.shell.runtime import Runtime, SessionOpened, SessionRequest

from .memory_pack import module
from .memory_workspace import make_workspace

scenarios("customer_throttling.feature")


class ThrottledError(Exception):
    """What LiteLLM raises for HTTP 429: an error whose status is 429."""

    status_code = 429


class BrokenError(Exception):
    status_code = 500


class ServiceUnavailableError(Exception):
    """What LiteLLM raises for HTTP 503: the gateway or the server is briefly unavailable."""

    status_code = 503


class InternalServerError(Exception):
    """What LiteLLM raises when the connection to the model fails before any answer."""

    status_code = 500


class ModelCustomer:
    """A customer whose model throttles `fails` times, then speaks."""

    kind: Literal["simulator"] = "simulator"

    def __init__(self, ctx: "Ctx", model: ModelEndpoint | None) -> None:
        self.ctx = ctx
        ctx.models.append(model)

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        self.ctx.asked += 1
        if self.ctx.broken:
            raise BrokenError("the model failed")
        if self.ctx.asked <= self.ctx.fails:
            raise ThrottledError("rate limited")
        if self.ctx.asked <= self.ctx.unavailable:
            raise ServiceUnavailableError("ServiceUnavailableError: OpenAIException - 503")
        if self.ctx.asked <= self.ctx.unreachable:
            raise InternalServerError("InternalServerError: OpenAIException - Connection error.")
        return CounterpartReply(message="Hi, I need help with an order.")


class Ctx:
    def __init__(self) -> None:
        self.fails = 0
        self.unreachable = 0
        self.unavailable = 0
        self.broken = False
        self.asked = 0
        self.backoff: Backoff | None = None
        self.models: list[ModelEndpoint | None] = []
        self.opened: SessionOpened | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@pytest.fixture
def runtime(ctx: Ctx, tmp_path: Path) -> Runtime:
    def pack(_: str) -> ModuleType:
        found = module()
        found.counterpart = lambda env, task, model: ModelCustomer(ctx, model)  # type: ignore[attr-defined]
        return found

    loaded = load_runtime(make_workspace(tmp_path / "workspace"), None, importer=pack)
    assert isinstance(loaded, Runtime), loaded
    return loaded


@given("a customer whose model answers 429 twice and then speaks")
def twice(ctx: Ctx) -> None:
    ctx.fails = 2


@given("a customer whose model cannot be reached twice and then speaks")
def unreachable(ctx: Ctx) -> None:
    ctx.unreachable = 2


@given("a customer whose model answers 503 twice and then speaks")
def unavailable_twice(ctx: Ctx) -> None:
    ctx.unavailable = 2


@given("a customer whose model answers 503 every time")
def unavailable_always(ctx: Ctx) -> None:
    ctx.unavailable = 1_000


@given("a customer whose model answers 429 every time")
def always(ctx: Ctx) -> None:
    ctx.fails = 1_000


@given("a customer whose model fails with an error that is not throttling")
def broken(ctx: Ctx) -> None:
    ctx.broken = True


@given(parsers.parse("a customer endpoint with a backoff of {attempts:d} attempts"))
def endpoint_backoff(ctx: Ctx, attempts: int) -> None:
    ctx.backoff = Backoff(attempts=attempts, base=0.001, factor=2, cap=0.01, jitter=0)


@when("a session opens with that customer")
def open_session(ctx: Ctx, runtime: Runtime) -> None:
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


@then("the customer's first words are in the transcript")
def first_words(ctx: Ctx) -> None:
    assert ctx.opened is not None
    said = [t for t in ctx.opened.transcript if isinstance(t, Message) and t.role == "customer"]
    assert [m.content for m in said] == ["Hi, I need help with an order."]
    assert not ctx.opened.ended


@then(parsers.parse("the customer's model was asked {n:d} times"))
def asked(ctx: Ctx, n: int) -> None:
    assert ctx.asked == n
    # Design note 069: with a backoff, the libraries under the customer retry nothing.
    assert all(m is not None and m.params.get("num_retries") == 0 for m in ctx.models)


@then(parsers.parse('the session ended with "{termination}"'))
def ended(ctx: Ctx, termination: str) -> None:
    assert ctx.opened is not None
    assert ctx.opened.ended
    assert ctx.opened.termination == termination


def test_b069_the_env_runtime_runs_pack_code_on_64_threads() -> None:
    """Note 069: 32 sessions' customers and tool steps are not queued behind 40 threads."""
    import anyio.to_thread
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from habitat_env.api import DEFAULT_THREADS, create_app, threads_from

    assert threads_from({}) == DEFAULT_THREADS == 64
    assert threads_from({"HABITAT_ENV_THREADS": "80"}) == 80
    app: FastAPI = create_app(threads=80)

    @app.get("/test-threads")
    async def tokens() -> float:  # pyright: ignore[reportUnusedFunction]
        return anyio.to_thread.current_default_thread_limiter().total_tokens

    with TestClient(app) as client:
        assert client.get("/test-threads").json() == 80
