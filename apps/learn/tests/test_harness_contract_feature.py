"""Step definitions for features/harness_contract.feature (design note 159, "Control and learn
hold the same harness contract", B159.116, B159.117): the learn service states the digest of
the harness contract it was built with, and its health answer is left as it was."""

from dataclasses import dataclass
from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.harness_contract import RECORDED, contract_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn import __version__
from habitat_learn.api import create_app

scenarios("harness_contract.feature")


@dataclass
class Ctx:
    client: Any = None
    answer: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given("the learn service")
def service(ctx: Ctx) -> None:
    ctx.client = TestClient(create_app())


@when(parsers.parse('"{path}" is asked'))
def asked(ctx: Ctx, path: str) -> None:
    ctx.answer = ctx.client.get(path)


@then(parsers.parse('it answers 200 with the digest of the harness contract as "{name}"'))
def states(ctx: Ctx, name: str) -> None:
    assert ctx.answer.status_code == 200
    assert ctx.answer.json() == {name: contract_digest()}


@then(parsers.parse('"{path}" answers with its name and version alone'))
def health_as_before(ctx: Ctx, path: str) -> None:
    assert ctx.client.get(path).json() == {"name": "habitat-learn", "version": __version__}


@given("the recorded digest of the harness contract", target_fixture="recorded")
def recorded() -> str:
    return RECORDED


@then(
    "the digest of the checked-out contract equals it, or the failure says to record it and "
    "rebuild control and learn"
)
def equals_recorded(recorded: str) -> None:
    assert contract_digest() == recorded, (
        "the harness contract changed: record the new digest as RECORDED in "
        "habitat_core/harness_contract.py, and rebuild control and learn on the stack together "
        f"(now {contract_digest()})"
    )
