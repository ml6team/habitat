"""The comparison run's pure pieces (design note 105): the model layer's candidate per module,
the registration and what refuses it, the fold over the run's events, the block's stop, the
claims with a layer that froze nothing, the hand-over's curve, the factorial's cells and the
report. The scenarios over the services are control's (`features/comparison.feature`)."""

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from habitat_core.baseline import ConditionReading, DriftEstimate, RunShare
from habitat_core.comparison import (
    BASELINE_CELL,
    CELL_PREFIX,
    ComparisonSpec,
    PinnedBaseline,
    Registration,
    ReportContext,
    arm_counts,
    arm_stop,
    calibrate,
    candidate_changes,
    cell_config,
    cell_label,
    cell_layers,
    claims,
    comparison_handover,
    comparison_run_name,
    factorial_cells,
    factorial_result,
    fold_comparison,
    next_block_number,
    register,
    registration_changes,
    registration_digest,
    render_comparison,
    running,
    utilities,
)
from habitat_core.events import (
    Actor,
    CandidateFrozen,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonClaimed,
    ComparisonRegistered,
    ExperimentStarted,
    HandOverRecorded,
    Log,
    Payload,
    append,
)
from habitat_core.factorial import Cell
from habitat_core.lab import config_key
from habitat_core.lab_types import LabConfig, SpendTotal
from habitat_core.pools import DrawSpec, PoolDraw, PoolTask, draw
from habitat_core.problems import Problem
from habitat_core.study_types import ComparisonPair
from habitat_core.utility import UtilityManifest

RUN = "exp-check-comparison-s0"
T0 = datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="comparison")
BASELINE = LabConfig(context="sha256:ctx0", harness="sha256:h0")
UTILITY = UtilityManifest.model_validate(
    {"version": 0, "h": {"eur": 4.0, "low": 2.0, "high": 8.0},
     "w": {"eur": 0.75, "low": 0.375, "high": 1.5}, "handoff_minutes": 8}
)  # fmt: skip
CALIBRATION = calibrate(
    block=5, cap=15, futility=0.1, candidates=2, discordance=0.28, worlds=300, seed=1
)


def spec_data(**changes: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "version": 0,
        "kind": "comparison",
        "agent": "gus",
        "department": "retail",
        "baseline": "retail",
        "held_out": {"split": "evaluation"},
        "budget": {"eur": 3.0, "evaluation_eur": 1.5, "reserve_eur": 0.3},
        "layers": {"model": {"eur": 0.5}, "prompt": {"eur": 0.5}},
        "statistics": {"block": 5, "cap": 15},
    }
    data.update(changes)
    return data


def spec(**changes: Any) -> ComparisonSpec:
    return ComparisonSpec.model_validate(spec_data(**changes))


def drawn(size: int = 15, block: int = 5, pool: str = "retail:evaluation") -> PoolDraw:
    listing = [PoolTask(id=f"t{i:02d}", case_type="all") for i in range(size)]
    found = draw(pool, listing, DrawSpec(seed=7, size=size, block=block))
    assert isinstance(found, PoolDraw)
    return found


PINNED = PinnedBaseline(
    name="retail", version=1, content_id="sha256:content", behaviour_id="sha256:behaviour",
    condition="sha256:condition", profile="stub",
)  # fmt: skip


def registered(found: ComparisonSpec | None = None, **options: Any) -> Registration:
    result = register(
        found or spec(), experiment="check", seed=0, spec_digest="sha256:spec",
        baseline=PINNED, start=BASELINE, lock="sha256:lock", draw=options.get("draw", drawn()),
        department=options.get("department", "retail"), calibration=CALIBRATION,
        utility=UTILITY, condition={"sentinel_episodes": 8, "drift_tolerance": 0.03},
        options={"resolve": ("lite-low", "flash-low")},
    )  # fmt: skip
    assert isinstance(result, Registration), result
    return result


def add(log: Log, *payloads: Payload) -> Log:
    for payload in payloads:
        log = append(
            log, run=RUN, at=T0 + timedelta(seconds=len(log)), actor=SYSTEM, payload=payload
        )
    return log


def start(registration: Registration) -> Log:
    return add(
        (),
        ExperimentStarted(experiment="check", arm="comparison", seed=0, spec="s", overrides={}),
        ComparisonRegistered(
            experiment="check", seed=0, registration=registration.model_dump(mode="json"),
            digest=registration_digest(registration),
        ),
    )  # fmt: skip


