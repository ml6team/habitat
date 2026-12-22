"""Step definitions for features/quick_scan.feature (design note 138)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    Actor,
    EpisodeCompleted,
    EpisodeStarted,
    ExperimentStarted,
    LabStepped,
    LabStepStarted,
    Log,
    Payload,
    PhaseFinished,
    append,
)
from habitat_core.lab import EfficiencyPolicy, LabPolicy, decide_step, load_lab_spec, pair
from habitat_core.lab_learning import move_weight, move_weights
from habitat_core.lab_report import lab_report
from habitat_core.lab_types import LabConfig, OptionSettings, PanelRun, SpendTotal
from habitat_core.phases import (
    LoopRecord,
    detectable_gain,
    finding,
    model_label,
    model_settled,
    option_label,
    settled_layers,
)
from habitat_core.runs import in_flight
from habitat_core.sequential import early_stop, look, p_gain_at_least, stop_text

from .lab_logs import BASELINE, add, planned, spend

scenarios("quick_scan.feature")

POLICY = LabPolicy(
    promote_probability=0.9,
    efficiency=EfficiencyPolicy(margin=0.05, min_saving=0.2, confidence=0.9),
)
TASKS = 13
SEEDS = 3
# Passes per task of the reference incumbent (the simulation's B138.17 fixture), and of a weak one.
STANDARD = [1, 1, 1, 2, 0, 3, 1, 3, 1, 2, 1, 3, 0]
WEAK = [0, 0, 1, 1, 0, 1, 0, 2, 1, 0, 1, 1, 0]
REFERENCE = [0, 1, 0, 1, 0, 3, 0, 2, 1, 3, 0, 2, 0]
START = LabConfig(context="sha256:" + "a" * 64)


def item_runs(
    passes: list[int], *, prefix: str, seconds: float = 100.0, keep: Any = None
) -> list[PanelRun]:
    """Every (task, seed), passing when seed < passes[task]; in stratified order, seed first."""
    return [
        PanelRun(
            department="retail",
            task_id=str(t + 1),
            seed=s,
            passed=s < passes[t],
            seconds=seconds,
            episode_id=f"{prefix}-{t + 1}-{s}",
        )
        for s in range(SEEDS)
        for t in range(TASKS)
        if keep is None or keep(t, s)
    ]


class Ctx:
    def __init__(self) -> None:
        self.incumbent: list[PanelRun] = []
        self.finished: list[PanelRun] = []
        self.history: list[LoopRecord] = []
        self.steps: list[LabStepped] = []
        self.data: dict[str, Any] = {}
        self.log: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B138.1 -----------------------------------------------------------------------------------


def _spec(**changes: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {
        "version": 0,
        "kind": "layers",
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0, 1, 2],
        "budget": {"tokens": 1_000_000},
        "layers": {
            "model": {"options": ["e4b-low"]},
            "prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6},
            "harness": {"budget": 30, "minibatch": 3, "validation_limit": 6},
        },
        "policy": {"schedule": "phases"},
    }
    for path, value in changes.items():
        here = spec
        *head, last = path.split(".")
        for key in head:
            here = here[key]
        here[last] = value
    return spec


@when(parsers.parse("a phased spec sets {field} to {value:d}"), target_fixture="refused")
def phased_spec(field: str, value: int) -> Any:
    path = {
        "the prompt's attempts": "layers.prompt.attempts",
        "the harness's attempts": "layers.harness.attempts",
        "the diagnosis's tasks": "policy.diagnose",
    }[field]
    return load_lab_spec(_spec(**{path: value}), "experiments/x.yaml")


@then(parsers.parse('it is refused naming "{path}"'))
def refused_naming(refused: Any, path: str) -> None:
    assert isinstance(refused, tuple)
    assert any(problem.path == path for problem in refused), refused


# --- The look -----------------------------------------------------------------------------------


@given("an incumbent's panel of 13 tasks at 3 seeds")
def standard_incumbent(ctx: Ctx) -> None:
    ctx.incumbent = item_runs(STANDARD, prefix="i")


@given("a weak incumbent's panel of 13 tasks at 3 seeds")
def weak_incumbent(ctx: Ctx) -> None:
    ctx.incumbent = item_runs(WEAK, prefix="i")


@when("the candidate has finished every task's first seed but task 12's")
def all_but_one(ctx: Ctx) -> None:
    ctx.finished = [
        r.model_copy(update={"episode_id": "c" + r.episode_id})
        for r in ctx.incumbent
        if r.seed == 0 and r.task_id != "12"
    ]


@then("the look says nothing yet")
def nothing_yet(ctx: Ctx) -> None:
    assert look(ctx.incumbent, ctx.finished, POLICY) is None


def _candidate(ctx: Ctx, n: int, wins: int, losses: int, seconds: float = 100.0) -> None:
    """The candidate's first n items in stratified order: the incumbent's outcomes, with
    `wins` of its failures turned to passes and `losses` of its passes to failures."""
    first = ctx.incumbent[:n]
    failed = [i for i, r in enumerate(first) if not r.passed]
    passed = [i for i, r in enumerate(first) if r.passed]
    assert len(failed) >= wins
    assert len(passed) >= losses
    flip = set(failed[:wins]) | set(passed[:losses])
    ctx.finished = [
        r.model_copy(
            update={
                "passed": (not r.passed) if i in flip else r.passed,
                "episode_id": "c" + r.episode_id,
                "seconds": seconds,
            }
        )
        for i, r in enumerate(first)
    ]


@when(
    parsers.parse(
        "the candidate has lost {losses:d} and won none of its first {n:d} items, in the same "
        "seconds"
    )
)
def lost_some(ctx: Ctx, losses: int, n: int) -> None:
    _candidate(ctx, n, 0, losses)


@when(parsers.parse("the candidate has won {wins:d} and lost none of its first {n:d} items"))
def won_some(ctx: Ctx, wins: int, n: int) -> None:
    _candidate(ctx, n, wins, 0)


@when(parsers.parse("the candidate has won {wins:d} and lost {losses:d} of its first {n:d} items"))
def won_and_lost(ctx: Ctx, wins: int, losses: int, n: int) -> None:
    _candidate(ctx, n, wins, losses)


def _stop(ctx: Ctx) -> Any:
    found = look(ctx.incumbent, ctx.finished, POLICY)
    assert found is not None
    return early_stop(found, ctx.finished, ctx.incumbent, POLICY)


@then(parsers.parse("the panel stops for {rule} after {n:d} of {of:d} items"))
def stops_for(ctx: Ctx, rule: str, n: int, of: int) -> None:
    found = _stop(ctx)
    assert found is not None
    assert found.rule == rule, found
    assert (found.finished, found.of) == (n, of)
    ctx.data["stop"] = found


@then("the stop says the efficiency route was closed")
def says_closed(ctx: Ctx) -> None:
    assert "the efficiency route closed" in stop_text(ctx.data["stop"])


@then("the panel goes on")
def goes_on(ctx: Ctx) -> None:
    assert _stop(ctx) is None


@given("the reference panel of the simulation")
def reference(ctx: Ctx) -> None:
    ctx.incumbent = item_runs(STANDARD, prefix="i")


@when(
    parsers.parse("the candidate has finished {n:d} items of it, in half the incumbent's seconds")
)
def reference_candidate(ctx: Ctx, n: int) -> None:
    ctx.finished = item_runs(REFERENCE, prefix="c", seconds=50.0)[:n]


@then(
    parsers.parse(
        "P(quality) is {quality:f}, P(efficiency) is {efficiency:f} and P(gain of 5 pts) is "
        "{gain:f}"
    )
)
def reference_numbers(ctx: Ctx, quality: float, efficiency: float, gain: float) -> None:
    found = look(ctx.incumbent, ctx.finished, POLICY)
    assert found is not None
    assert found.p_efficiency is not None
    assert round(found.p_quality, 6) == quality
    assert round(found.p_efficiency, 6) == efficiency
    assert round(p_gain_at_least(ctx.incumbent, ctx.finished, 0.05), 6) == gain


# --- B138.7 ---------------------------------------------------------------------------------------


@given(parsers.parse("a faster candidate that won {wins:d} and lost {losses:d} of 39 panel items"))
def faster_candidate(ctx: Ctx, wins: int, losses: int) -> None:
    ctx.incumbent = item_runs(STANDARD, prefix="i")
    _candidate(ctx, 39, wins, losses, seconds=50.0)


@then("under the point rule it is promoted for efficiency")
def point_rule(ctx: Ctx) -> None:
    point = POLICY.model_copy(update={"efficiency": EfficiencyPolicy(margin=0.05, min_saving=0.2)})
    found = decide_step(pair(ctx.finished, ctx.incumbent), point)
    assert found.outcome == "promoted_efficiency"


@then(parsers.parse("with an efficiency confidence of {confidence:f} it is not"))
def confident_rule(ctx: Ctx, confidence: float) -> None:
    assert POLICY.efficiency.confidence == confidence
    found = decide_step(pair(ctx.finished, ctx.incumbent), POLICY)
    assert found.outcome != "promoted_efficiency", found


# --- Phases ---------------------------------------------------------------------------------------


def _finished(
    loop: int, layer: Any, *, settled: bool = False, gain: float | None = None
) -> LoopRecord:
    return LoopRecord(
        loop=loop,
        run=f"run-{loop}",
        phase=layer,
        finished=PhaseFinished(
            loop=loop,
            layer=layer,
            finding=f"the {layer} phase's finding",
            settled=settled,
            settled_reason="settled" if settled else "",
            adopted=1 if gain is not None else None,
            gain=gain,
        ),
    )


LAYERS = ("model", "prompt", "harness", "environment")


@given("loops that ran the model, prompt, harness and environment phases")
def four_loops(ctx: Ctx) -> None:
    ctx.history = [_finished(i + 1, layer) for i, layer in enumerate(LAYERS)]


@when("the model phase settled its layer")
def model_settles(ctx: Ctx) -> None:
    ctx.history[0] = _finished(1, "model", settled=True)


@when(parsers.parse("the prompt phase adopted a change of {points:d} pts"))
def prompt_adopted(ctx: Ctx, points: int) -> None:
    ctx.history[1] = _finished(2, "prompt", gain=points / 100)


@then("the model layer is not settled")
def not_settled(ctx: Ctx) -> None:
    assert "model" not in settled_layers(ctx.history, POLICY)


# --- B138.20 ----------------------------------------------------------------------------------


def _option_step(ctx: Ctx, step: int, option: str, runs: list[PanelRun]) -> LabStepped:
    candidate = START.model_copy(update={"option": option})
    return LabStepped(
        step=step,
        layer="model",
        phase="planned",
        incumbent=START,
        candidate=candidate,
        runs=tuple(runs),
        paired=pair(runs, ctx.incumbent),
        outcome="regressed",
        reasons=(),
        spend=SpendTotal(),
        seconds=0.0,
        label=f"option {option}",
    )


@when("two options lost clearly")
def two_lost(ctx: Ctx) -> None:
    lost = item_runs([0] * TASKS, prefix="x")
    ctx.steps = [_option_step(ctx, 1, "a", lost), _option_step(ctx, 2, "b", lost)]


@when(parsers.parse("one of them instead won {wins:d} and lost {losses:d} of the 39 items"))
def one_ties(ctx: Ctx, wins: int, losses: int) -> None:
    _candidate(ctx, 39, wins, losses)
    ctx.steps[1] = _option_step(ctx, 2, "b", ctx.finished)


def _settled(ctx: Ctx) -> tuple[bool, str]:
    from habitat_core.lab import config_key

    return model_settled(ctx.steps, {config_key(START): tuple(ctx.incumbent)}, POLICY)


@then("the model layer is settled")
def is_settled(ctx: Ctx) -> None:
    assert _settled(ctx)[0]


@then("the model layer is not settled, naming that option")
def is_open(ctx: Ctx) -> None:
    settled, why = _settled(ctx)
    assert not settled
    assert "option b" in why
    assert "option a" not in why


# --- B138.18 ----------------------------------------------------------------------------------


@when(
    parsers.parse(
        "a model phase's best option won {wins:d} and lost {losses:d} of 39 items and nothing "
        "was adopted"
    )
)
def best_lost(ctx: Ctx, wins: int, losses: int) -> None:
    _candidate(ctx, 39, wins, losses)
    best = _option_step(ctx, 1, "e4b-low", ctx.finished).model_copy(
        update={"label": "Gemma 4 E4B, low reasoning", "outcome": "no_gain"}
    )
    worse = _option_step(ctx, 2, "e4b-none", item_runs([0] * TASKS, prefix="y"))
    ctx.data["finding"] = finding(
        "model",
        [best, worse],
        None,
        "Qwen3.5 4B, low reasoning",
        detectable_gain(ctx.incumbent, 39),
    )


@then(parsers.parse('its finding says "{text}"'))
def finding_says(ctx: Ctx, text: str) -> None:
    assert text in ctx.data["finding"], ctx.data["finding"]


@then("it says the smallest gain the scan detects")
def says_detectable(ctx: Ctx) -> None:
    assert "this scan cannot detect gains below about" in ctx.data["finding"]


# --- B138.23 ----------------------------------------------------------------------------------


@then(parsers.parse('"{model}" at "{reasoning}" reads "{text}"'))
def reads(model: str, reasoning: str, text: str) -> None:
    found = OptionSettings(backend="b", model=model, reasoning=reasoning)
    assert option_label(found) == text
    assert model_label(model) == text.split(",")[0]


# --- B138.28 ----------------------------------------------------------------------------------


@given(
    "a step whose panel runs recorded 100,000 tokens with the customer's and 90,000 without",
    target_fixture="report",
)
def team_tokens() -> Any:
    runs = tuple(
        PanelRun(
            department="retail",
            task_id=str(t),
            seed=0,
            passed=t % 2 == 0,
            tokens=100_000,
            team_tokens=90_000,
            seconds=60.0,
            episode_id=f"e{t}",
        )
        for t in range(10)
    )
    log: Log = ()
    log = add(
        log,
        ExperimentStarted(experiment="layers-test", arm="layers", seed=0, spec="s", overrides={}),
    )
    log = add(log, planned())
    log = add(
        log,
        LabStepped(
            step=0, layer="baseline", phase="baseline", incumbent=BASELINE, candidate=BASELINE,
            runs=runs, paired=None, outcome="measured", reasons=(), spend=spend(0.0), seconds=1.0,
        ),
    )  # fmt: skip
    return lab_report(log)


@then("the report's arm reads 90,000 tokens an episode")
def reads_team(report: Any) -> None:
    assert report.steps[0].candidate.tokens_per_episode == 90_000
    assert report.baseline.tokens_per_episode == 90_000


# --- B138.30 ----------------------------------------------------------------------------------


@then(
    "with tasks played 2 of 4, 4 of 4 and 0 of 4, a task never played weighs the median of "
    "their weights"
)
def median_weight() -> None:
    evidence = {("r", "1"): (2, 4), ("r", "2"): (4, 4), ("r", "3"): (0, 4)}
    keys = [("r", "1"), ("r", "2"), ("r", "3"), ("r", "4")]
    found = move_weights(keys, evidence)
    weights = sorted(move_weight(*evidence[k]) for k in keys[:3])
    assert found[("r", "4")] == weights[1]
    assert found[("r", "1")] == move_weight(2, 4)


@then("without evidence every task weighs the same")
def same_weight() -> None:
    found = move_weights([("r", "1"), ("r", "2")], {})
    assert len(set(found.values())) == 1


# --- B138.22 ----------------------------------------------------------------------------------

T0 = datetime(2026, 10, 24, 20, 0, tzinfo=UTC)


def _add(log: Log, payload: Payload) -> Log:
    return append(
        log,
        run="exp-x-layers-s0",
        at=T0 + timedelta(minutes=len(log)),
        actor=Actor(kind="system", id="control"),
        payload=payload,
    )


@given(
    parsers.parse(
        'a run whose step {step:d} started as attempt {attempt:d} of {of:d} on "{label}" over '
        "{items:d} items"
    )
)
def started_step(ctx: Ctx, step: int, attempt: int, of: int, label: str, items: int) -> None:
    ctx.log = _add(
        (),
        LabStepStarted(
            step=step, layer="harness", label=label, items=items, attempt=attempt, of=of
        ),
    )


@when(parsers.parse("{started:d} of its episodes started and {done:d} finished, {passed:d} passed"))
def episodes_ran(ctx: Ctx, started: int, done: int, passed: int) -> None:
    for n in range(started):
        ctx.log = _add(
            ctx.log,
            EpisodeStarted(agent="gus", department="retail", task_id=str(n), split="validation",
                           seed=0, episode_id=f"e{n}"),
        )  # fmt: skip
    for n in range(done):
        ctx.log = _add(
            ctx.log,
            EpisodeCompleted(agent="gus", department="retail", task_id=str(n), passed=n < passed,
                             reward_basis=(), episode_id=f"e{n}"),
        )  # fmt: skip


@then(
    parsers.parse(
        'the run\'s in-flight line reads attempt {attempt:d} of {of:d}, "{label}", {done:d} of '
        "{items:d} items"
    )
)
def in_flight_line(ctx: Ctx, attempt: int, of: int, label: str, done: int, items: int) -> None:
    found = in_flight(ctx.log)
    assert found is not None
    assert (found.attempt, found.of, found.label) == (attempt, of, label)
    assert (found.completed, found.items) == (done, items)
    assert found.since is not None


def test_the_longest_items_of_a_seed_start_first() -> None:
    """Design note 138 §2, amended: within a seed, the incumbent's longest items first."""
    from habitat_core.lab_types import PanelItem
    from habitat_core.sequential import stratified_order

    items = tuple(PanelItem(department="retail", task_id=t, seed=s) for s in (0, 1) for t in "abc")
    took = {("retail", "b", 0): 900.0, ("retail", "c", 0): 100.0, ("retail", "a", 0): 500.0}
    took[("retail", "b", 1)] = 50.0
    order = stratified_order(items, 0, took)
    assert [items[i].seed for i in order] == [0, 0, 0, 1, 1, 1]
    assert [items[i].task_id for i in order[:3]] == ["b", "a", "c"]
    assert items[order[3]].task_id == "b"


def test_a_best_option_ahead_of_the_start_reads_inconclusive() -> None:
    """B138.18 (25 Oct 2026): ahead but short of the rule is "inconclusive", and the
    options that regressed are counted."""
    ctx = Ctx()
    ctx.incumbent = item_runs(STANDARD, prefix="i")
    _candidate(ctx, 39, 4, 0)
    best = _option_step(ctx, 1, "e4b-low", ctx.finished).model_copy(
        update={"label": "Gemma 4 E4B, low reasoning", "outcome": "no_gain"}
    )
    worse = _option_step(ctx, 2, "e4b-none", item_runs([0] * TASKS, prefix="y"))
    text = finding("model", [best, worse], None, "Qwen3.5 4B, low reasoning", 0.21)
    assert text.startswith("No option is adopted: the best, Gemma 4 E4B, low reasoning, +10 pts")
    assert "is inconclusive (P(better) " in text
    assert "1 other regressed" in text
    assert "this scan cannot detect gains below about 21 pts" in text
