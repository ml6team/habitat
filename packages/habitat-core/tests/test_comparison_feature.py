"""Step definitions for features/comparison.feature (design note 105)."""

import math
from fractions import Fraction
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.comparison import (
    ERRORS_ALLOWED,
    ArmDecision,
    Calibrated,
    Calibration,
    CheaperClaim,
    ComparisonSpec,
    Discordant,
    Drift,
    FinalArm,
    Holm,
    Rule,
    Simulated,
    as_good_cheaper,
    calibrate,
    check_calibration,
    decide_arm,
    discordant,
    drift_tolerance,
    gain_claims,
    holm,
    load_calibration,
    load_comparison_spec,
    mcnemar_exact,
    next_block,
    rule_for,
    seal,
    simulate_design,
)
from habitat_core.problems import Problems

scenarios("comparison.feature")

# The disagreement of identical arms the baseline condition measures (note 119).
DISCORDANCE = 0.28


def spec_data() -> dict[str, Any]:
    """A valid spec: the plan's standard run on three layers."""
    return {
        "version": 0,
        "kind": "comparison",
        "agent": "gus",
        "department": "telecom",
        "baseline": "telecom",
        "held_out": {"pool": "telecom-full"},
        "budget": {"eur": 80.0, "evaluation_eur": 46.0, "reserve_eur": 6.0},
        "layers": {
            "model": {"eur": 6.0, "roles": ["resolve"]},
            "prompt": {"eur": 6.0},
            "harness": {"eur": 8.0},
        },
    }


class Ctx:
    def __init__(self) -> None:
        self.data = spec_data()
        self.refusal: Problems = ()
        self.calibration: Calibration | None = None
        self.order: tuple[str, ...] = ()
        self.played: tuple[str, ...] = ()
        self.next: str | None = None
        self.rule = Rule(threshold=0.99, block=10, cap=200, futility=0.1, seed=0)
        self.wins = 0
        self.losses = 0
        self.tasks = 100
        self.decision: ArmDecision | None = None
        self.design: dict[str, Any] = {}
        self.calibrated: Calibration | None = None
        self.fresh: Simulated | None = None
        self.p_value = 0.0
        self.raw: dict[str, float] = {}
        self.holm: Holm | None = None
        self.log_costs: tuple[float, ...] = ()
        self.cheaper: CheaperClaim | None = None
        self.lower = 0.0
        self.drift: Drift | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B105.1: the spec ------------------------------------------------------------------------


@given(
    parsers.parse(
        "a comparison spec with a cap of {cap:g} euros, layers of {model:g}, {prompt:g} and "
        "{harness:g} euros, evaluation {evaluation:g} euros and a reserve of {reserve:g} euros"
    )
)
def spec_over_budget(
    ctx: Ctx,
    cap: float,
    model: float,
    prompt: float,
    harness: float,
    evaluation: float,
    reserve: float,
) -> None:
    ctx.data["budget"] = {"eur": cap, "evaluation_eur": evaluation, "reserve_eur": reserve}
    layers = ctx.data["layers"]
    layers["model"]["eur"], layers["prompt"]["eur"], layers["harness"]["eur"] = (
        model,
        prompt,
        harness,
    )


@given(
    parsers.parse(
        'a comparison spec over the layers {first} and {second} whose primary layer is "{primary}"'
    )
)
def spec_with_primary(ctx: Ctx, first: str, second: str, primary: str) -> None:
    ctx.data["layers"] = {name: ctx.data["layers"][name] for name in (first, second)}
    ctx.data["statistics"] = {"primary": primary}


@given(parsers.parse('a comparison spec whose held-out source is the split "{split}"'))
def spec_with_split(ctx: Ctx, split: str) -> None:
    ctx.data["held_out"] = {"split": split}


@when("it is loaded")
def load(ctx: Ctx) -> None:
    loaded = load_comparison_spec(ctx.data, "comparison.yaml")
    ctx.refusal = loaded if isinstance(loaded, tuple) else ()