def spend(usd: float) -> SpendTotal:
    return SpendTotal(usd=usd, by_purpose={"discovery": usd})


def pair(
    layer: str,
    task: str,
    mine: bool,
    theirs: bool,
    *,
    usd: float = 0.01,
    department: str = "retail",
) -> ComparisonPair:
    return ComparisonPair(
        layer=layer, department=department, task_id=task, candidate_episode=f"{layer}-{task}",
        candidate_passed=mine, condition_episode=f"bc-{task}", condition_passed=theirs,
        candidate_usd=usd, condition_usd=0.01,
    )  # fmt: skip


MODEL = BASELINE.model_copy(update={"options": {"resolve": "flash-low"}})
PROMPT = BASELINE.model_copy(update={"context": "sha256:ctx1"})


# --- The model layer's candidate per module -------------------------------------------------


def test_a_model_choice_per_module_keeps_a_recorded_configurations_id() -> None:
    """Design note 106: `LabConfig.options` is omitted when empty, so configurations recorded
    before it keep their ids; with it, the id changes."""
    assert "options" not in BASELINE.model_dump(mode="json")
    assert config_key(MODEL) != config_key(BASELINE)
    assert MODEL.model_dump(mode="json")["options"] == {"resolve": "flash-low"}


def test_runs_are_named_as_an_experiments_arm() -> None:
    assert comparison_run_name("dry", 2) == "exp-dry-comparison-s2"
    assert comparison_run_name("dry", 2, simulated=True) == "sim-dry-comparison-s2"


# --- The registration (B105.2, B105.3) ------------------------------------------------------


def test_the_registration_holds_what_a_claim_depends_on() -> None:
    found = registered()
    assert found.baseline == PINNED
    assert found.start == BASELINE
    assert found.draw.digest == drawn().digest
    assert found.draw.order == (0, 1, 2)
    assert [r.layer for r in found.layers] == ["model", "prompt"]
    assert found.layers[0].optimiser["options"] == {"resolve": ["lite-low", "flash-low"]}
    assert found.rule.family == ("model", "prompt")
    assert found.rule.threshold == CALIBRATION.threshold
    assert found.rule.calibration_digest == CALIBRATION.digest
    assert found.usd_per_eur == pytest.approx(1.10)
    assert registration_digest(found) == registration_digest(registered())


def test_a_changed_registration_names_the_paths_that_changed() -> None:
    before = registered().model_dump(mode="json")
    changed = spec(budget={"eur": 3.0, "evaluation_eur": 1.2, "reserve_eur": 0.3})
    after = registered(changed).model_dump(mode="json")
    assert registration_changes(before, after) == ("spec.budget.evaluation_eur",)


@pytest.mark.parametrize(
    ("options", "path"),
    [
        ({"department": "telecom"}, "department"),
        ({"draw": drawn(pool="telecom-full")}, "held_out"),
        ({"draw": drawn(size=15, block=3)}, "statistics.block"),
        ({"draw": drawn(size=10, block=5)}, "statistics.cap"),
    ],
)
def test_a_baseline_that_does_not_fit_the_spec_is_refused(
    options: dict[str, Any], path: str
) -> None:
    result = register(
        spec(), experiment="check", seed=0, spec_digest="s", baseline=PINNED, start=BASELINE,
        lock="l", draw=options.get("draw", drawn()),
        department=options.get("department", "retail"), calibration=CALIBRATION,
        utility=UTILITY, condition={}, options={},
    )  # fmt: skip
    assert isinstance(result, tuple)
    assert [p.path for p in result] == [path]


def test_a_threshold_for_another_design_refuses_the_registration() -> None:
    result = register(
        spec(statistics={"block": 5, "cap": 10}), experiment="check", seed=0, spec_digest="s",
        baseline=PINNED, start=BASELINE, lock="l", draw=drawn(), department="retail",
        calibration=CALIBRATION, utility=UTILITY, condition={}, options={},
    )  # fmt: skip
    assert isinstance(result, tuple)
    assert "cap" in [p.path for p in result]


# --- The fold and the block's rule (B105.6, B105.7) -----------------------------------------


def test_the_fold_keeps_phase_3_and_the_factorial_apart_in_the_recorded_order() -> None:
    registration = registered()
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.4), round="cmp-s0-model"),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.3), round="cmp-s0-prompt"),
        ComparisonBlockPlayed(
            block=0, pairs=(pair("model", "t00", True, False),), spend=SpendTotal()
        ),
        ComparisonBlockPlayed(
            block=1, pairs=(pair(cell_label(()), "t05", True, True),), spend=SpendTotal()
        ),
    )
    state = fold_comparison(log)
    assert state.registration == registration
    assert state.started
    assert [b.block for b in state.blocks] == [0]
    assert [b.block for b in state.cells] == [1]
    assert state.played == (0, 1)
    assert running(state) == ("model",)
    assert next_block_number(registration, state.played) == 2


