"""Step definitions for features/evidence_rank.feature (design note 167, part 6: the
ranking of candidates, the retry rule and the simple ranking beside it)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.evidence_rank import Proposal, Range, Ranking, Tried, rank

scenarios("../features/evidence_rank.feature")

REVERTED = Tried(
    intervention="hide transfer_to_human_agents", hypothesis="transfers are mistakes",
    scope="dev: denials", outcome="reverted",
)  # fmt: skip


@dataclass
class Ctx:
    proposals: list[Proposal] = field(default_factory=list[Proposal])
    tried: list[Tried] = field(default_factory=list[Tried])
    ranking: Ranking | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _proposal(name: str, affected: float, **given: Any) -> Proposal:
    return Proposal.model_validate(
        {
            "name": name, "affected_per_1000": affected,
            "improvement": Range(low=0.3, high=0.5), "minutes": Range(low=30, high=40),
            **given,
        }
    )  # fmt: skip


def _found(ctx: Ctx) -> Ranking:
    assert ctx.ranking is not None
    return ctx.ranking


@given(
    parsers.parse(
        'a candidate "{name}" for {affected:d} per 1,000 that repeats a reverted intervention'
    )
)
def repeats(ctx: Ctx, name: str, affected: int) -> None:
    ctx.tried.append(REVERTED)
    ctx.proposals.append(
        _proposal(
            name, affected, intervention=REVERTED.intervention,
            hypothesis=REVERTED.hypothesis, scope=REVERTED.scope,
        )
    )  # fmt: skip


@given(parsers.parse('the candidate changes its "{what}"'))
def changes(ctx: Ctx, what: str) -> None:
    update = {"purpose": "replicate"} if what == "purpose" else {what: "another"}
    ctx.proposals[-1] = ctx.proposals[-1].model_copy(update=update)


@given(
    parsers.parse(
        'a candidate "{name}" for {affected:d} per 1,000 with harm of {low:d} to {high:d} per 1,000'
    )
)
def harmful(ctx: Ctx, name: str, affected: int, low: int, high: int) -> None:
    ctx.proposals.append(_proposal(name, affected, harm_per_1000=Range(low=low, high=high)))


@given(
    parsers.parse(
        'a candidate "{name}" for {affected:d} per 1,000 whose cheapest telling observation '
        'is "{telling}" in {minutes:d} minutes'
    )
)
def telling(ctx: Ctx, name: str, affected: int, telling: str, minutes: int) -> None:
    ctx.proposals.append(_proposal(name, affected, telling=telling, telling_minutes=minutes))


@given(
    parsers.parse('a candidate "{name}" for {affected:d} per 1,000 in an under-sampled department')
)
def under_sampled(ctx: Ctx, name: str, affected: int) -> None:
    ctx.proposals.append(_proposal(name, affected, under_sampled=True))


@given(parsers.parse('a candidate "{name}" for {affected:d} per 1,000'))
def candidate(ctx: Ctx, name: str, affected: int) -> None:
    ctx.proposals.append(_proposal(name, affected))


@when("the candidates are ranked")
def ranked(ctx: Ctx) -> None:
    ctx.ranking = rank(ctx.proposals, ctx.tried)


@then(parsers.parse('"{name}" ranks first'))
def first(ctx: Ctx, name: str) -> None:
    assert _found(ctx).ranked[0].proposal.name == name


@then(parsers.parse('"{name}" is left out, saying "{why}"'))
def left_out(ctx: Ctx, name: str, why: str) -> None:
    found = {item.name: item.why for item in _found(ctx).left_out}
    assert why in found[name]
    assert name not in [r.proposal.name for r in _found(ctx).ranked]


@then(parsers.parse('the simple ranking puts "{name}" first'))
def simple_first(ctx: Ctx, name: str) -> None:
    assert _found(ctx).simple[0] == name


@then(parsers.parse('the line of "{name}" names "{a}", "{b}", "{c}" and "{d}"'))
def line_names(ctx: Ctx, name: str, a: str, b: str, c: str, d: str) -> None:
    line = next(r.text for r in _found(ctx).ranked if r.proposal.name == name)
    for said in (a, b, c, d):
        assert said in line


@then(parsers.parse('the order of "{one}" and "{two}" is not decided'))
def not_decided(ctx: Ctx, one: str, two: str) -> None:
    assert {one, two} in [set(pair) for pair in _found(ctx).undecided]


@then(parsers.parse('the next observation is "{said}"'))
def next_observation(ctx: Ctx, said: str) -> None:
    assert _found(ctx).next_observation == said


@then(parsers.parse('the exploration list holds "{name}"'))
def explores(ctx: Ctx, name: str) -> None:
    assert name in _found(ctx).explore
