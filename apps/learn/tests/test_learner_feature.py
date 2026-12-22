"""Step definitions for features/learner.feature (design note 023). Offline."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.reflective import records

from .archives import job

scenarios("learner.feature")


class Ctx:
    def __init__(self) -> None:
        self.evidence: list[str] = []
        self.records: list[dict[str, object]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse('evaluated episodes on train task "{train}" and validation task "{validation}"')
)
def evaluated(ctx: Ctx, train: str, validation: str) -> None:
    ctx.records = []
    ctx.evidence = [train, validation]


@when(parsers.parse('the reflective dataset is built for "{module}"'))
def build(ctx: Ctx, module: str) -> None:
    train, validation = ctx.evidence
    ctx.records = records(
        [job(train, "train", "fail"), job(validation, "validation", "fail")], module
    )


@then(parsers.parse('it holds one record, for task "{task}"'))
def one_record(ctx: Ctx, task: str) -> None:
    assert len(ctx.records) == 1
    assert ctx.records[0]["Inputs"] == {
        "department": "retail",
        "customer's opening": "I want to exchange order #W2378156.",
    }


@then(
    "the record's feedback names the outcome, the failed checks and the first difference from gold"
)
def feedback(ctx: Ctx) -> None:
    text = str(ctx.records[0]["Feedback"])
    assert "Outcome: fail" in text
    assert "Failed checks: DB" in text
    assert "orders.#W2378156.status" in text
