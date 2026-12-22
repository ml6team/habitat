"""Step definitions for features/approvals.feature (design note 054)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.approvals import Answer, answer, pending
from habitat_core.events import ArtefactPromoted, Layer, Log, PromotionDeclined
from habitat_core.problems import Problem
from habitat_core.state import check
from tests import layer_logs as lg

scenarios("approvals.feature")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.layer = "context"
        self.candidate = ""
        self.incumbent = ""
        self.seq = -1
        self.result: Answer | Problem | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def recommend(ctx: Ctx, layer: Layer, outcome: str = "promote", mode: str = "supervised") -> None:
    """Seed the layer (and promote one successor for context, so a rollback can go back),
    then a candidate decided against the active artefact."""
    if not any(e.payload.type == "ArtefactPromoted" and e.payload.layer == layer for e in ctx.log):
        ctx.log = lg.seed(ctx.log, "ava", layer)
        ctx.incumbent = lg.art(layer, "ava", 1)
        if layer == "context":
            ctx.log, ctx.incumbent = lg.improve(ctx.log, "ava", layer, ctx.incumbent, 2)
    n = 10 + len(ctx.log)
    ctx.candidate = lg.art(layer, "ava", n)
    ctx.log = lg.propose(ctx.log, "ava", layer, ctx.candidate, ctx.incumbent)
    ctx.log = lg.decide(
        ctx.log, "ava", layer, ctx.candidate, ctx.incumbent, outcome,  # type: ignore[arg-type]
        mode=mode,  # type: ignore[arg-type]
    )  # fmt: skip
    ctx.layer = layer
    ctx.seq = lg.last_seq(ctx.log)


@given(parsers.parse('a supervised recommendation of a {layer} candidate for "{agent}"'))
def supervised(ctx: Ctx, layer: Layer, agent: str) -> None:
    recommend(ctx, layer)


@given(parsers.parse('a hold of a {layer} candidate for "{agent}"'))
def held(ctx: Ctx, layer: Layer, agent: str) -> None:
    recommend(ctx, layer, outcome="hold")


@given(parsers.parse('a rejection of a {layer} candidate for "{agent}"'))
def rejected(ctx: Ctx, layer: Layer, agent: str) -> None:
    recommend(ctx, layer, outcome="reject")


@given(parsers.parse('a person then rolled back "{agent}"\'s context to another artefact'))
def rolled_back(ctx: Ctx, agent: str) -> None:
    ctx.log = lg.roll_back(ctx.log, agent, "context", ctx.incumbent, lg.art("context", agent, 1))
    assert check(ctx.log) == ()


@given("a person declined it")
def declined(ctx: Ctx) -> None:
    ctx.log = lg.decline(ctx.log, "ava", ctx.layer, ctx.candidate, ctx.seq)


@given("a second decision on the same candidate")
def second_decision(ctx: Ctx) -> None:
    ctx.log = lg.decide(ctx.log, "ava", ctx.layer, ctx.candidate, ctx.incumbent, "promote")


@given("a second context candidate recommended in supervised mode")
def second_candidate(ctx: Ctx) -> None:
    recommend(ctx, "context")


def _answer(ctx: Ctx, approve: bool, seq: int | None) -> None:
    ctx.result = answer(ctx.log, "ava", ctx.layer, seq, approve=approve, reason="a person decided")


@when("a person approves the decision")
@when("a person approves the first decision")
def approve(ctx: Ctx) -> None:
    first = next(
        e.seq
        for e in ctx.log
        if e.payload.type == "GateDecided" and e.payload.candidate == ctx.candidate
    )
    _answer(ctx, True, first)


@when("a person declines the decision")
def decline(ctx: Ctx) -> None:
    _answer(ctx, False, ctx.seq)


@when(parsers.parse("a person {answers} the decision"))
def answers(ctx: Ctx, answers: str) -> None:
    _answer(ctx, answers == "approves", ctx.seq)


@when("a person approves without naming a decision")
def approve_latest(ctx: Ctx) -> None:
    _answer(ctx, True, None)


def problem(ctx: Ctx) -> Problem:
    assert isinstance(ctx.result, Problem), ctx.result
    return ctx.result


@then("it is refused naming the active artefact")
def refused_incumbent(ctx: Ctx) -> None:
    found = problem(ctx)
    assert found.code == "incumbent_changed"
    assert lg.art("context", "ava", 1) in found.message


@then("it is refused as already answered")
def refused_answered(ctx: Ctx) -> None:
    assert problem(ctx).code == "decision_answered"


@then("it is refused as superseded")
def refused_superseded(ctx: Ctx) -> None:
    assert problem(ctx).code == "decision_superseded"


@then("it is refused as rejected")
def refused_rejected(ctx: Ctx) -> None:
    assert problem(ctx).code == "decision_rejected"
    assert pending(ctx.log, "ava", ctx.layer) == ()


@then(
    parsers.parse(
        "the log gains {event} naming the candidate, the incumbent and the decision's seq"
    )
)
def gains(ctx: Ctx, event: str) -> None:
    assert ctx.result is not None
    assert not isinstance(ctx.result, Problem), ctx.result
    assert ctx.result.type == event
    if isinstance(ctx.result, ArtefactPromoted):
        assert (ctx.result.artefact, ctx.result.previous) == (ctx.candidate, ctx.incumbent)
    if isinstance(ctx.result, PromotionDeclined):
        assert ctx.result.candidate == ctx.candidate
    assert ctx.result.gate == ctx.seq
    ctx.log = lg.add(ctx.log, ctx.result, lg.PERSON)


@then("the log checks clean")
def clean(ctx: Ctx) -> None:
    assert check(ctx.log) == ()
    assert pending(ctx.log, "ava", ctx.layer) == ()


@then("the second candidate is promoted")
def second_promoted(ctx: Ctx) -> None:
    assert isinstance(ctx.result, ArtefactPromoted), ctx.result
    assert ctx.result.artefact == ctx.candidate
    assert ctx.result.gate == ctx.seq
    assert check(lg.add(ctx.log, ctx.result, lg.PERSON)) == ()
