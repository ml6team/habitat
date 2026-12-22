"""Step definitions for features/simulator_pools.feature (design note 122 §2). Offline: the
reference workspace's stub profile and fake services that keep every session's request."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import EpisodeStarted
from habitat_core.gateway import key_names
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.runner import EpisodeError, Settings, event_store, run_episode

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("simulator_pools.feature")

RUN = "pools"
GATEWAY = "http://agentgateway:4000"
STUB_URL = "http://stub:8080"


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.settings: Settings = settings_for(self.root, self.data)
        self.refusal = ""

    def session(self) -> dict[str, Any]:
        (found,) = self.fakes.sessions.values()
        return found

    def start(self) -> EpisodeStarted:
        log = event_store(self.settings, RUN).read()
        (found,) = [e.payload for e in log if isinstance(e.payload, EpisodeStarted)]
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("the reference workspace on the stub through the gateway")
def through_gateway(ctx: Ctx) -> None:
    keys = {name: f"key-{name}" for name in key_names(ctx.settings.workspace)}
    ctx.settings = dataclasses.replace(
        ctx.settings, profile="stub", transport="gateway", gateway_url=GATEWAY,
        gateway_mcp_url="http://agentgateway:3000/mcp", keys=keys,
        environ={"FAKE_LLM_BASE_URL": STUB_URL},
    )  # fmt: skip


@given("the reference workspace on the stub, directly")
def directly(ctx: Ctx) -> None:
    ctx.settings = dataclasses.replace(
        ctx.settings, profile="stub", environ={"FAKE_LLM_BASE_URL": STUB_URL}
    )


def play(ctx: Ctx, member: str | None) -> None:
    try:
        run_episode(
            ctx.settings, REGISTRY, department="retail", task_id="1", agent="gus", seed=0,
            run_id=RUN, client=ctx.fakes.client, customer_member=member,
        )  # fmt: skip
    except EpisodeError as error:
        ctx.refusal = str(error)


@when(parsers.parse('retail task 1 plays on the pool member "{member}"'))
def on_member(ctx: Ctx, member: str) -> None:
    play(ctx, member)


@when("retail task 1 plays without a pool member")
def without_member(ctx: Ctx) -> None:
    play(ctx, None)


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert name in ctx.refusal, ctx.refusal


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert not ctx.fakes.sessions


@then(parsers.parse('the session\'s customer model is "{model}" under the key of "{role}"'))
def customer_through_gateway(ctx: Ctx, model: str, role: str) -> None:
    customer = ctx.session()["customer_model"]
    assert customer["model"] == model
    assert customer["api_key"] == f"key-{role}"
    assert customer["base_url"] == f"{GATEWAY}/v1"
    assert customer["role"] == model.removeprefix("openai/")


@then(parsers.parse("the session's customer model is \"{model}\" on the stub's own address"))
def customer_directly(ctx: Ctx, model: str) -> None:
    customer = ctx.session()["customer_model"]
    assert customer["model"] == model
    assert customer["base_url"] == f"{STUB_URL}/v1"
    assert customer["governed"] is False


@then(parsers.parse('the episode\'s start records the pool member "{member}"'))
def start_member(ctx: Ctx, member: str) -> None:
    assert ctx.start().customer_member == member


@then("the episode's start records no pool member")
def start_no_member(ctx: Ctx) -> None:
    started = ctx.start()
    assert started.customer_member is None
    assert "customer_member" not in started.model_dump(mode="json")
