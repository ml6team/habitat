"""Step definitions for features/improver_configs.feature (design note 048). Offline: fake
services and scripted learners that record the requests control sends them."""

from pathlib import Path

import pytest
from habitat_core.context import context_id
from habitat_core.events import (
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateEvaluated,
    CandidateProposed,
)
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    improver_config_id,
    seed_config,
)
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.contexts import operator, roll_back
from habitat_control.shell.improve import improve_context, improve_harness
from habitat_control.shell.improvers import propose_config_text
from habitat_control.shell.runner import EpisodeError

from .fake_services import REGISTRY
from .meta_steps import (
    RUN,
    SEED_CONTEXT,
    Ctx,
    activate_config,
    scripted_context_learner,
    scripted_harness_learner,
    seed_active,
)

scenarios("improver_configs.feature")


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seeded(ctx: Ctx, agent: str) -> None:
    seed_active(ctx, agent)


@given(parsers.parse('budgets that cap a "{kind}" round at {cap:d} episodes'))
def capped(ctx: Ctx, kind: str, cap: int) -> None:
    ctx.edit_constitution("budgets.yaml", {"rounds": {kind: cap}})


@given("a learner that records its request")
def recording(ctx: Ctx) -> None:
    ctx.context_requests.clear()


def context_round(ctx: Ctx, agent: str, budget: int) -> None:
    ctx.result = improve_context(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=scripted_context_learner(ctx),
        budget=budget, client=ctx.fakes.client,
    )  # fmt: skip


@when(parsers.parse('a context round is asked for "{agent}" with a budget of {budget:d}'))
def asked(ctx: Ctx, agent: str, budget: int) -> None:
    try:
        context_round(ctx, agent, budget)
    except EpisodeError as error:
        ctx.error = error


@when(parsers.parse('a context round runs for "{agent}" with a budget of {budget:d}'))
def runs(ctx: Ctx, agent: str, budget: int) -> None:
    context_round(ctx, agent, budget)