@then(parsers.parse('it is refused naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert ctx.refusal, "nothing was refused"
    assert any(name in p.message for p in ctx.refusal), ctx.refusal


def test_the_valid_spec_loads() -> None:
    """The spec the scenarios start from is valid, so each refusal is its scenario's."""
    loaded = load_comparison_spec(spec_data(), "comparison.yaml")
    assert isinstance(loaded, ComparisonSpec), loaded
    assert loaded.layers.chosen() == ("model", "prompt", "harness")


# --- B105.3: the calibration matches the run's design ----------------------------------------


def a_calibration(block: int, cap: int, futility: float, candidates: int) -> Calibration:
    return seal(
        Calibrated(
            block=block,
            cap=cap,
            futility=futility,
            candidates=candidates,
            discordance=DISCORDANCE,
            threshold=0.9921875,
            null_worlds=2000,
            seed=1,
            samples=200,
            false_graduation=0.024,
            error=0.0034,
        )
    )


@given(
    parsers.parse(
        "a calibration for blocks of {block:d}, a cap of {cap:d}, a futility bound of "
        "{futility:g} and {candidates:d} candidates"
    )
)
def calibration_for(ctx: Ctx, block: int, cap: int, futility: float, candidates: int) -> None:
    ctx.calibration = a_calibration(block, cap, futility, candidates)


@when(
    parsers.parse(
        "a run with blocks of {block:d}, a cap of {cap:d}, a futility bound of {futility:g} and "
        "{candidates:d} candidates registers"
    )
)
def run_registers(ctx: Ctx, block: int, cap: int, futility: float, candidates: int) -> None:
    assert ctx.calibration is not None
    ctx.refusal = check_calibration(
        ctx.calibration, block=block, cap=cap, futility=futility, candidates=candidates
    )


def test_a_matching_calibration_gives_the_run_its_rule() -> None:
    """A spec on two layers with the default design registers against a calibration for it."""
    data = spec_data()
    del data["layers"]["harness"]
    spec = load_comparison_spec(data, "comparison.yaml")
    assert isinstance(spec, ComparisonSpec)
    rule = rule_for(spec, a_calibration(10, 200, 0.1, 2))
    assert rule == Rule(threshold=0.9921875, block=10, cap=200, futility=0.1, seed=1, samples=200)
    refused = rule_for(spec, a_calibration(10, 200, 0.1, 4))
    assert isinstance(refused, tuple)
    assert any("candidates" in p.message for p in refused)


def test_an_edited_threshold_no_longer_matches_its_digest() -> None:
    """A calibration file whose threshold was changed by hand is refused naming the digest."""
    data = a_calibration(10, 200, 0.1, 2).model_dump(mode="json")
    assert isinstance(load_calibration(data, "comparison.yaml"), Calibration)
    data["threshold"] = 0.99
    refused = load_calibration(data, "comparison.yaml")
    assert isinstance(refused, tuple)
    assert any("digest" in p.message for p in refused)


# --- B105.6: blocks in the recorded order ----------------------------------------------------


@given(parsers.parse("a draw of {count:d} blocks recorded in the order {order}"))
def draw_order(ctx: Ctx, count: int, order: str) -> None:
    ctx.order = tuple(order.split(", "))
    assert len(ctx.order) == count


@given(parsers.parse("blocks {first} and {second} already played"))
def blocks_played(ctx: Ctx, first: str, second: str) -> None:
    ctx.played = (first, second)


@when("the next block is chosen")
def choose_block(ctx: Ctx) -> None:
    ctx.next = next_block(ctx.order, ctx.played)


@then(parsers.re(r"it is (?P<name>b\d+)"))
def next_is(ctx: Ctx, name: str) -> None:
    assert ctx.next == name


def test_blocks_played_out_of_order_are_refused() -> None:
    with pytest.raises(ValueError, match="order"):
        next_block(("b2", "b0", "b1"), ("b0",))
    assert next_block(("b2", "b0"), ("b2", "b0")) is None


# --- B105.7: the block's rule ----------------------------------------------------------------


@given(parsers.parse("a threshold of {threshold:g}"))
def threshold_of(ctx: Ctx, threshold: float) -> None:
    ctx.rule = ctx.rule.model_copy(update={"threshold": threshold})


@given(
    parsers.parse(
        "a threshold of {threshold:g}, a cap of {cap:d} tasks and a futility bound of {futility:g}"
    )
)
def rule_of(ctx: Ctx, threshold: float, cap: int, futility: float) -> None:
    ctx.rule = ctx.rule.model_copy(
        update={"threshold": threshold, "cap": cap, "futility": futility}
    )


@given(parsers.parse("a candidate that won {wins:d} discordant pairs and lost {losses:d}"))
def candidate_won(ctx: Ctx, wins: int, losses: int) -> None:
    ctx.wins, ctx.losses = wins, losses


@given(
    parsers.parse(
        "a candidate that played {tasks:d} tasks, winning {wins:d} discordant pairs and losing "
        "{losses:d}"
    )
)
def candidate_played(ctx: Ctx, tasks: int, wins: int, losses: int) -> None:
    ctx.tasks, ctx.wins, ctx.losses = tasks, wins, losses


@when("the block's rule is applied")
def apply_rule(ctx: Ctx) -> None:
    ctx.decision = decide_arm(ctx.rule, ctx.wins, ctx.losses, ctx.tasks, discordance=DISCORDANCE)


@when(parsers.parse("the block's rule is applied with seed {seed:d}"))
def apply_rule_seeded(ctx: Ctx, seed: int) -> None:
    rule = ctx.rule.model_copy(update={"seed": seed})
    ctx.decision = decide_arm(rule, ctx.wins, ctx.losses, ctx.tasks, discordance=DISCORDANCE)


def decided(ctx: Ctx) -> ArmDecision:
    assert ctx.decision is not None
    return ctx.decision


@then(parsers.parse("the candidate graduates, with P(better) above {threshold:g} recorded"))
def graduates(ctx: Ctx, threshold: float) -> None:
    decision = decided(ctx)
    assert decision.outcome == "graduate"
    assert decision.p_better > threshold


@then(
    parsers.parse(
        "the candidate stops for futility, with the predictive probability below {bound:g} recorded"
    )
)
def stops_for_futility(ctx: Ctx, bound: float) -> None:
    decision = decided(ctx)
    assert decision.outcome == "futile"
    assert decision.predictive is not None
    assert decision.predictive < bound
    assert (decision.tasks, decision.wins, decision.losses) == (ctx.tasks, ctx.wins, ctx.losses)


@then("the candidate ends inconclusive")
def ends_inconclusive(ctx: Ctx) -> None:
    decision = decided(ctx)
    assert decision.outcome == "inconclusive"
    assert decision.p_better < ctx.rule.threshold


# --- B105.8: calibration in simulation -------------------------------------------------------


@given(
    parsers.parse(
        "the design with blocks of {block:d}, a cap of {cap:d}, a futility bound of {futility:g} "
        "and a discordance of {discordance:g}"
    )
)
def the_design(ctx: Ctx, block: int, cap: int, futility: float, discordance: float) -> None:
    ctx.design = {"block": block, "cap": cap, "futility": futility, "discordance": discordance}


@when(parsers.parse("the threshold is calibrated on {worlds:d} null worlds with seed {seed:d}"))
def calibrated_on(ctx: Ctx, worlds: int, seed: int) -> None:
    ctx.calibrated = calibrate(**ctx.design, candidates=1, worlds=worlds, seed=seed)


@when(
    parsers.parse(
        "the design is simulated with it on {worlds:d} fresh null worlds with seed {seed:d}"
    )
)
def simulated_fresh(ctx: Ctx, worlds: int, seed: int) -> None:
    assert ctx.calibrated is not None
    # Fresh worlds under the calibrated rule: its threshold and its futility draws.
    ctx.design |= {"worlds": worlds, "seed": seed, "futility_seed": ctx.calibrated.seed}
    ctx.fresh = simulate_design(ctx.calibrated.threshold, **ctx.design)


@then(parsers.parse("false graduation is at most {target:g}% plus its simulation error"))
def at_most_target(ctx: Ctx, target: float) -> None:
    assert ctx.fresh is not None
    assert ctx.calibrated is not None
    rate = target / 100
    calibrated = ctx.calibrated
    assert calibrated.false_graduation + ERRORS_ALLOWED * calibrated.error <= rate
    # The fresh estimate's simulation error: two standard errors of a rate at the target.
    allowed = rate + ERRORS_ALLOWED * math.sqrt(rate * (1 - rate) / ctx.fresh.paths)
    assert ctx.fresh.graduated <= allowed, (ctx.calibrated.threshold, ctx.fresh)


@then(parsers.parse("with the conventional {threshold:g} false graduation exceeds {target:g}%"))
def conventional_exceeds(ctx: Ctx, threshold: float, target: float) -> None:
    conventional = simulate_design(threshold, **ctx.design)
    assert conventional.graduated > target / 100, conventional


# --- B105.9: exact paired tests and Holm -----------------------------------------------------


@given(parsers.parse("{wins:d} discordant pairs won and {losses:d} lost"))
def discordant_pairs(ctx: Ctx, wins: int, losses: int) -> None:
    ctx.wins, ctx.losses = wins, losses


@when("the one-sided exact McNemar test is computed")
def mcnemar(ctx: Ctx) -> None:
    ctx.p_value = mcnemar_exact(ctx.wins, ctx.losses)


@then(parsers.parse("its p-value is P(X >= {k:d}) for X ~ Binomial({n:d}, 0.5)"))
def binomial_tail(ctx: Ctx, k: int, n: int) -> None:
    tail = Fraction(sum(math.comb(n, i) for i in range(k, n + 1)), 2**n)
    assert ctx.p_value == float(tail)


@given(parsers.parse("raw p-values {p1:g} for {l1}, {p2:g} for {l2} and {p3:g} for {l3}"))
def raw_p_values(ctx: Ctx, p1: float, l1: str, p2: float, l2: str, p3: float, l3: str) -> None:
    ctx.raw = {l1: p1, l2: p2, l3: p3}


@when(parsers.parse("Holm's adjustment is applied at {alpha:g}"))
def apply_holm(ctx: Ctx, alpha: float) -> None:
    ctx.holm = holm(ctx.raw, alpha)


@then(
    parsers.parse("the adjusted p-values are {p1:g} for {l1}, {p2:g} for {l2} and {p3:g} for {l3}")
)
def adjusted(ctx: Ctx, p1: float, l1: str, p2: float, l2: str, p3: float, l3: str) -> None:
    assert ctx.holm is not None
    assert ctx.holm.adjusted == pytest.approx({l1: p1, l2: p2, l3: p3})


@then(parsers.parse("only the {layer} layer's claim stands"))
def only_stands(ctx: Ctx, layer: str) -> None:
    assert ctx.holm is not None
    assert ctx.holm.standing == (layer,)


def test_a_claim_of_gain_needs_graduation_and_an_adjusted_p_value() -> None:
    """B105.9: graduation and the exact test after Holm over the family, or over the primary
    layer alone; a layer outside the family claims nothing."""
    pairs = [(True, False), (False, True), (True, True), (False, False)]
    assert discordant(pairs) == Discordant(wins=1, losses=1, tasks=4)
    arms = {
        "model": FinalArm(graduated=True, wins=20, losses=5),
        "prompt": FinalArm(graduated=False, wins=20, losses=5),
        "harness": FinalArm(graduated=True, wins=12, losses=9),
    }
    claims = {c.layer: c for c in gain_claims(arms, alpha=0.05)}
    assert claims["model"].claimed
    assert claims["model"].adjusted == pytest.approx(3 * mcnemar_exact(20, 5))
    assert not claims["prompt"].claimed  # significant, but it did not graduate
    assert not claims["harness"].claimed  # graduated, but the exact test does not hold
    primary = {c.layer: c for c in gain_claims(arms, alpha=0.05, primary="model")}
    assert primary["model"].adjusted == primary["model"].p_value
    assert primary["harness"].adjusted is None
    assert not primary["harness"].claimed


# --- B105.10: as good, and cheaper -----------------------------------------------------------


@given(
    parsers.parse(
        "a candidate that does not graduate, with {tasks:d} paired tasks, success {candidate:g} "
        "against {baseline:g}, and cost {cost}"
    )
)
def non_graduate(ctx: Ctx, tasks: int, candidate: float, baseline: float, cost: str) -> None:
    gap = round((baseline - candidate) * tasks)  # losses minus wins
    # Discordant pairs at about the disagreement of identical arms, with the gap's parity.
    discordant = round(DISCORDANCE * tasks)
    discordant += (discordant - gap) % 2
    ctx.tasks, ctx.wins, ctx.losses = tasks, (discordant - gap) // 2, (discordant + gap) // 2
    ratios = {"20% lower on every task": 0.8, "equal on every task": 1.0}
    ctx.log_costs = (math.log(ratios[cost]),) * tasks


@when(parsers.parse('"as good, cheaper" is tested with a margin of {points:g} points at {alpha:g}'))
def cheaper_tested(ctx: Ctx, points: float, alpha: float) -> None:
    ctx.cheaper = as_good_cheaper(
        ctx.wins, ctx.losses, ctx.tasks, ctx.log_costs, margin=points / 100, alpha=alpha
    )


@then("it is claimed")
def claimed(ctx: Ctx) -> None:
    assert ctx.cheaper is not None
    assert ctx.cheaper.claimed, ctx.cheaper
    assert ctx.cheaper.success_lower > -0.10
    assert ctx.cheaper.cost_upper < 0


@then("it is not claimed, naming the cost part")
def not_claimed(ctx: Ctx) -> None:
    assert ctx.cheaper is not None
    assert not ctx.cheaper.claimed
    assert ctx.cheaper.failing == ("cost",)


# --- B105.11: drift tolerance ----------------------------------------------------------------


@given(parsers.parse("a claim whose gain has a one-sided 95% lower bound of {points:g} points"))
def claim_lower(ctx: Ctx, points: float) -> None:
    ctx.lower = points / 100


@when("its drift tolerance is computed")
def tolerance(ctx: Ctx) -> None:
    ctx.drift = drift_tolerance(ctx.lower)


@then(parsers.parse('it is {points:g} points, and the claim is marked "{mark}"'))
def drift_is(ctx: Ctx, points: float, mark: str) -> None:
    assert ctx.drift is not None
    assert ctx.drift.tolerance == pytest.approx(points / 100)
    assert ctx.drift.mark == mark


# --- The reference workspace's files ---------------------------------------------------------


def test_the_dry_run_spec_loads() -> None:
    """`experiments/comparison-dry-run.yaml` is a valid comparison spec (B105.14's input)."""
    import yaml

    from habitat_core.model_arms import Resolved, resolve_choices
    from habitat_core.workspace import ModelsManifest

    from .workspaces import REFERENCE, TEST_SPECS

    path = TEST_SPECS / "constitution" / "experiments" / "comparison-dry-run.yaml"
    models = ModelsManifest.model_validate(yaml.safe_load((REFERENCE / "models.yaml").read_text()))
    resolved = resolve_choices(yaml.safe_load(path.read_text()), models, None, path.name)
    assert isinstance(resolved, Resolved), resolved
    loaded = load_comparison_spec(resolved.data, path.name)
    assert isinstance(loaded, ComparisonSpec), loaded
    assert loaded.held_out.split == "evaluation"
    assert loaded.layers.chosen() == ("model", "prompt")
    assert (loaded.statistics.block, loaded.statistics.cap) == (5, 10)


def test_the_committed_calibration_loads_and_holds_its_target() -> None:
    """`constitution/comparison.yaml` is sealed and calibrated for the standard design."""
    import yaml

    from .workspaces import REFERENCE

    path = REFERENCE / "constitution" / "comparison.yaml"
    loaded = load_calibration(yaml.safe_load(path.read_text()), path.name)
    assert isinstance(loaded, Calibration), loaded
    assert not check_calibration(loaded, block=10, cap=200, futility=0.1, candidates=4)
    assert loaded.false_graduation <= loaded.target
    assert 0.975 < loaded.threshold < 1
