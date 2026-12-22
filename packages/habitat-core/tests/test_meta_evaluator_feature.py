"""Step definitions for features/meta_evaluator.feature (design note 049)."""

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import context_id
from habitat_core.events import CandidateEvaluated, Log, TaskScore
from habitat_core.improvers import (
    CONFIG_ADAPTER,
    MetaConfig,
    improver_config_id,
    probe_validation_limit,
    seed_config,
)
from habitat_core.meta import cheap_score, direct_score, probe_gain
from habitat_core.registry import ProbeRow, registry
from habitat_core.state import check
from tests.factories import add
from tests.meta_logs import (
    candidate,
    config,
    gated,
    promoted_by_person,
    propose_under,
    register_config,
    with_seeds,
)
from tests.registry_logs import LEARNER, SEED

scenarios("meta_evaluator.feature")

SEED_GEPA = improver_config_id(seed_config("gepa"))


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.score: float | None = None
        self.gain: float | None = None
        self.probes: list[ProbeRow] = []
        self.error: ValidationError | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(
    parsers.parse(
        'a run in which the "{kind}" seed config produced a candidate that was never gated'
    )
)
def never_gated(ctx: Ctx, kind: str) -> None:
    ctx.log = propose_under(with_seeds(), candidate(1), improver_config_id(seed_config(kind)))  # type: ignore[arg-type]


@given(
    parsers.parse(
        'a run in which the "{kind}" seed config produced candidates gated in order with gains '
        "0.10 accepted, 0.20 rejected, 0.30 accepted"
    )
)
def three_decisions(ctx: Ctx, kind: str) -> None:
    log = with_seeds()
    for index, (gain, outcome) in enumerate(
        ((0.10, "promote"), (0.20, "reject"), (0.30, "promote")), start=1
    ):
        log = propose_under(log, candidate(index), SEED_GEPA)
        log = gated(log, candidate(index), outcome, gain)  # type: ignore[arg-type]
    assert check(log) == (), check(log)
    ctx.log = log


@given(
    parsers.parse(
        'a run in which the "{kind}" seed config produced a candidate held by the gate with gain '
        "0.05 and promoted by a person"
    )
)
def held_and_promoted(ctx: Ctx, kind: str) -> None:
    log = propose_under(with_seeds(), candidate(1), SEED_GEPA)
    log = gated(log, candidate(1), "hold", 0.05)
    log = promoted_by_person(log, candidate(1))
    assert check(log) == (), check(log)
    ctx.log = log


@given(
    parsers.parse(
        'a run in which the "{kind}" seed config produced 21 candidates each accepted with '
        "gain 0.10"
    )
)
def twenty_one(ctx: Ctx, kind: str) -> None:
    log = with_seeds()
    for index in range(1, 22):
        log = propose_under(log, candidate(index), SEED_GEPA)
        log = gated(log, candidate(index), "promote", 0.10)
    ctx.log = log


@given(
    parsers.parse(
        'a run in which another "{kind}" config produced a candidate accepted with gain 0.40'
    )
)
def another_config(ctx: Ctx, kind: str) -> None:
    other = config(kind, minibatch=6)
    log = register_config(with_seeds(), other)
    log = propose_under(log, candidate(1), improver_config_id(other))
    ctx.log = gated(log, candidate(1), "promote", 0.40)


@when("the cheap score of the seed config is computed")
def cheap(ctx: Ctx) -> None:
    ctx.score = cheap_score(registry(ctx.log), SEED_GEPA)


@then("it is 0")
def zero(ctx: Ctx) -> None:
    assert ctx.score == 0


@then("it is 0.30 plus 0.9 squared times 0.10")
def discounted(ctx: Ctx) -> None:
    assert ctx.score == pytest.approx(0.30 + 0.9**2 * 0.10)


@then("it is 0.05")
def held(ctx: Ctx) -> None:
    assert ctx.score == pytest.approx(0.05)


@then("it is the sum of 0.10 times 0.9 to the powers 0 to 19")
def windowed(ctx: Ctx) -> None:
    assert ctx.score == pytest.approx(sum(0.10 * 0.9**k for k in range(20)))


# --- Probe rounds ---------------------------------------------------------------------------------


