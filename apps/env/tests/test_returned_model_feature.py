"""Step definitions for features/returned_model.feature (design note 119). Pure: a session
opened in the test and the customer's answered calls folded into it."""

from typing import Any

import pytest
from habitat_core.domain import TaskRef, TokenUsage
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_env.core.session import Limits, customer_answered, open_session

scenarios("returned_model.feature")


class Ctx:
    def __init__(self) -> None:
        self.session: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a customer whose role is "{role}"'))
def customer(ctx: Ctx, role: str) -> None:
    ctx.session = open_session(
        session_id="s1", task=TaskRef(id="1", department="retail", split="train"), pack="tau",
        domain="retail", seed=0, counterpart="simulator", customer_model="openai/customer.retail",
        initial="d0", limits=Limits(), customer_role=role,
    )  # fmt: skip


@when(parsers.parse('its model answers as "{first}", then twice as "{second}"'))
def answers(ctx: Ctx, first: str, second: str) -> None:
    for model in (first, second, second):
        usage = TokenUsage(input_tokens=100, output_tokens=10, model=model)
        ctx.session = customer_answered(ctx.session, usage, 0.5, 0, 0.0)


@then(parsers.parse('its usage names the returned models "{first}" and "{second}", in that order'))
def named(ctx: Ctx, first: str, second: str) -> None:
    assert ctx.session.customer_usage.returned_models == (first, second)


@then(parsers.parse("its usage counts {calls:d} calls"))
def counted(ctx: Ctx, calls: int) -> None:
    assert ctx.session.customer_usage.calls == calls