@then(parsers.parse('it is refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in str(ctx.error)


@then("the learner never started")
def never_started(ctx: Ctx) -> None:
    assert ctx.context_requests == []


@when(parsers.parse("a person proposes the \"{kind}\" config '{text}'"))
def person_proposes(ctx: Ctx, kind: ImproverKind, text: str) -> None:
    try:
        ctx.result = propose_config_text(ctx.settings(), RUN, kind, text, actor=operator())
    except EpisodeError as error:
        ctx.error = error


@then(parsers.parse('the proposal is refused naming "{text}"'))
def proposal_refused(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in str(ctx.error)


@then("no improver config was proposed")
def none_proposed(ctx: Ctx) -> None:
    assert not [
        e
        for e in ctx.log()
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == "improver"
    ]


def seed_id(kind: ImproverKind) -> str:
    return improver_config_id(seed_config(kind))


@then(
    parsers.parse(
        'the seed "{kind}" config is registered and promoted once by the system as the seed'
    )
)
def seeded_once(ctx: Ctx, kind: ImproverKind) -> None:
    log = ctx.log()
    registered = [
        e
        for e in log
        if isinstance(e.payload, ArtefactRegistered) and e.payload.artefact_id == seed_id(kind)
    ]
    promoted = [
        e
        for e in log
        if isinstance(e.payload, ArtefactPromoted)
        and (e.payload.agent, e.payload.layer) == (kind, "improver")
    ]
    assert len(registered) == 1
    assert registered[0].payload.level == 1  # type: ignore[union-attr]
    assert len(promoted) == 1
    (promotion,) = promoted
    assert promotion.actor.kind == "system"
    assert promotion.payload.gate is None  # type: ignore[union-attr]
    assert promotion.payload.reason == "seed"  # type: ignore[union-attr]


@then(
    parsers.parse(
        'the learner\'s request has minibatch {size:d}, selection "{selection}", budget '
        "{budget:d}, no validation limit and no preamble"
    )
)
def todays_request(ctx: Ctx, size: int, selection: str, budget: int) -> None:
    request = ctx.context_requests[-1]
    assert request.minibatch == size
    assert request.selection == selection
    assert request.budget == budget
    assert len(request.validation) == 3  # every validation task of retail and airline
    assert request.reflection_preamble is None


def round_events(ctx: Ctx, layer: str) -> tuple[list[CandidateProposed], list[CandidateEvaluated]]:
    log = ctx.log()
    proposed = [
        e.payload
        for e in log
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == layer
    ]
    evaluated = [
        e.payload
        for e in log
        if isinstance(e.payload, CandidateEvaluated) and e.payload.layer == layer
    ]
    return proposed, evaluated


@then(parsers.parse('every proposal and evaluation of the round names the seed "{kind}" config'))
def names_seed(ctx: Ctx, kind: ImproverKind) -> None:
    layer = "harness" if kind == "optimize_anything" else "context"
    proposed, evaluated = round_events(ctx, layer)
    assert evaluated
    assert {p.improver_config for p in proposed} <= {seed_id(kind)}
    assert {e.improver_config for e in evaluated} == {seed_id(kind)}


@when(parsers.parse('a harness round runs for "{agent}" with a learner that records its request'))
def harness_round(ctx: Ctx, agent: str) -> None:
    improve_harness(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN,
        learner=scripted_harness_learner(ctx), budget=12, client=ctx.fakes.client,
    )  # fmt: skip


@then(
    parsers.parse(
        'the harness learner\'s request has minibatch {size:d}, selection "{selection}" and no '
        "additions"
    )
)
def harness_request(ctx: Ctx, size: int, selection: str) -> None:
    request = ctx.harness_requests[-1]
    assert (request.minibatch, request.selection, request.budget) == (size, selection, 12)
    assert request.objective_addition is None
    assert request.background_addition is None


@given(
    parsers.parse(
        'an active "{kind}" config with minibatch {size:d}, budget share {share:g} and the '
        'preamble "{preamble}"'
    )
)
def active_config(ctx: Ctx, kind: str, size: int, share: float, preamble: str) -> None:
    config = CONFIG_ADAPTER.validate_python(
        {"kind": kind, "minibatch": size, "budget_share": share, "reflection_preamble": preamble}
    )
    ctx.result = activate_config(ctx, config)


@then(
    parsers.parse(
        "the learner's request has minibatch {size:d}, budget {budget:d} and the preamble "
        '"{preamble}"'
    )
)
def configured_request(ctx: Ctx, size: int, budget: int, preamble: str) -> None:
    request = ctx.context_requests[-1]
    assert (request.minibatch, request.budget) == (size, budget)
    assert request.reflection_preamble == preamble


@then(parsers.parse('every proposal and evaluation of the round names the active "{kind}" config'))
def names_active(ctx: Ctx, kind: ImproverKind) -> None:
    active = active_artefact(registry(ctx.log()), kind, "improver")
    assert active is not None
    assert active != seed_id(kind)
    proposed, evaluated = round_events(ctx, "context")
    assert evaluated
    assert {e.improver_config for e in evaluated} == {active}
    assert {p.improver_config for p in proposed} == {active}


@then(
    parsers.parse(
        'it is proposed on the improver layer for "{kind}" by "{improver}" with the seed '
        '"{parent}" config as its parent'
    )
)
def proposed_by_person(ctx: Ctx, kind: ImproverKind, improver: str, parent: ImproverKind) -> None:
    proposals = [
        e
        for e in ctx.log()
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == "improver"
    ]
    (found,) = proposals
    payload = found.payload
    assert isinstance(payload, CandidateProposed)
    assert (payload.agent, payload.improver, payload.parent) == (kind, improver, seed_id(parent))
    assert payload.candidate == ctx.result
    assert found.actor.kind == "human"


@when(parsers.parse('a person rolls the improver layer of "{kind}" back'))
def rolls_back(ctx: Ctx, kind: str) -> None:
    roll_back(ctx.settings(), RUN, kind, to=None, reason="test", actor=operator(), layer="improver")


@then(parsers.parse('the seed "{kind}" config is active again'))
def seed_again(ctx: Ctx, kind: ImproverKind) -> None:
    assert active_artefact(registry(ctx.log()), kind, "improver") == seed_id(kind)


@then(parsers.parse('the active context of "{agent}" is unchanged'))
def context_unchanged(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.log()), agent, "context") == context_id(SEED_CONTEXT)
