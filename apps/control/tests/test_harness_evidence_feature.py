"""Step definitions for features/harness_evidence.feature (design note 167: the evidence
protocol through the runner: a later observe as a batch of its own, `continue_plan` on the
residual test, and nothing played for a continued plan without an ask). The synthetic
world's loops, as the deciding loops of note 166 play them."""

from dataclasses import replace
from pathlib import Path

import pytest
from habitat_core.events import MoveMade, ObservationRecorded, SurveyRecorded
from habitat_core.evidence_rows import agent_digest
from pytest_bdd import given, parsers, scenarios, then, when

from . import test_harness_decisions_feature as decisions
from .test_harness_decisions_feature import Ctx

scenarios("harness_evidence.feature")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return decisions.ctx.__wrapped__(tmp_path)  # type: ignore[attr-defined]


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


@given("the context change for Kai fixes nothing after all")
def fixes_nothing(ctx: Ctx) -> None:
    quiet = dict.fromkeys(ctx.world.attempts, (0.0, 0.0))
    ctx.world = replace(ctx.world, attempts=quiet)


@given("the spec sets the evidence protocol")
def protocol(ctx: Ctx) -> None:
    ctx.harness["evidence"] = 1


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    decisions.lab_script(ctx, loop, script)


@when("the experiment plays its deciding loops")
def plays(ctx: Ctx) -> None:
    decisions.plays(ctx)


def _tools(ctx: Ctx, n: int) -> list[str]:
    return [m.move.tool for m in ctx.payloads(n, MoveMade) if m.move.refused is None]


@then(parsers.parse('loop {n:d}\'s move "{tool}" was refused, saying "{words}"'))
def refused(ctx: Ctx, n: int, tool: str, words: str) -> None:
    decisions.refused(ctx, n, tool, words)


@then(parsers.parse("no held-out replay was played in loop {n:d}"))
def no_replay(ctx: Ctx, n: int) -> None:
    decisions.no_replay(ctx, n)


@then(parsers.parse("loop {n:d} made no implement"))
def no_implement(ctx: Ctx, n: int) -> None:
    assert "implement" not in _tools(ctx, n)


@then(parsers.parse("loop {n:d} recorded no observation batch"))
def no_batch(ctx: Ctx, n: int) -> None:
    assert not ctx.payloads(n, ObservationRecorded)


@then(parsers.parse('loop {n:d}\'s moves hold "{first}" and then "{second}"'))
def in_order(ctx: Ctx, n: int, first: str, second: str) -> None:
    tools = _tools(ctx, n)
    assert first in tools, tools
    assert second in tools[tools.index(first) :], tools


@then(
    parsers.parse(
        "loop {n:d} recorded an observation batch of Kai on the configuration loop {m:d} adopted"
    )
)
def batch(ctx: Ctx, n: int, m: int) -> None:
    (found,) = ctx.payloads(n, ObservationRecorded)
    survey = next(s for s in ctx.payloads(m, SurveyRecorded) if s.agent == "kai")
    assert found.agent == "kai"
    assert found.visits
    assert survey.config is not None
    assert agent_digest(found.config, "kai") != agent_digest(survey.config, "kai")
    assert agent_digest(found.config, "dev") == agent_digest(survey.config, "dev")


@then(parsers.parse("Kai's survey of loop {n:d} is recorded as it was"))
def survey_kept(ctx: Ctx, n: int) -> None:
    first = next(s for s in ctx.payloads(n, SurveyRecorded) if s.agent == "kai")
    later = [s for s in ctx.payloads(n + 1, SurveyRecorded) if s.agent == "kai"]
    assert later
    assert all(s.visits == first.visits and s.config == first.config for s in later)


@then(
    parsers.parse('an ask of the lab agent in loop {n:d} holds a residual that reads "{reading}"')
)
def ask_holds(ctx: Ctx, n: int, reading: str) -> None:
    asks = ctx.asked("choose", n)
    assert any(r.reading == reading for ask in asks for r in ask.state.residuals)
    assert any(f"on the current observations ({reading})" in line
               for ask in asks for line in ask.records)  # fmt: skip


@then(parsers.parse("the lab agent was asked for loop {n:d}'s implement"))
def asked_for(ctx: Ctx, n: int) -> None:
    made = next(m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == "implement")
    assert made.refused is None
    assert not made.arguments.get("continued")
    assert made.reason == "the script's implement"