def test_the_block_rule_stops_a_candidate_with_the_numbers_it_rests_on() -> None:
    registration = registered()
    wins = tuple(pair("model", f"t{i:02d}", True, False) for i in range(5))
    counts = arm_counts((ComparisonBlockPlayed(block=0, pairs=wins, spend=SpendTotal()),), "model")
    assert (counts.wins, counts.losses, counts.tasks) == (5, 0, 5)
    stop = arm_stop(registration, "model", 0, counts)
    assert stop is not None
    assert (stop.decision, stop.tasks, stop.wins) == ("graduated", 5, 5)
    assert stop.p_better >= registration.rule.threshold
    even = tuple(pair("model", f"t{i:02d}", i % 2 == 0, i % 2 == 1) for i in range(4))
    tie = arm_counts((ComparisonBlockPlayed(block=0, pairs=even, spend=SpendTotal()),), "model")
    found = arm_stop(registration, "model", 0, tie.model_copy(update={"tasks": 15}))
    assert found is not None
    assert found.decision == "inconclusive"


# --- Claims (B105.5, B105.9 to B105.11) -----------------------------------------------------


def test_a_layer_that_froze_nothing_is_zero_gain_at_its_spend_in_the_family() -> None:
    registration = registered()
    wins = tuple(pair("model", f"t{i:02d}", True, False) for i in range(7))
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.4)),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.33), note="nothing"),
        ComparisonBlockPlayed(block=0, pairs=wins, spend=SpendTotal()),
        ComparisonArmStopped(
            layer="model", block=0, decision="graduated", tasks=7, wins=7, losses=0, p_better=0.98
        ),
    )
    found = claims(fold_comparison(log), utility=UTILITY)
    model, prompt = found.claims
    assert (prompt.kind, prompt.gain, prompt.tasks) == ("none", 0.0, 0)
    assert "zero gain at €0.3000" in prompt.text
    # Holm over both layers: the model layer's p doubles (the layer with nothing has p 1).
    assert model.p_raw == pytest.approx(1 / 128)
    assert model.p_adjusted == pytest.approx(2 / 128)
    assert model.kind == "gain"
    assert model.gain == pytest.approx(1.0)
    assert model.low is not None
    assert model.low > 0
    assert model.drift_tolerance == pytest.approx(model.low, abs=1e-9)
    assert set(model.utility) == {"registered", "h_low", "h_high", "w_low", "w_high"}


def test_claims_against_a_flagged_condition_are_estimates_only() -> None:
    registration = registered()
    wins = tuple(pair("model", f"t{i:02d}", True, False) for i in range(5))
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.4)),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.3)),
        ComparisonBlockPlayed(block=0, pairs=wins, spend=SpendTotal()),
        ComparisonArmStopped(
            layer="model", block=0, decision="graduated", tasks=5, wins=5, losses=0, p_better=0.98
        ),
    )
    refused = (Problem(code="condition_stale", message="condition c is stale"),)
    model, _ = claims(fold_comparison(log), refused=refused, utility=UTILITY).claims
    assert model.kind == "none"
    assert "claims refused: condition c is stale" in model.text
    assert model.gain == pytest.approx(1.0)


def test_utility_compares_the_candidate_and_the_baseline_on_the_same_tasks() -> None:
    pairs = (pair("model", "t00", True, False, usd=0.02), pair("model", "t01", True, True))
    mine, base = utilities(pairs, UTILITY, usd_per_eur=1.0, handoffs={"bc-t00": True})
    # Success under a uniform prior: 3/4 against 2/4; the baseline handed one case off.
    assert mine["registered"] == pytest.approx(0.015 + 0.25 * 4.0)
    assert base["registered"] == pytest.approx(0.01 + 0.75 * 8 * 0.5 + 0.5 * 4.0)


# --- The hand-over (B105.13) ----------------------------------------------------------------


