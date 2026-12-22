"""Step definitions for features/tracked.feature (design note 171, part 4: the tracker's
interventions indexed by keys, never by text). Synthetic records only."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.harness_loop import CheckLedger
from habitat_core.harness_records import EffectRange, LoopResult
from habitat_core.tracked import (
    InterventionFacts,
    InterventionKeys,
    TrackedIntervention,
    index,
    related,
)

scenarios("../features/tracked.feature")

BOOKING_HARM = "a harm to the booking slice"


@dataclass
class Ctx:
    facts: list[InterventionFacts] = field(default_factory=list[InterventionFacts])
    ledger: CheckLedger = field(default_factory=CheckLedger)
    summary: str = ""
    tracked: tuple[TrackedIntervention, ...] = ()
    found: tuple[TrackedIntervention, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _result(**fields: Any) -> LoopResult:
    base: dict[str, Any] = {
        "diagnosis": "sha256:d", "change_set": "sha256:c", "verdict": "adopted",
        "text": "adopted", "gain_points": 20.0, "trial_with": {"passed": 3, "played": 3},
        "trial_without": {"passed": 0, "played": 3}, "held_with": {"passed": 4, "played": 4},
        "held_without": {"passed": 0, "played": 4}, "tasks_won": 4, "tasks_lost": 0,
        "tasks_tied": 0, "p": 0.0625, "rule": "by the rule: would adopt", "rule_adopts": True,
    }  # fmt: skip
    return LoopResult.model_validate({**base, **fields})


def _facts(**fields: Any) -> InterventionFacts:
    base: dict[str, Any] = {
        "record": "sha256:c1", "loop": 1,
        "keys": InterventionKeys(agent="dev", lever="context", mechanism="wrong_write"),
        "predicts": "the wrong writes stop", "effect": EffectRange(low=10, high=30),
        "result": _result(), "minutes": 42.5, "tokens": 120_000, "policy": "sha256:p1",
    }  # fmt: skip
    return InterventionFacts.model_validate({**base, **fields})


def _dev(ctx: Ctx) -> TrackedIntervention:
    (found,) = [t for t in ctx.tracked if t.keys.agent == "dev"]
    return found


@given(
    parsers.parse(
        'Dev\'s context change was adopted in learning loop 1 and its entry says "{summary}"'
    )
)
def adopted_summary(ctx: Ctx, summary: str) -> None:
    ctx.facts.append(_facts())
    ctx.summary = summary
    ctx.ledger = CheckLedger(provisional=(1,))


@given("the end check reverted learning loop 1")
def reverted_by_check(ctx: Ctx) -> None:
    ctx.ledger = CheckLedger(
        provisional=(1,), reverted=(1,), reverted_why=((1, "the shopping trip broke"),)
    )


@given("Dev's context change was adopted in learning loop 1 and a check covered it")
def covered(ctx: Ctx) -> None:
    ctx.facts.append(_facts())
    ctx.ledger = CheckLedger(provisional=(1,), checked=(1,))


@given(
    parsers.parse(
        'Dev\'s context change for "{kind}" was reverted with a harm to the booking slice'
    )
)
def reverted_with_harm(ctx: Ctx, kind: str) -> None:
    ctx.facts.append(
        _facts(
            keys=InterventionKeys(agent="dev", lever="context", mechanism=kind),
            harms=(BOOKING_HARM,),
        )
    )
    ctx.ledger = CheckLedger(provisional=(1,), reverted=(1,))
    ctx.tracked = index(ctx.facts, ctx.ledger)


@given(parsers.parse('Dev\'s harness change hid "{tool}" and was reverted'))
def hid_and_reverted(ctx: Ctx, tool: str) -> None:
    ctx.facts.append(
        _facts(keys=InterventionKeys(agent="dev", lever="harness", mechanism="", tools=(tool,)))
    )
    ctx.ledger = CheckLedger(provisional=(1,), reverted=(1,))
    ctx.tracked = index(ctx.facts, ctx.ledger)


@given(parsers.parse('Dev\'s context change was adopted under the policy "{policy}"'))
def under_policy(ctx: Ctx, policy: str) -> None:
    ctx.facts.append(_facts(policy=policy))
    ctx.ledger = CheckLedger(provisional=(1,), checked=(1,))


@when("the interventions are indexed")
def indexed(ctx: Ctx) -> None:
    ctx.tracked = index(ctx.facts, ctx.ledger)


@when(parsers.parse('the interventions are indexed under the policy "{policy}"'))
def indexed_under(ctx: Ctx, policy: str) -> None:
    ctx.tracked = index(ctx.facts, ctx.ledger, policy)


@when(parsers.parse("a plan for Kai's context on \"{kind}\" is worded like Dev's"))
def kai_plan(ctx: Ctx, kind: str) -> None:
    ctx.found = related(InterventionKeys(agent="kai", lever="context", mechanism=kind), ctx.tracked)


@when(parsers.parse('a plan for Dev\'s context on "{kind}" is worded differently'))
def dev_plan(ctx: Ctx, kind: str) -> None:
    ctx.found = related(InterventionKeys(agent="dev", lever="context", mechanism=kind), ctx.tracked)


@when(parsers.parse('a plan for Dev\'s context needs "{tool}"'))
def dev_needs(ctx: Ctx, tool: str) -> None:
    asked = InterventionKeys(agent="dev", lever="context", mechanism="wrong_write", tools=(tool,))
    ctx.found = related(asked, ctx.tracked)


@then(parsers.parse('Dev\'s context change reads "{status}"'))
def reads(ctx: Ctx, status: str) -> None:
    assert _dev(ctx).status == status, (_dev(ctx).text, ctx.summary)


@then("it retrieves no tracked intervention")
def none_found(ctx: Ctx) -> None:
    assert ctx.found == ()


@then(parsers.parse('it retrieves Dev\'s reverted change, saying "{words}"'))
def found_harm(ctx: Ctx, words: str) -> None:
    (found,) = ctx.found
    assert found.status == "reverted"
    assert words in found.text


@then("it retrieves Dev's reverted change")
def found_by_tool(ctx: Ctx) -> None:
    (found,) = ctx.found
    assert found.status == "reverted"


@then("it gives what it predicted beside what was observed, and its minutes and tokens")
def predicted(ctx: Ctx) -> None:
    text = _dev(ctx).text
    assert "predicted 10 to 30 points, the wrong writes stop" in text
    assert "observed 20 points on held-out cases" in text
    assert "42.5 minutes, 120,000 tokens" in text


@then(parsers.parse('Dev\'s context change says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    assert words in _dev(ctx).text


@then("Dev's context change says nothing of revalidation")
def no_revalidation(ctx: Ctx) -> None:
    assert not _dev(ctx).revalidate
