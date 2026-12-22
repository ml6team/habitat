"""Step definitions for features/verdict.feature (design note 007)."""

from dataclasses import dataclass, field

import pytest
from habitat_core.domain import Check, TamperAlarm, Verdict
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.core.verdict import (
    BasisRefused,
    GateBasis,
    Graded,
    Ungradable,
    decide_verdict,
    declare_gate_basis,
    grade_episode,
)

scenarios("verdict.feature")


@dataclass
class Ctx:
    recorded: str = "state-1"
    gold: str = "state-1"
    reported: str = "state-1"
    agent_says_complete: bool = False
    task_basis: tuple[str, ...] = ("DB",)
    checks: dict[str, bool] = field(default_factory=dict)
    outcome: Verdict | TamperAlarm | Graded | Ungradable | None = None
    declared: GateBasis | BasisRefused | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def components(text: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in text.split(","))


def graded(ctx: Ctx) -> Graded:
    assert isinstance(ctx.outcome, Graded), ctx.outcome
    return ctx.outcome


@given(parsers.parse('the replay of the recorded calls gives hash "{digest}"'))
def recorded_hash(ctx: Ctx, digest: str) -> None:
    ctx.recorded = digest
    ctx.gold = digest


@given(parsers.parse('the runtime reported hash "{digest}"'))
def reported_hash(ctx: Ctx, digest: str) -> None:
    ctx.reported = digest


@given("an episode whose agent says the task is complete")
def agent_claims_completion(ctx: Ctx) -> None:
    ctx.agent_says_complete = True


@given("the replayed database differs from gold")
def replay_differs_from_gold(ctx: Ctx) -> None:
    ctx.gold = "gold-state"


@given("a task whose reward basis includes NL_ASSERTION")
def task_with_judge(ctx: Ctx) -> None:
    ctx.task_basis = ("DB", "ACTION", "NL_ASSERTION")


@given("every other check passed")
def other_checks_pass(ctx: Ctx) -> None:
    ctx.checks["ACTION"] = True


@given("the judge-scored assertion failed")
def judge_fails(ctx: Ctx) -> None:
    ctx.checks["NL_ASSERTION"] = False


@given("a task with DB, ACTION and COMMUNICATE checks")
def task_with_three_checks(ctx: Ctx) -> None:
    ctx.task_basis = ("DB", "ACTION", "COMMUNICATE")


@given("the DB and ACTION checks passed")
def db_and_action_pass(ctx: Ctx) -> None:
    ctx.checks["ACTION"] = True


@given("the COMMUNICATE check failed")
def communicate_fails(ctx: Ctx) -> None:
    ctx.checks["COMMUNICATE"] = False


@given("recorded, gold and reported hashes are equal")
def equal_hashes(ctx: Ctx) -> None:
    ctx.recorded = ctx.gold = ctx.reported = "same-state"


@when("the verdict is decided")
def decide(ctx: Ctx) -> None:
    ctx.outcome = decide_verdict(recorded=ctx.recorded, gold=ctx.gold, reported=ctx.reported)


@when(parsers.parse('the episode is graded under the gate basis "{basis}"'))
def grade_under(ctx: Ctx, basis: str) -> None:
    gate = declare_gate_basis(components(basis))
    assert isinstance(gate, GateBasis), gate
    ctx.outcome = grade_episode(
        recorded=ctx.recorded,
        gold=ctx.gold,
        reported=ctx.reported,
        checks=tuple(Check(name=name, passed=passed) for name, passed in ctx.checks.items()),
        task_basis=ctx.task_basis,
        gate=gate,
    )


@when(parsers.parse('a gate basis "{basis}" is declared'))
def declare(ctx: Ctx, basis: str) -> None:
    ctx.declared = declare_gate_basis(components(basis))


@then("a tamper alarm is raised with both hashes")
def tamper_alarm(ctx: Ctx) -> None:
    assert ctx.outcome == TamperAlarm(recorded=ctx.recorded, reported=ctx.reported)


@then("there is no pass or fail")
def no_verdict(ctx: Ctx) -> None:
    assert not isinstance(ctx.outcome, Verdict | Graded)
    assert not hasattr(ctx.outcome, "passed")


@then("the episode fails")
def episode_fails(ctx: Ctx) -> None:
    assert isinstance(ctx.outcome, Verdict)
    assert ctx.outcome.passed is False


@then("it passes")
def it_passes(ctx: Ctx) -> None:
    assert graded(ctx).verdict.passed is True


@then("the judge result is reported separately")
def judge_reported_separately(ctx: Ctx) -> None:
    result = graded(ctx)
    assert "NL_ASSERTION" not in result.verdict.basis
    assert Check(name="NL_ASSERTION", passed=False) in result.reported


@then("it is refused")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.declared, BasisRefused)
    assert "NL_ASSERTION" in ctx.declared.reason


@then("the COMMUNICATE result is reported in its own column")
def communicate_column(ctx: Ctx) -> None:
    result = graded(ctx)
    assert "COMMUNICATE" not in result.verdict.basis
    assert [c for c in result.reported if c.name == "COMMUNICATE"] == [
        Check(name="COMMUNICATE", passed=False)
    ]


@then("the episode passes on basis DB")
def passes_on_db(ctx: Ctx) -> None:
    assert isinstance(ctx.outcome, Verdict)
    assert ctx.outcome.passed is True
    assert ctx.outcome.basis == ("DB",)
