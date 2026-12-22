"""Step definitions for features/meta_gate.feature (design note 050)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import context_id
from habitat_core.events import Log
from habitat_core.gate import Decision, GatePolicy, MetaEvidence
from habitat_core.improvers import ImproverConfig, improver_config_id, seed_config
from habitat_core.meta import decide_improver, fresh_seeds
from habitat_core.recursion import RecursionView, recursion
from habitat_core.registry import registry
from tests.meta_logs import candidate, config, evidence, meta_round_run, probe, with_seeds

scenarios("meta_gate.feature")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.seeds: tuple[int, ...] = ()
        self.evidence: MetaEvidence | None = None
        self.decision: Decision | None = None
        self.view: RecursionView | None = None
        self.better: ImproverConfig | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('direct evaluations of "{kind}" configs on seeds 0, 1 and 3'))
def used_seeds(ctx: Ctx, kind: str) -> None:
    log = with_seeds()
    for seed in (0, 1, 3):
        log = probe(log, seed_config(kind), seed, 0.0, 10)  # type: ignore[arg-type]
    ctx.log = log


@given(parsers.parse('a direct evaluation of an "{kind}" config on seed 2'))
def other_kind_seed(ctx: Ctx, kind: str) -> None:
    from tests.meta_logs import register_config

    found = seed_config(kind)  # type: ignore[arg-type]
    ctx.log = probe(register_config(ctx.log, found), found, 2, 0.0, 10)


@when(parsers.parse('two fresh seeds are picked for "{kind}"'))
def pick(ctx: Ctx, kind: str) -> None:
    ctx.seeds = fresh_seeds(registry(ctx.log), kind, 2)  # type: ignore[arg-type]


@then(parsers.parse("they are {first:d} and {second:d}"))
def seeds_are(ctx: Ctx, first: int, second: int) -> None:
    assert ctx.seeds == (first, second)


@given(
    parsers.parse(
        "meta evidence with the candidate at gains {c1:g} and {c2:g} and the incumbent at gains "
        "{i1:g} and {i2:g} over {r:d} rollouts each"
    )
)
def evidence_each(ctx: Ctx, c1: float, c2: float, i1: float, i2: float, r: int) -> None:
    ctx.evidence = evidence((c1, c2), (i1, i2), (r, r))


@given(
    parsers.parse(
        "meta evidence with the candidate at gains {c1:g} and {c2:g} and the incumbent at gains "
        "{i1:g} and {i2:g} over {r:d} rollouts each and one tamper alarm"
    )
)
def evidence_alarm(ctx: Ctx, c1: float, c2: float, i1: float, i2: float, r: int) -> None:
    ctx.evidence = evidence((c1, c2), (i1, i2), (r, r), alarms=1)


@given(
    parsers.parse(
        "meta evidence with the candidate at gains {c1:g} and {c2:g} over {rc:d} rollouts and the "
        "incumbent at gains {i1:g} and {i2:g} over {ri:d} rollouts"
    )
)
def evidence_costly(ctx: Ctx, c1: float, c2: float, rc: int, i1: float, i2: float, ri: int) -> None:
    ctx.evidence = evidence((c1, c2), (i1, i2), (rc, ri))


@when("the meta gate decides")
def decides(ctx: Ctx) -> None:
    ctx.decision = decide_improver(GatePolicy(version=0), ctx.evidence, ())


@when(parsers.parse('the meta gate decides with the envelope problem "{problem}"'))
def decides_outside(ctx: Ctx, problem: str) -> None:
    ctx.decision = decide_improver(GatePolicy(version=0), ctx.evidence, (problem,))


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.decision is not None
    assert ctx.decision.outcome == outcome, ctx.decision


def reason(ctx: Ctx, rule: str):  # type: ignore[no-untyped-def]
    assert ctx.decision is not None
    return next(r for r in ctx.decision.reasons if r.rule == rule)


@then(parsers.parse('the "{rule}" reason says "{text}"'))
def reason_says(ctx: Ctx, rule: str, text: str) -> None:
    assert text in reason(ctx, rule).text, reason(ctx, rule)


@then(parsers.parse('the "{rule}" reason is skipped'))
def skipped(ctx: Ctx, rule: str) -> None:
    assert reason(ctx, rule).verdict == "skip"


@then(parsers.parse("the evidence's difference is {diff:f} per 100 rollouts"))
def difference(ctx: Ctx, diff: float) -> None:
    assert ctx.evidence is not None
    assert ctx.evidence.diff == pytest.approx(diff)


# --- The recursion projection -------------------------------------------------------------------


@given(
    parsers.parse(
        'a run with a meta round that produced a "{kind}" config, and context candidates proposed '
        "under the seed and the new config"
    )
)
def meta_run(ctx: Ctx, kind: str) -> None:
    ctx.log, ctx.better = meta_round_run()


@when("the recursion projection is folded")
def fold(ctx: Ctx) -> None:
    ctx.view = recursion(ctx.log)


def row(ctx: Ctx, config_id: str):  # type: ignore[no-untyped-def]
    assert ctx.view is not None
    return next(r for r in ctx.view.configs if r.id == config_id)


SEED_GEPA = improver_config_id(seed_config("gepa"))
SEED_META = improver_config_id(seed_config("meta"))


@then(
    parsers.parse(
        'the seed "{kind}" config has no producer and the new one is produced by the seed "{meta}" '
        "config"
    )
)
def producers(ctx: Ctx, kind: str, meta: str) -> None:
    assert ctx.better is not None
    assert row(ctx, SEED_GEPA).producer is None
    assert row(ctx, SEED_GEPA).status == "seed"
    assert row(ctx, improver_config_id(ctx.better)).producer == SEED_META
    assert row(ctx, improver_config_id(ctx.better)).improver == "meta"


@then("each context candidate is listed under the config that produced it")
def level_zero(ctx: Ctx) -> None:
    assert ctx.better is not None
    assert [p.candidate for p in row(ctx, SEED_GEPA).produced] == [context_id(candidate(1))]
    assert [p.candidate for p in row(ctx, improver_config_id(ctx.better)).produced] == [
        context_id(candidate(2))
    ]


@then(
    parsers.parse('the seed "{meta}" config lists the new "{kind}" config among what it produced')
)
def level_one(ctx: Ctx, meta: str, kind: str) -> None:
    assert ctx.better is not None
    produced = row(ctx, SEED_META).produced
    assert [(p.layer, p.agent, p.candidate) for p in produced] == [
        ("improver", "gepa", improver_config_id(ctx.better))
    ]
    assert row(ctx, SEED_META).level == 2


@then(
    parsers.parse(
        'the seed "{kind}" config\'s track record counts 1 proposed, 1 accepted, 0 rejected '
        "and its rollouts"
    )
)
def seed_record(ctx: Ctx, kind: str) -> None:
    record = row(ctx, SEED_GEPA).record
    assert (record.proposed, record.accepted, record.rejected) == (1, 1, 0)
    assert record.rollouts == 4
    assert record.cheap == pytest.approx(0.25)


@then(
    parsers.parse(
        'the new "{kind}" config\'s track record holds its two search probes and their mean score'
    )
)
def new_record(ctx: Ctx, kind: str) -> None:
    assert ctx.better is not None
    record = row(ctx, improver_config_id(ctx.better)).record
    assert (record.probes, record.probe_rollouts) == (2, 20)
    assert record.direct == pytest.approx(2.5)
    assert record.rollouts == 6
    # The seed meta config's rounds spent the four probes' rollouts.
    assert row(ctx, SEED_META).record.rollouts == 40


@then("the meta round lists both probes of each config with the new config as its best")
def round_listed(ctx: Ctx) -> None:
    assert ctx.view is not None
    assert ctx.better is not None
    (found,) = ctx.view.rounds
    assert found.kind == "gepa"
    assert found.meta_config == SEED_META
    assert found.start == SEED_GEPA
    assert len(found.probes) == 4
    assert found.best == improver_config_id(ctx.better)
    assert found.proposed == (improver_config_id(ctx.better),)


def test_a_tie_keeps_the_start_best() -> None:
    log = with_seeds()
    other = config("gepa", minibatch=5)
    from tests.meta_logs import register_config

    log = register_config(log, other)
    log = probe(log, seed_config("gepa"), 0, 0.0, 10)
    log = probe(log, other, 0, 0.0, 10)
    (found,) = recursion(log).rounds
    assert found.best == SEED_GEPA
