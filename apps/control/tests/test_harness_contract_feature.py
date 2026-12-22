"""Step definitions for features/harness_contract.feature (design note 159, "Control and learn
hold the same harness contract", B159.113, B159.114, B159.117). Offline: the synthetic world's
first loop of the harness with a learn service scripted to state another digest or none, and
the stack's port over an answer given by the test."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest
from habitat_core.events import AgentLoopFinished
from habitat_core.harness_contract import REBUILD, RECORDED, contract_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import StepFailedError
from habitat_control.shell.lab_stack_harness import learn_contract_problem

from . import test_harness_loop_feature as step3
from .fake_services import copy_reference
from .test_harness_loop_feature import AGENT_CALLS, _names, _play

scenarios("harness_contract.feature")

OTHER = "0" * 64


@dataclass
class Ctx(step3.Ctx):
    problem: str | None = None
    compared: bool = False
    states: str = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    step3.world(ctx)


@given(parsers.parse("a harness spec for {agents}"))
def spec(ctx: Ctx, agents: str) -> None:
    ctx.harness = {"agents": _names(agents)}


@given("a learn service that states another harness contract")
def another(ctx: Ctx) -> None:
    ctx.script(learn_contract=OTHER)


@given("a learn service that states no harness contract")
def none_stated(ctx: Ctx) -> None:
    ctx.script(learn_contract=None)


@when("the first loop of the harness is run")
def first_loop(ctx: Ctx) -> None:
    try:
        _play(ctx, 1)
    except StepFailedError as failed:
        ctx.failed = str(failed)


@then(parsers.parse('the loop fails, naming both digests and saying "{words}"'))
def fails(ctx: Ctx, words: str) -> None:
    assert ctx.failed, "the loop went on"
    assert words in ctx.failed.lower(), ctx.failed
    assert contract_digest()[:12] in ctx.failed
    assert OTHER[:12] in ctx.failed or "none" in ctx.failed


@then("nothing was played and no agent was asked")
def nothing_played(ctx: Ctx) -> None:
    played = [n for n, _, _ in ctx.calls if n in ("processes", "replay_visits", *AGENT_CALLS)]
    assert played == []


@then("the loop ends with its finding, and its log holds no word of the contract")
def goes_on(ctx: Ctx) -> None:
    assert not ctx.failed, ctx.failed
    (ended,) = ctx.payloads(1, AgentLoopFinished)
    assert ended.finding
    assert not any("harness contract" in str(e.payload) for e in ctx.logs[0][1])


# --- The stack's port ----------------------------------------------------------------------------


def _health(states: str) -> Mapping[str, object]:
    if states == "cannot be asked":
        raise OSError("connection refused")
    if states == "holds no digest":
        return {"detail": "Not Found"}
    return {"harness_contract": contract_digest() if "control's" in states else OTHER}


@given(parsers.parse("a learn service whose answer at the contract's path {states}"))
def health(ctx: Ctx, states: str) -> None:
    ctx.states = states


@when("the stack's port compares the harness contract")
def compares(ctx: Ctx) -> None:
    ctx.problem = learn_contract_problem(lambda: _health(ctx.states))
    ctx.compared = True


@then(parsers.parse("it reports {problem}"))
def reports(ctx: Ctx, problem: str) -> None:
    assert ctx.compared
    if problem == "no problem":
        assert ctx.problem is None
    elif "did not answer" in problem:
        assert ctx.problem is not None
        assert "did not answer" in ctx.problem
    else:
        assert ctx.problem is not None
        assert contract_digest()[:12] in ctx.problem
        assert REBUILD in ctx.problem.lower()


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