def evaluation(log: Log, artefact: str, verified: float, round_id: str) -> Log:
    return add(
        log,
        CandidateEvaluated(
            agent="ava",
            layer="context",
            candidate=artefact,
            split="validation",
            tasks=(
                TaskScore(
                    department="retail", task_id="7", proxy=verified, verified=verified, episodes=4
                ),
            ),
            proxy=verified,
            verified=verified,
            episodes=4,
            round=round_id,
        ),
        LEARNER,
    )


@given(
    parsers.parse(
        "a probe round whose start scored {start:f} and whose best candidate scored {best:f} on "
        "validation"
    )
)
def probe_round(ctx: Ctx, start: float, best: float) -> None:
    log = propose_under(with_seeds(), candidate(1), SEED_GEPA, "probe-1")
    log = evaluation(log, context_id(SEED), start, "probe-1")
    ctx.log = evaluation(log, context_id(candidate(1)), best, "probe-1")


@when("its gain is read")
def read_gain(ctx: Ctx) -> None:
    ctx.gain = probe_gain(
        registry(ctx.log),
        agent="ava",
        layer="context",
        round_id="probe-1",
        start=context_id(SEED),
        best=context_id(candidate(1)),
    )


@then(parsers.parse("the gain is {gain:f}"))
def gain_is(ctx: Ctx, gain: float) -> None:
    assert ctx.gain == pytest.approx(gain)


@then("a probe round whose start stayed best gains 0")
def start_best(ctx: Ctx) -> None:
    found = registry(ctx.log)
    start = context_id(SEED)
    common = {"agent": "ava", "layer": "context", "round_id": "probe-1", "start": start}
    assert probe_gain(found, **common, best=None) == 0  # type: ignore[arg-type]
    assert probe_gain(found, **common, best=start) == 0  # type: ignore[arg-type]


def probe_row(gain: float, rollouts: int, seed: int) -> ProbeRow:
    return ProbeRow(
        seq=seed,
        kind="gepa",
        config=SEED_GEPA,
        probe_agent="ava",
        seed=seed,
        purpose="search",
        round="meta-1",
        probe_run=f"meta-1-s{seed}",
        probe_round=f"probe-{seed}",
        start=context_id(SEED),
        best=None,
        gain=gain,
        rollouts=rollouts,
    )


@given(
    parsers.parse(
        "probe records with gain {first:g} over {a:d} rollouts and gain {second:g} over {b:d} "
        "rollouts"
    )
)
def probe_records(ctx: Ctx, first: float, a: int, second: float, b: int) -> None:
    ctx.probes = [probe_row(first, a, 0), probe_row(second, b, 1)]


@when("the direct score is computed")
def direct(ctx: Ctx) -> None:
    ctx.score = direct_score(ctx.probes)


@then(parsers.parse("it is {value:f}"))
def score_is(ctx: Ctx, value: float) -> None:
    assert ctx.score == pytest.approx(value)


@then("a probe without rollouts scores 0")
def no_rollouts() -> None:
    assert direct_score([probe_row(0.5, 0, 0)]) == 0


@when(parsers.parse('a "{kind}" config with {seeds:d} seed is built'))
def one_seed(ctx: Ctx, kind: str, seeds: int) -> None:
    try:
        CONFIG_ADAPTER.validate_python({"kind": kind, "seeds": seeds})
    except ValidationError as error:
        ctx.error = error


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.error is not None
    assert name in str(ctx.error)


@then(
    parsers.parse(
        'a probe of the seed "{kind}" config under the seed "{meta}" config scores on {n:d} '
        "validation tasks"
    )
)
def capped_probe(kind: str, meta: str, n: int) -> None:
    found = seed_config(meta)  # type: ignore[arg-type]
    assert isinstance(found, MetaConfig)
    assert probe_validation_limit(found, seed_config(kind)) == n  # type: ignore[arg-type]


@then(
    parsers.parse(
        'a probe of a "{kind}" config with a validation limit of {limit:d} scores on {n:d}'
    )
)
def own_limit(kind: str, limit: int, n: int) -> None:
    assert probe_validation_limit(MetaConfig(), config(kind, validation_limit=limit)) == n


@then(
    parsers.parse(
        'a probe under a "{meta}" config without a cap leaves the "{kind}" seed\'s every task'
    )
)
def uncapped(meta: str, kind: str) -> None:
    uncapped_meta = MetaConfig(probe_validation_limit=None)
    assert probe_validation_limit(uncapped_meta, seed_config(kind)) is None  # type: ignore[arg-type]
