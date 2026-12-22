"""Step definitions for features/planning.feature (design note 033). Offline: DSPy's dummy LM."""

from typing import Any

import pytest
from dspy.utils import DummyLM
from fastapi.testclient import TestClient
from habitat_core.domain import ModelEndpoint
from habitat_core.floor_types import PlanReply, PlanView, QueueView
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app

scenarios("planning.feature")

ENDPOINT = ModelEndpoint(
    role="agent.ava.plan", model="dummy", base_url="http://unused", governed=False
)


class Ctx:
    def __init__(self) -> None:
        self.answer = ""
        self.reply: PlanReply | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("a scripted planning model that answers retail until 11:00 and airline until 17:00")
def scripted_plan(ctx: Ctx) -> None:
    ctx.answer = "retail until 11:00\nairline until 17:00"


@given("a scripted planning model that answers with prose")
def prose(ctx: Ctx) -> None:
    ctx.answer = "I think I will help wherever I am needed most today."


@when(parsers.parse("a plan is requested for an agent with the retail and airline badges at {now}"))
def requested(ctx: Ctx, now: str) -> None:
    lm = DummyLM([{"blocks": ctx.answer}])
    client = TestClient(create_app(lm_for=lambda _: lm))
    view = PlanView(
        agent="ava",
        name="Ava",
        badges=("retail", "airline"),
        home="retail",
        now=now,
        opens="09:00",
        closes="17:00",
        queues=(
            QueueView(department="retail", waiting=5, oldest_wait=20),
            QueueView(department="airline", waiting=1, oldest_wait=3),
        ),
        memories=("retail task 3 (case d1c0002): failed",),
    )
    body: dict[str, Any] = {
        "view": view.model_dump(mode="json"),
        "role_card": "Customer service agent for retail, airline.",
        "model": ENDPOINT.model_dump(mode="json"),
    }
    response = client.post("/plans", json=body)
    assert response.status_code == 200, response.text
    ctx.reply = PlanReply.model_validate(response.json())


@then("the reply holds the blocks retail until 11:00 and airline until 17:00")
def blocks(ctx: Ctx) -> None:
    assert ctx.reply is not None
    assert [(b.department, b.until) for b in ctx.reply.blocks] == [
        ("retail", "11:00"),
        ("airline", "17:00"),
    ]
    assert ctx.reply.planner == "agent.ava.plan"


@then("the reply carries the call's token usage")
def usage(ctx: Ctx) -> None:
    assert ctx.reply is not None
    assert ctx.reply.usage is not None
    assert ctx.reply.usage.calls == 1


@then("the reply holds no blocks and says why")
def no_blocks(ctx: Ctx) -> None:
    assert ctx.reply is not None
    assert ctx.reply.blocks == ()
    assert "HH:MM" in ctx.reply.reason
