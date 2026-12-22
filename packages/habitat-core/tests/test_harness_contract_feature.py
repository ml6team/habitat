"""Step definitions for features/harness_contract.feature (design note 159, "Control and learn
hold the same harness contract", B159.115): the digest of the records an ask of the harness
carries, on copies of the records changed the way a later version of the package would be."""

from dataclasses import dataclass, field

import pytest
from pydantic import BaseModel
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.harness_asks import LabAnswer, TrackAsk
from habitat_core.harness_contract import (
    CONTRACT,
    RECORDED,
    contract_digest,
    contract_problem,
    digest_of,
)
from habitat_core.harness_records import LoopResult

scenarios("../features/harness_contract.feature")


@dataclass
class Ctx:
    records: list[type[BaseModel]] = field(default_factory=list[type[BaseModel]])
    readings: list[str] = field(default_factory=list[str])
    mine: str = ""
    problem: str | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _later(record: type[BaseModel], **changes: object) -> type[BaseModel]:
    """`record` as a later version of the package would hold it: the same name, with
    `changes` among its annotations or its attributes."""
    annotations = {k: v for k, v in changes.items() if k != "__doc__" and isinstance(v, type)}
    body: dict[str, object] = {
        "__annotations__": annotations, "__module__": record.__module__,
        "__doc__": changes.get("__doc__", record.__doc__),
        **{k: 0 for k, v in annotations.items() if v is int},
    }  # fmt: skip
    return type(record.__name__, (record,), body)


def _with(ctx: Ctx, old: type[BaseModel], new: type[BaseModel]) -> None:
    ctx.records = [new if record is old else record for record in ctx.records]


@given("the records of the harness contract")
def records(ctx: Ctx) -> None:
    ctx.records = list(CONTRACT)
    assert digest_of(ctx.records) == contract_digest()


@when("a field is added to a record nested in the tracker's ask")
def field_added(ctx: Ctx) -> None:
    result = _later(LoopResult, added_later=int)
    _with(ctx, TrackAsk, _later(TrackAsk, result=result))


@when("a field of the lab agent's answer changes its type")
def type_changed(ctx: Ctx) -> None:
    _with(ctx, LabAnswer, _later(LabAnswer, reason=int))


@when("a record's docstring is rewritten")
def docstring(ctx: Ctx) -> None:
    _with(ctx, TrackAsk, _later(TrackAsk, __doc__="The same record, said in other words."))


@when("the digest is read twice")
def read_twice(ctx: Ctx) -> None:
    ctx.readings = [contract_digest(), contract_digest()]


@then("the digest differs from the contract's")
def differs(ctx: Ctx) -> None:
    assert digest_of(ctx.records) != contract_digest()


@then("the digest equals the contract's")
def equals(ctx: Ctx) -> None:
    assert digest_of(ctx.records) == contract_digest()


@then("both readings are the same 64 hexadecimal characters")
def same(ctx: Ctx) -> None:
    first, second = ctx.readings
    assert first == second
    assert len(first) == 64
    assert set(first) <= set("0123456789abcdef")


# --- B159.117 ------------------------------------------------------------------------------------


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


# --- B159.113, B159.114 --------------------------------------------------------------------------


@given(parsers.parse('control holds the digest "{mine}"'))
def holds(ctx: Ctx, mine: str) -> None:
    ctx.mine = mine


@when(parsers.parse('the learn service states "{theirs}"'))
def states(ctx: Ctx, theirs: str) -> None:
    ctx.problem = contract_problem(ctx.mine, theirs)


@when("the learn service states no digest")
def states_none(ctx: Ctx) -> None:
    ctx.problem = contract_problem(ctx.mine, None)


@then("the loop may start")
def may_start(ctx: Ctx) -> None:
    assert ctx.problem is None


@then(parsers.parse('the loop may not start, and the reason names both and "{words}"'))
def may_not(ctx: Ctx, words: str) -> None:
    assert ctx.problem is not None
    assert ctx.mine[:12] in ctx.problem
    assert "bbbbbbbbbbbb" in ctx.problem or "none" in ctx.problem
    assert words in ctx.problem.lower()