def test_the_hand_over_has_one_curve_point_per_layer() -> None:
    registration = registered()
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.44)),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.33)),
        ComparisonBlockPlayed(
            block=0,
            pairs=(pair("model", "t00", True, False), pair("model", "t01", True, True)),
            spend=SpendTotal(),
        ),
    )
    handed = comparison_handover(log, fold_comparison(log))
    points = {p.layer: p for p in handed.curve}
    assert list(points) == ["model", "prompt"]
    assert points["model"].gain == pytest.approx(0.5)
    assert points["model"].spend_eur == pytest.approx(0.4)
    assert points["prompt"].gain == 0.0
    assert [(e.layer, e.department, e.gain) for e in handed.effects] == [("model", "retail", 0.5)]


# --- The factorial (B105.12) ----------------------------------------------------------------


def test_cells_compose_the_frozen_candidates_on_the_baseline() -> None:
    assert candidate_changes(MODEL, BASELINE) == {"model_options.resolve": "flash-low"}
    assert candidate_changes(PROMPT, BASELINE) == {"context": "sha256:ctx1"}
    both = cell_config(BASELINE, {"model_options.resolve": "flash-low", "context": "sha256:ctx1"})
    assert both == BASELINE.model_copy(update={"context": "sha256:ctx1", "options": MODEL.options})
    assert cell_label(()) == f"{CELL_PREFIX}{BASELINE_CELL}"
    assert cell_layers(cell_label(("model", "prompt"))) == {"model", "prompt"}


def test_the_factorial_reports_effects_whose_shapley_values_sum_to_the_full_gain() -> None:
    registration = registered()
    rates = {(): 0.4, ("model",): 0.6, ("prompt",): 0.5, ("model", "prompt"): 0.8}
    pairs = tuple(
        pair(cell_label(layers), f"t{i:02d}", i < rate * 10, False)
        for layers, rate in rates.items()
        for i in range(10)
    )
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.4)),
        CandidateFrozen(layer="prompt", candidate=PROMPT, spend=spend(0.4)),
        ComparisonBlockPlayed(block=1, pairs=pairs, spend=SpendTotal()),
    )
    state = fold_comparison(log)
    built = factorial_cells(state)
    assert all(isinstance(c, Cell) for c in built)
    assert len(built) == 4
    found = factorial_result(state)
    assert found is not None
    assert found.main == pytest.approx({"model": 0.25, "prompt": 0.15})
    assert found.interactions == pytest.approx({"modelxprompt": 0.05})
    assert math.isclose(sum(found.shapley.values()), 0.8 - 0.4)


def test_a_factorial_without_a_candidate_is_refused() -> None:
    registration = registered()
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=None, spend=spend(0.4)),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.4)),
    )
    found = factorial_cells(fold_comparison(log))
    assert [type(c) for c in found] == [Problem]


# --- The report (B105.14, B119.10, B119.15, B119.16) ----------------------------------------


def test_the_report_names_the_registration_the_condition_and_each_layer() -> None:
    registration = registered()
    log = add(
        start(registration),
        CandidateFrozen(layer="model", candidate=MODEL, spend=spend(0.44)),
        CandidateFrozen(layer="prompt", candidate=None, spend=spend(0.33), note="nothing"),
        ComparisonBlockPlayed(
            block=0, pairs=(pair("model", "t00", True, False),), spend=SpendTotal()
        ),
    )
    state = fold_comparison(log)
    log = add(log, claims(state, utility=UTILITY))
    log = add(
        log,
        HandOverRecorded(
            handover=comparison_handover(log, fold_comparison(log)).model_dump(mode="json")
        ),
    )
    state = fold_comparison(log)
    drift = DriftEstimate(
        condition="sha256:condition", episodes=8, runs=("a",), mean=0.0, tolerance=0.03
    )
    reading = ConditionReading(condition="sha256:condition", waived=("prices",), drift=drift)
    text = render_comparison(
        state,
        ReportContext(
            run=RUN, profile="stub", reading=reading, newer=(2,), spend=spend(0.8),
            condition_usd=1.2, share=RunShare(run=RUN, own=0.8, amortised=0.6),
        ),
    )  # fmt: skip
    assert "Baseline `retail`, version 1, content id `sha256:content`" in text
    assert "version 2 of `retail` exists" in text
    assert "Split lock `sha256:lock`" in text
    assert drawn().digest in text
    assert "Waivers: prices." in text
    assert "over 8 replays from 1 run" in text
    assert "amortised share $0.6000" in text
    assert "- model: candidate model choice resolve on flash-low; spend €0.4000 (discovery" in text
    assert "- prompt: none; nothing: zero gain at €0.3000" in text
    assert "`fast` profile may reach the post" in text
    assert isinstance(state.claimed, ComparisonClaimed)
    assert "## Hand-over" in text
