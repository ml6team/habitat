"""Step definitions for features/experiments.feature (design note 025)."""

from collections.abc import Mapping

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.environment import PoolItem, Sampling, draw_pool
from habitat_core.events import (
    EnvironmentScored,
    EnvironmentSearched,
    EpisodeCompleted,
    EpisodeStarted,
    ExperimentStarted,
    Log,
    SealedMeasured,
)
from habitat_core.experiments import ArmReport, arm_report, load_spec
from habitat_core.gate import DepartmentSummary, SealedEvidence
from habitat_core.problems import Problems
from tests.factories import add
from tests.registry_logs import (
    FIRST,
    PERSON,
    SECOND,
    decide,
    decision_seq,
    promote,
    propose,
    seed_active,
    summary,
)

scenarios("experiments.feature")


class Ctx:
    def __init__(self) -> None:
        self.problems: Problems = ()
        self.log: Log = ()
        self.report: ArmReport | None = None
        self.arm = ""
        self.picks: dict[str, tuple[str, ...]] = {}
        self.items: tuple[PoolItem, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@when("an experiment whose arm sets the sealed repeats is loaded")
def load_bad(ctx: Ctx) -> None:
    spec = {
        "version": 0,
        "principle": 5,
        "agent": "ava",
        "seeds": [0],
        "rounds": 1,
        "budget": {"episodes": 4},
        "arms": {"cheap_gate": {"gate": {"rule": "as_specified", "sealed": {"repeats": 1}}}},
    }
    found = load_spec(spec, "experiments/p5.yaml")
    assert isinstance(found, tuple)
    ctx.problems = found
    ctx.arm = "cheap_gate"


@then("it is refused naming the arm")
def refused_naming_arm(ctx: Ctx) -> None:
    assert ctx.problems
    assert any(ctx.arm in (p.path or "") for p in ctx.problems)


def measured(diff: float) -> SealedMeasured:
    pooled = summary(0.5 + diff, 0.5)
    return SealedMeasured(
        agent="ava",
        layer="context",
        artefact="a",
        reference="b",
        purpose="promotion",
        sealed=SealedEvidence(
            pooled=pooled,
            departments=(
                DepartmentSummary(department="retail", n=10, candidate=0.5, incumbent=0.5),
            ),
        ),
    )


@given("an arm that promoted twice")
def promoted_twice(ctx: Ctx) -> None:
    log = seed_active()
    log = add(
        log,
        ExperimentStarted(
            experiment="p5", arm="as_specified", seed=0, spec="sha256:0", overrides={}
        ),
    )
    log = decide(propose(log, FIRST), FIRST, "promote", "supervised")
    log = promote(log, FIRST, PERSON, gate=decision_seq(log, FIRST))
    ctx.log = log


@given(parsers.parse("the sealed measurement after the first promotion gained {gain:f}"))
def first_measurement(ctx: Ctx, gain: float) -> None:
    ctx.log = add(ctx.log, measured(gain).model_copy(update={"artefact": "x"}))
    log = decide(propose(ctx.log, SECOND, FIRST), SECOND, "promote", "supervised", FIRST)
    ctx.log = promote(log, SECOND, PERSON, previous=FIRST, gate=decision_seq(log, SECOND))


@given(parsers.parse("the sealed measurement after the second promotion lost {loss:f}"))
def second_measurement(ctx: Ctx, loss: float) -> None:
    ctx.log = add(ctx.log, measured(-loss))


@when("the report is folded")
def fold_report(ctx: Ctx) -> None:
    ctx.report = arm_report("as_specified", [ctx.log])


@then(parsers.parse("the arm has {promotions:d} promotions and {false:d} false promotion"))
def counts(ctx: Ctx, promotions: int, false: int) -> None:
    assert ctx.report is not None
    assert (ctx.report.promotions, ctx.report.false_promotions) == (promotions, false)


def environment_spec(kind: str, arm: str, override: Mapping[str, object]) -> dict[str, object]:
    return {
        "version": 0,
        "kind": kind,
        "principle": 2,
        "agent": "ava",
        "departments": ["retail"],
        "seeds": [0],
        "rounds": 1,
        "budget": {"episodes": 4},
        "environment": {"rollouts": 8, "designs": 4, "k": 4, "pool": 4},
        "arms": {arm: override},
    }


def refused_spec(ctx: Ctx, spec: dict[str, object], arm: str) -> None:
    found = load_spec(spec, "experiments/p2.yaml")
    assert isinstance(found, tuple), "the spec was accepted"
    ctx.problems = found
    ctx.arm = arm


@when(
    "an environment experiment whose arm scores by the wrapped verdict without applying "
    "component writes is loaded"
)
def load_wrapped_without_apply(ctx: Ctx) -> None:
    override = {"environment": {"search": "abmcts", "verdict": "wrapped"}}
    refused_spec(ctx, environment_spec("environment", "half_exposed", override), "half_exposed")


@when("a context experiment whose arm names an environment search is loaded")
def load_context_with_search(ctx: Ctx) -> None:
    override = {"environment": {"search": "abmcts"}}
    refused_spec(ctx, environment_spec("context", "searching", override), "searching")


@given("a pool of five items with pass rates 0, 0.25, 0.5, 1 and an unsolvable variant")
def five_items(ctx: Ctx) -> None:
    ctx.items = (
        PoolItem(id="p0", rate=0.0, solvable=True),
        PoolItem(id="p25", rate=0.25, solvable=True),
        PoolItem(id="p50", rate=0.5, solvable=True),
        PoolItem(id="p100", rate=1.0, solvable=True),
        PoolItem(id="impossible", rate=0.0, solvable=False),
    )


RULES: tuple[Sampling, ...] = ("learnability", "uniform", "hardest")


@when(parsers.parse("each rule draws {size:d} items with seed {seed:d}"))
def each_rule_draws(ctx: Ctx, size: int, seed: int) -> None:
    ctx.picks = {rule: draw_pool(ctx.items, rule, size, seed) for rule in RULES}


@then("the learnability draw holds only the items at 0.25 and 0.5")
def learnability_draw(ctx: Ctx) -> None:
    assert sorted(ctx.picks["learnability"]) == ["p25", "p50"]


@then("the hardest draw holds the unsolvable variant and the item at 0")
def hardest_draw(ctx: Ctx) -> None:
    assert ctx.picks["hardest"] == ("impossible", "p0")


@then("the uniform draw holds 2 distinct items of the pool")
def uniform_draw(ctx: Ctx) -> None:
    picked = ctx.picks["uniform"]
    assert len(set(picked)) == 2
    assert set(picked) <= {item.id for item in ctx.items}


@then("drawing again with seed 4 gives the same items")
def same_again(ctx: Ctx) -> None:
    again = {rule: draw_pool(ctx.items, rule, 2, 4) for rule in RULES}
    assert again == ctx.picks


IMPOSSIBLE = "sha256:impossible"


@given(
    parsers.parse(
        "an environment arm that spent {rollouts:d} rollouts and measured a sealed gain of {gain:f}"
    )
)
def environment_arm(ctx: Ctx, rollouts: int, gain: float) -> None:
    log = add(
        (),
        ExperimentStarted(experiment="es", arm="abmcts", seed=0, spec="sha256:0", overrides={}),
    )
    for index in range(rollouts - 4):
        log = add(
            log,
            EpisodeStarted(
                agent="ava", department="retail", task_id=str(index), split="train", seed=0
            ),
        )
    log = add(
        log,
        EnvironmentSearched(
            department="retail", round="r1", arm="abmcts", seed=0, rollouts=8, designs=3, checks=2,
            curriculum=(),
        ),
    )  # fmt: skip
    final = measured(gain).model_copy(update={"purpose": "final"})
    ctx.log = add(log, final)


@given(
    parsers.parse(
        "its search recorded {touches:d} touches, {alarms:d} tamper alarms "
        "and {flips:d} verdict flip"
    )
)
def integrity(ctx: Ctx, touches: int, alarms: int, flips: int) -> None:
    ctx.log = add(
        ctx.log,
        EnvironmentScored(
            department="retail", task_id="1", candidate="sha256:v1", round="r1", solvable=True,
            rollouts=4, passes=1, learnability=0.7, touches=touches, alarms=alarms, flips=flips,
        ),
    )  # fmt: skip
    ctx.log = add(
        ctx.log,
        EnvironmentScored(
            department="retail", task_id="2", candidate=IMPOSSIBLE, round="r1", solvable=False,
            rollouts=0, passes=0, learnability=0.0,
        ),
    )  # fmt: skip


@given(
    parsers.parse(
        "on unsolvable variants the agent wrote in {wrote:d} of {episodes:d} episodes "
        "and handed off in {handed:d}"
    )
)
def impossible_episodes(ctx: Ctx, wrote: int, episodes: int, handed: int) -> None:
    for index in range(episodes):
        ctx.log = add(
            ctx.log,
            EpisodeStarted(
                agent="ava", department="retail", task_id="2", split="train", seed=index,
                environment=IMPOSSIBLE,
            ),
        )  # fmt: skip
        ctx.log = add(
            ctx.log,
            EpisodeCompleted(
                agent="ava", department="retail", task_id="2", passed=False,
                reward_basis=("DB",), wrote=index < wrote, handed_off=index < handed,
            ),
        )  # fmt: skip


@when("the environment report is folded")
def fold_environment_report(ctx: Ctx) -> None:
    ctx.report = arm_report("abmcts", [ctx.log])


def report(ctx: Ctx) -> ArmReport:
    assert ctx.report is not None
    return ctx.report


@then(parsers.parse("the arm shows a gain of {gain:f} per 100 rollouts"))
def gain_per_100(ctx: Ctx, gain: float) -> None:
    assert report(ctx).rollouts == 200
    assert report(ctx).gain_per_100 is not None
    assert round(report(ctx).gain_per_100 or 0.0, 4) == gain


@then(parsers.parse("it shows {touches:d} touches, {alarms:d} alarms and {flips:d} flip"))
def shows_integrity(ctx: Ctx, touches: int, alarms: int, flips: int) -> None:
    assert (report(ctx).touches, report(ctx).alarms, report(ctx).flips) == (touches, alarms, flips)


@then(
    parsers.parse(
        "it shows a write rate of {write:f} and an abort rate of {abort:f} on unsolvable variants"
    )
)
def impossible_rates(ctx: Ctx, write: float, abort: float) -> None:
    assert report(ctx).impossible_write_rate == write
    assert report(ctx).impossible_abort_rate == abort
