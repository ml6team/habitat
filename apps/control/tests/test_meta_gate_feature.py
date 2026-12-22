"""Step definitions for features/meta_gate.feature (design note 050). Offline: fake services
and scripted learners; the probe rounds run through the real job APIs."""

from pathlib import Path

import pytest
from habitat_core.events import GateDecided, MetaEvaluated
from habitat_core.improvers import CONFIG_ADAPTER, improver_config_id
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.contexts import operator
from habitat_control.shell.gate import GateRefusedError
from habitat_control.shell.improve import improve_context
from habitat_control.shell.improvers import propose_config_text, resolve_config
from habitat_control.shell.meta import improve_meta
from habitat_control.shell.meta_gate import MetaGateRun, run_improver_gate
from habitat_control.shell.runner import ensure_run

from .fake_services import REGISTRY
from .meta_steps import RUN, Ctx, scripted_context_learner, scripted_meta_learner, seed_active

scenarios("meta_gate.feature")

MINIBATCH_5 = CONFIG_ADAPTER.validate_python({"kind": "gepa", "minibatch": 5})


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seeded(ctx: Ctx, agent: str) -> None:
    seed_active(ctx, agent)


@given("a context learner that finds the better instruction only with a minibatch of at least 5")
def finds_better(ctx: Ctx) -> None:
    ctx.finds_better = True


@given(
    parsers.parse(
        'a meta learner that evaluates the seed "{kind}" config and one with minibatch 5 on '
        "seeds 0 and 1"
    )
)
def plain_learner(ctx: Ctx, kind: str) -> None:
    ctx.meta_learner = scripted_meta_learner(ctx, layered=False)


@given(parsers.parse('a meta round for "{kind}" probing "{agent}" has run'))
def meta_round(ctx: Ctx, kind: str, agent: str) -> None:
    found = improve_meta(
        ctx.settings(), REGISTRY, kind="gepa", probe_agent=agent, run_id=RUN,
        learner=ctx.meta_learner, learners=ctx.learners(), client=ctx.fakes.client,
    )  # fmt: skip
    assert found.best == improver_config_id(MINIBATCH_5)


@given(parsers.parse('a person\'s "{kind}" config with minibatch {size:d}'))
def persons_config(ctx: Ctx, kind: str, size: int) -> None:
    propose_config_text(ctx.settings(), RUN, "gepa", f'{{"minibatch": {size}}}', actor=operator())


@given("an envelope whose improvers may change nothing")
def frozen(ctx: Ctx) -> None:
    ctx.edit_constitution(
        "envelope.yaml", {"improvers": {"may_change": [], "code": "human_approval"}}
    )


def gate(ctx: Ctx, candidate: str, agent: str, answer: bool | None = None) -> None:
    try:
        ctx.result = run_improver_gate(
            ctx.settings(), REGISTRY, kind="gepa", candidate=candidate, probe_agent=agent,
            run_id=RUN, approve=lambda _: answer, person=operator(), learners=ctx.learners(),
            client=ctx.fakes.client,
        )  # fmt: skip
    except GateRefusedError as error:
        ctx.error = error


@when(parsers.parse('the meta gate is asked for an unproposed "{kind}" config probing "{agent}"'))
def unproposed(ctx: Ctx, kind: str, agent: str) -> None:
    settings = ctx.settings()
    resolve_config(settings, ensure_run(settings, RUN), "gepa")
    gate(ctx, improver_config_id(MINIBATCH_5), agent)


@then(parsers.parse('the gate refuses naming "{text}"'))
def refuses(ctx: Ctx, text: str) -> None:
    assert ctx.error is not None
    assert text in str(ctx.error)


@then("no probe run was started")
def no_probe_run(ctx: Ctx) -> None:
    assert ctx.probe_runs() == []


@when(parsers.parse('the meta gate decides on it probing "{agent}"'))
def decides_on_it(ctx: Ctx, agent: str) -> None:
    gate(ctx, improver_config_id(MINIBATCH_5), agent)


def outcome(ctx: Ctx) -> MetaGateRun:
    assert isinstance(ctx.result, MetaGateRun), ctx.error
    return ctx.result


@then(parsers.parse('the outcome is "{expected}" on the envelope'))
def on_envelope(ctx: Ctx, expected: str) -> None:
    found = outcome(ctx)
    assert found.decision.outcome == expected
    envelope = next(r for r in found.decision.reasons if r.rule == "envelope")
    assert envelope.verdict == "reject"
    assert "improvers.may_change" in envelope.text


@when(
    parsers.parse(
        'the meta gate decides on the config with minibatch 5 probing "{agent}", the person '
        "approving"
    )
)
def decides_approving(ctx: Ctx, agent: str) -> None:
    gate(ctx, improver_config_id(MINIBATCH_5), agent, answer=True)


def gate_probes(ctx: Ctx) -> list[MetaEvaluated]:
    return [
        e.payload
        for e in ctx.log()
        if isinstance(e.payload, MetaEvaluated) and e.payload.purpose == "gate"
    ]


@then(
    parsers.parse(
        "the gate's probes ran on the fresh seeds {first:d} and {second:d}, both arms of a seed "
        "in the same probe run"
    )
)
def fresh(ctx: Ctx, first: int, second: int) -> None:
    found = gate_probes(ctx)
    assert outcome(ctx).seeds == (first, second)
    assert sorted({p.seed for p in found}) == [first, second]
    for seed in (first, second):
        mine = [p for p in found if p.seed == seed]
        assert len(mine) == 2
        assert len({p.probe_run for p in mine}) == 1
        assert {p.config for p in mine} == {
            improver_config_id(MINIBATCH_5),
            active_or_seed_before(ctx),
        }


def active_or_seed_before(ctx: Ctx) -> str:
    decision = next(e.payload for e in ctx.log() if isinstance(e.payload, GateDecided))
    return decision.incumbent


@then(parsers.parse('every gate probe is recorded with the purpose "{purpose}"'))
def purpose(ctx: Ctx, purpose: str) -> None:
    found = gate_probes(ctx)
    assert len(found) == 4
    assert all(p.purpose == purpose and p.improver_config is None for p in found)


@then(
    parsers.parse(
        'the decision is on the improver layer for "{kind}" with two seed pairs and the outcome '
        '"{expected}"'
    )
)
def decision(ctx: Ctx, kind: str, expected: str) -> None:
    (found,) = [e.payload for e in ctx.log() if isinstance(e.payload, GateDecided)]
    assert (found.agent, found.layer, found.outcome) == (kind, "improver", expected)
    assert found.meta is not None
    assert len(found.meta.pairs) == 2
    assert found.meta.diff == pytest.approx(50.0)
    assert found.validation is None
    assert found.sealed is None


@then(parsers.parse('the config with minibatch 5 is the active "{kind}" config'))
def active(ctx: Ctx, kind: str) -> None:
    assert outcome(ctx).promoted
    assert active_artefact(registry(ctx.log()), kind, "improver") == improver_config_id(MINIBATCH_5)


@when(parsers.parse('a context round runs for "{agent}" with a learner that records its request'))
def context_round(ctx: Ctx, agent: str) -> None:
    ctx.context_requests.clear()
    improve_context(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=scripted_context_learner(ctx),
        budget=16, client=ctx.fakes.client,
    )  # fmt: skip


@then(parsers.parse("the learner's request has minibatch {size:d}"))
def minibatch(ctx: Ctx, size: int) -> None:
    assert ctx.context_requests[-1].minibatch == size
