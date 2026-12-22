"""Step definitions for features/policy_digest.feature (design note 107 §6). Pure."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.digest import (
    Clause,
    Coverage,
    PolicyDigest,
    PolicyRule,
    coverage,
    policy_clauses,
    policy_digest_of,
)

scenarios("policy_digest.feature")


class Ctx:
    def __init__(self) -> None:
        self.policy = ""
        self.clauses: tuple[Clause, ...] = ()
        self.digest: PolicyDigest | None = None
        self.coverage: Coverage | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _rule(rule_id: str, *clauses: str) -> PolicyRule:
    return PolicyRule(id=rule_id, kind="action", text=f"Rule {rule_id}.", clauses=clauses)


def _complete(policy: str) -> PolicyDigest:
    return PolicyDigest(
        policy=policy_digest_of(policy),
        rules=(
            _rule("R1", "cancel-a-pending-order.1"),
            _rule("R2", "cancel-a-pending-order.2"),
            _rule("R3", "returns.1"),
        ),
        background=("retail-policy.1",),
    )


@given("the policy", target_fixture="policy")
def the_policy(ctx: Ctx, docstring: str) -> str:
    ctx.policy = docstring
    return docstring


@when("the policy is split into clauses")
def split(ctx: Ctx) -> None:
    ctx.clauses = policy_clauses(ctx.policy)


@then(parsers.parse('the clauses are "{a}", "{b}", "{c}" and "{d}"'))
def clause_ids(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    assert tuple(c.id for c in ctx.clauses) == (a, b, c, d)
    assert ctx.clauses[1].text == "Authenticate the user first."


@given(parsers.parse('a digest whose rules cite "{first}" and "{second}"'))
def partial(ctx: Ctx, first: str, second: str) -> None:
    ctx.digest = PolicyDigest(
        policy=policy_digest_of(ctx.policy), rules=(_rule("R1", first), _rule("R2", second))
    )


@given(parsers.parse('whose background lists "{clause}"'))
def background(ctx: Ctx, clause: str) -> None:
    assert ctx.digest is not None
    ctx.digest = ctx.digest.model_copy(update={"background": (clause,)})


@given(parsers.parse('a complete digest with one more rule citing "{clause}"'))
def unknown_clause(ctx: Ctx, clause: str) -> None:
    found = _complete(ctx.policy)
    ctx.digest = found.model_copy(update={"rules": (*found.rules, _rule("R9", clause))})


@given("a complete digest written from another policy text")
def stale(ctx: Ctx) -> None:
    ctx.digest = _complete(ctx.policy).model_copy(
        update={"policy": policy_digest_of(ctx.policy + "\nA new clause.")}
    )


@given(parsers.parse('a complete digest with two rules "{rule}"'))
def repeated(ctx: Ctx, rule: str) -> None:
    found = _complete(ctx.policy)
    ctx.digest = found.model_copy(update={"rules": (*found.rules, _rule(rule, "returns.1"))})


@given("a complete digest")
def complete(ctx: Ctx) -> None:
    ctx.digest = _complete(ctx.policy)


@when("its coverage is checked")
def check(ctx: Ctx) -> None:
    assert ctx.digest is not None
    ctx.coverage = coverage(ctx.digest, ctx.policy)


@then(parsers.parse('it fails naming the uncovered clause "{clause}"'))
def uncovered(ctx: Ctx, clause: str) -> None:
    assert ctx.coverage is not None
    assert not ctx.coverage.passed
    assert ctx.coverage.uncovered == (clause,)


@then(parsers.parse('it fails naming the unknown clause "{clause}"'))
def unknown(ctx: Ctx, clause: str) -> None:
    assert ctx.coverage is not None
    assert not ctx.coverage.passed
    assert ctx.coverage.unknown == (clause,)


@then("it fails saying the digest is stale")
def is_stale(ctx: Ctx) -> None:
    assert ctx.coverage is not None
    assert not ctx.coverage.passed
    assert ctx.coverage.stale


@then(parsers.parse('it fails naming the repeated rule "{rule}"'))
def repeated_rule(ctx: Ctx, rule: str) -> None:
    assert ctx.coverage is not None
    assert not ctx.coverage.passed
    assert ctx.coverage.repeated == (rule,)


@then("it passes")
def passes(ctx: Ctx) -> None:
    assert ctx.coverage is not None
    assert ctx.coverage.passed, ctx.coverage
