"""Step definitions for features/harness_agent_claims.feature (design note 171: the agents say
what would show them wrong, through the loop). The synthetic world's loops, as the deciding
loops of note 166 play them under version 2 of the evidence protocol."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    ChangeSetRecorded,
    ExperimentRunEnded,
    MoveMade,
    PlanRecorded,
)
from pytest_bdd import given, parsers, scenarios, then, when

from . import test_harness_decisions_feature as decisions
from . import test_harness_evidence_2_feature as evidence_2
from .test_harness_decisions_feature import Ctx
from .test_harness_loop_feature import _names

scenarios("harness_agent_claims.feature")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return decisions.ctx.__wrapped__(tmp_path)  # type: ignore[attr-defined]


def _all(ctx: Ctx) -> list[object]:
    return [e.payload for _, log in ctx.logs for e in log]


def _of[T](ctx: Ctx, kind: type[T]) -> list[T]:
    return [p for p in _all(ctx) if isinstance(p, kind)]


def _moves(ctx: Ctx, n: int, tool: str) -> list[Any]:
    return [m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == tool]


def _asks(ctx: Ctx, n: int) -> list[Any]:
    """The lab agent's asks in learning loop `n` of the first experiment run."""
    return [ask for name, _, ask in ctx.calls if name == "choose" and ask.state.loop == n]


def _state_text(ctx: Ctx, n: int) -> str:
    """Every ask of the lab agent in loop `n`, in words."""
    return "\n".join(decisions._ask_text(a) for a in _asks(ctx, n))  # pyright: ignore[reportPrivateUsage]


# --- The world and the spec ----------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    decisions.world(ctx)


@given(
    parsers.parse(
        "a deciding spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    decisions.spec(ctx, agents, plays, n)


@given(parsers.parse("the lab agent decides in {loops:d} loops an experiment run"))
def loops(ctx: Ctx, loops: int) -> None:
    decisions.loops(ctx, loops)


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    decisions.fixes(ctx)


@given("the spec sets the evidence protocol 2")
def protocol(ctx: Ctx) -> None:
    evidence_2.protocol(ctx)


@given("the spec sets the evidence protocol 1")
def protocol_1(ctx: Ctx) -> None:
    ctx.harness["evidence"] = 1


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    decisions.lab_script(ctx, loop, script)


@given(
    parsers.parse('Kai\'s tasks "{learning}" are in the learning partition and "{held}" held out')
)
def partitions(ctx: Ctx, learning: str, held: str) -> None:
    decisions.partitions(ctx, learning, held)


@given(parsers.parse('Kai\'s passing tasks "{tasks}" hand the customer over'))
def hands_over(ctx: Ctx, tasks: str) -> None:
    ctx.world = replace(ctx.world, hands_over={"kai": _names(tasks)})


@given("Kai's diagnosis claims every case of its symptom is a mistake")
def claims_every(ctx: Ctx) -> None:
    ctx.script(symptoms={"kai": True})


@given("Kai's diagnosis claims most cases of its symptom are mistakes")
def claims_most(ctx: Ctx) -> None:
    ctx.script(symptoms={"kai": False})


@given("Kai's diagnosis names the lever tooling")
def tooling(ctx: Ctx) -> None:
    ctx.script(levers={"kai": "tooling"})


@given(parsers.parse('Kai\'s plan hides "{tool}"'))
def hides(ctx: Ctx, tool: str) -> None:
    ctx.script(plans={"kai": {"hides": (tool,)}})


@given(parsers.parse('Kai\'s plan hides "{tool}" with a slice about it and a test naming it'))
def hides_tested(ctx: Ctx, tool: str) -> None:
    ctx.script(
        plans={
            "kai": {
                "hides": (tool,),
                "slices": ({"name": "cancellations", "tool": tool, "drop": 5},),
                "preserves": (f"every cancellation that requires {tool} still passes",),
            }
        }
    )


@given(parsers.parse('Kai\'s tools are "{tools}"'))
def tools(ctx: Ctx, tools: str) -> None:
    ctx.script(tools={"kai": _names(tools)})


@given(parsers.parse('Kai\'s plan needs "{tool}"'))
def needs(ctx: Ctx, tool: str) -> None:
    ctx.script(plans={"kai": {"needs": (tool,)}})


@given(parsers.parse("the diagnoses are worded anew from loop {n:d}"))
def worded_anew(ctx: Ctx, n: int) -> None:
    ctx.script(restated=n)


# --- Runs ----------------------------------------------------------------------------------------


@when("the experiment plays its deciding loops")
def plays(ctx: Ctx) -> None:
    decisions.plays(ctx)


# --- Outcomes ------------------------------------------------------------------------------------


@then(parsers.parse('loop {n:d}\'s move "{tool}" was refused, saying "{words}"'))
def refused(ctx: Ctx, n: int, tool: str, words: str) -> None:
    found = [m for m in _moves(ctx, n, tool) if m.refused]
    assert any(words in m.refused for m in found), [m.refused for m in _moves(ctx, n, tool)]


@then(parsers.parse('loop {n:d}\'s move "{tool}" failed, saying "{words}"'))
def failed(ctx: Ctx, n: int, tool: str, words: str) -> None:
    found = _moves(ctx, n, tool)
    assert any(words in (m.error or "") for m in found), [(m.error, m.refused) for m in found]


@then("no plan was recorded")
def no_plan(ctx: Ctx) -> None:
    assert _of(ctx, PlanRecorded) == []


@then("no change set was recorded")
def no_change_set(ctx: Ctx) -> None:
    assert _of(ctx, ChangeSetRecorded) == []


@then("a plan was recorded for Kai")
def plan_recorded(ctx: Ctx) -> None:
    assert _of(ctx, PlanRecorded)


@then(parsers.parse('the experiment run\'s report says "{words}"'))
def report_says(ctx: Ctx, words: str) -> None:
    (ended,) = _of(ctx, ExperimentRunEnded)
    assert any(words in line for line in ended.report), ended.report


@then(parsers.parse('the lab agent\'s state in loop {n:d} says "{words}"'))
def state_says(ctx: Ctx, n: int, words: str) -> None:
    text = _state_text(ctx, n)
    assert words in text, text[-3000:]


@then(
    parsers.parse("loop {n:d}'s candidates lead with Dev's and leave Kai's out, saying \"{words}\"")
)
def leads(ctx: Ctx, n: int, words: str) -> None:
    states = [ask.state for ask in _asks(ctx, n)]
    assert states, "the lab agent was not asked in the loop"
    last = states[-1]
    first = last.diagnoses[0]
    assert (first.agent, first.candidate) == ("dev", True), last.diagnoses
    kai = [d for d in last.diagnoses if d.agent == "kai" and d.current]
    assert kai, last.diagnoses
    assert any(words in d.why_not for d in kai), [d.why_not for d in kai]
