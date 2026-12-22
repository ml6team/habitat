"""Step definitions for features/evidence_report.feature (design note 167, part 9: coverage
by risk, tokens reconciled, and the kind of a claim). The token counts are the aggregates of
the review of 16 Dec 2026."""

from dataclasses import dataclass

import pytest
from pytest_bdd import given, parsers, scenarios, then

from habitat_core.evidence_report import (
    Claim,
    Coverage,
    Reconciliation,
    claim,
    coverage,
)

scenarios("../features/evidence_report.feature")


@dataclass
class Ctx:
    risks: tuple[str, ...] = ()
    coverage: Coverage | None = None
    moves: tuple[int, int] = (0, 0)
    reconciled: Reconciliation | None = None
    claim: Claim | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('the risks "{risks}"'))
def risks(ctx: Ctx, risks: str) -> None:
    ctx.risks = tuple(r.strip() for r in risks.split(","))


@given(parsers.parse('{count:d} guard points that hold, none at "{one}" or "{two}"'))
def guards(ctx: Ctx, count: int, one: str, two: str) -> None:
    held = {"required_handoff": count // 2, "valid_denial": count - count // 2, one: 0, two: 0}
    ctx.coverage = coverage(ctx.risks, held)


@given(
    parsers.parse(
        "a result of {points:f} points on {groups:d} held-out groups, {used:d} of them used "
        "before, with {check} covering check"
    )
)
def result(ctx: Ctx, points: float, groups: int, used: int, check: str) -> None:
    ctx.claim = claim(points, groups, used, check == "a")


@given(
    parsers.parse(
        "a result of {points:d} points on {groups:d} held-out groups, {used:d} of them used "
        "before, with {check} covering check"
    )
)
def result_whole(ctx: Ctx, points: int, groups: int, used: int, check: str) -> None:
    ctx.claim = claim(float(points), groups, used, check == "a")


@given(
    parsers.parse("moves that recorded {tokens:d} tokens, {reused:d} of them read from the record")
)
def moves(ctx: Ctx, tokens: int, reused: int) -> None:
    ctx.moves = (tokens, reused)


@given(parsers.parse("model calls of {tokens:d} tokens, of which checks used {checks:d}"))
def calls(ctx: Ctx, tokens: int, checks: int) -> None:
    ctx.reconciled = Reconciliation(
        move_tokens=ctx.moves[0], reused=ctx.moves[1], call_tokens=tokens, checks=checks
    )


def _coverage(ctx: Ctx) -> Coverage:
    assert ctx.coverage is not None
    return ctx.coverage


def _claim(ctx: Ctx) -> Claim:
    assert ctx.claim is not None
    return ctx.claim


def _reconciled(ctx: Ctx) -> Reconciliation:
    assert ctx.reconciled is not None
    return ctx.reconciled


@then(parsers.parse('the coverage names "{risks}" as not covered'))
def not_covered(ctx: Ctx, risks: str) -> None:
    assert ", ".join(_coverage(ctx).missing) == risks
    assert risks in _coverage(ctx).text


@then("the coverage does not read as preserved")
def not_preserved(ctx: Ctx) -> None:
    assert not _coverage(ctx).preserved
    assert "not shown preserved" in _coverage(ctx).text


@then("the coverage names nothing as not covered")
def all_covered(ctx: Ctx) -> None:
    assert _coverage(ctx).missing == ()
    assert _coverage(ctx).preserved


@then(parsers.parse('the claim reads "{kind}"'))
def reads(ctx: Ctx, kind: str) -> None:
    assert _claim(ctx).kind == kind


@then(parsers.parse('it says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    assert words in _claim(ctx).text


@then(parsers.parse("it gives {points:f} verified points"))
def verified_points(ctx: Ctx, points: float) -> None:
    assert _claim(ctx).verified_points == points


@then(parsers.parse("it gives {points:d} verified points"))
def verified_whole(ctx: Ctx, points: int) -> None:
    assert _claim(ctx).verified_points == points


@then(parsers.parse("{performed:d} tokens of moves were performed and {reused:d} reused"))
def performed(ctx: Ctx, performed: int, reused: int) -> None:
    assert (_reconciled(ctx).performed, _reconciled(ctx).reused) == (performed, reused)


@then(parsers.parse("{outside:d} tokens of calls are in no move"))
def outside(ctx: Ctx, outside: int) -> None:
    assert _reconciled(ctx).outside == outside


@then(parsers.parse("the calls exceed the moves by {percent:d} percent"))
def exceed(ctx: Ctx, percent: int) -> None:
    assert _reconciled(ctx).excess_percent == percent
