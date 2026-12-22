"""Step definitions for features/trace_context.feature (design note 150 §4). Offline: what
the runtime does to the customer's endpoint before the pack's customer calls it."""

from dataclasses import dataclass

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.pacing import Backoff
from habitat_core.traces import (
    CASE_HEADER,
    EPISODE_HEADER,
    EXTRA_HEADERS,
    METER_HEADER,
    RUN_HEADER,
    SEALED_HEADER,
    TRACEPARENT_HEADER,
    metered_endpoint,
    sealed_endpoint,
    trace_headers,
    traced_endpoint,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.shell.runtime import seeded, without_library_retries

scenarios("trace_context.feature")

TRACE_HEADERS = (RUN_HEADER, CASE_HEADER, EPISODE_HEADER, TRACEPARENT_HEADER)
TAG = "run-a/play/ep-7"


@dataclass
class Ctx:
    endpoint: ModelEndpoint | None = None
    prepared: ModelEndpoint | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _endpoint() -> ModelEndpoint:
    return ModelEndpoint(
        role="customer.shop",
        model="openai/customer.shop",
        base_url="http://gateway.invalid/v1",
        params={"temperature": 0.7},
        governed=True,
        retry=Backoff(),
    )


@given("a customer endpoint that carries the sealed mark and a meter tag")
def sealed(ctx: Ctx) -> None:
    ctx.endpoint = metered_endpoint(sealed_endpoint(_endpoint()), "gate-1/sealed/-")


@given(
    parsers.parse(
        'a customer endpoint that carries the trace headers of run "{run}", case "{case}" and '
        'episode "{episode}" and a meter tag'
    )
)
def traced(ctx: Ctx, run: str, case: str, episode: str) -> None:
    headers = trace_headers(run, case, episode)
    ctx.endpoint = traced_endpoint(metered_endpoint(_endpoint(), TAG), headers)


@when(parsers.parse("the runtime prepares it for a session with seed {seed:d}"))
def prepared(ctx: Ctx, seed: int) -> None:
    ctx.prepared = seeded(without_library_retries(ctx.endpoint), seed)


def _sent(ctx: Ctx) -> dict[str, object]:
    assert ctx.prepared is not None
    found = ctx.prepared.params[EXTRA_HEADERS]
    assert isinstance(found, dict)
    return dict(found)


@then("it sends the sealed mark and the meter tag, and no run, case, episode or trace context")
def sealed_only(ctx: Ctx) -> None:
    assert _sent(ctx) == {SEALED_HEADER: "true", METER_HEADER: "gate-1/sealed/-"}
    assert not set(_sent(ctx)) & set(TRACE_HEADERS)


@then(
    "it sends the run, the case, the episode and the episode's trace context, beside the meter tag"
)
def four_headers(ctx: Ctx) -> None:
    assert _sent(ctx) == {**trace_headers("run-a", "j1#4", "ep-7"), METER_HEADER: TAG}


@then(parsers.parse("it samples with seed {seed:d}"))
def seed_set(ctx: Ctx, seed: int) -> None:
    assert ctx.prepared is not None
    assert ctx.prepared.params["seed"] == seed
    assert ctx.prepared.params["num_retries"] == 0
    assert ctx.prepared.params["temperature"] == 0.7
