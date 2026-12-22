"""Step definitions for features/lab_learning.feature (design note 131)."""

import math
from typing import Any, Literal

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import (
    EpisodeGraded,
    EpisodeStarted,
    ExperimentStarted,
    LabMeasured,
    LabStepped,
    LabStopped,
    Log,
)
from habitat_core.lab import (
    LabPolicy,
    LabSpec,
    LayerState,
    Observation,
    choose_step,
    decide_step,
    lab_state,
    load_lab_spec,
    observe,
    pair,
    posterior,
    stop_reason,
)
from habitat_core.lab_learning import (
    carry_over,
    choose_targets,
    frontier_gain,
    ordered_components,
    pending_adoption,
    relative_frontier_gain,
    settled_options,
    target_rates,
)
from habitat_core.lab_report import chain_report, lab_report, render_text
from habitat_core.lab_types import (
    Carried,
    LabConfig,
    LabLayer,
    Paired,
    PanelRun,
    StepOutcome,
    TaskRate,
)
from habitat_core.problems import Problem

from .lab_logs import (
    BASELINE,
    ITEMS,
    add,
    finished_run,
    planned,
    run_started,
    runs,
    sealed,
    spend,
    step,
)

scenarios("lab_learning.feature")

FRONTIER = LabPolicy(adoption="frontier")
PROMPTED = BASELINE.model_copy(update={"context": "sha256:" + "d" * 64})


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.problems: tuple[Problem, ...] = ()
        self.spec: LabSpec | None = None
        self.state = LayerState(layer="model")
        self.exhausted = False
        self.stopped: str | None = None
        self.paired: Paired | None = None
        self.outcome: StepOutcome | None = None
        self.reasons: tuple[str, ...] = ()
        self.frontier_eligible: bool | None = None
        self.log: Log = ()
        self.text = ""
        self.targets: tuple[str, ...] = ()
        self.rates: dict[str, TaskRate] = {}
        self.carried: Carried | None = None
        self.found: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def local(passes: int, seconds: float = 60.0, tokens: int = 50_000) -> tuple[PanelRun, ...]:
    """Ten unpriced panel runs, the first `passes` passing."""
    return tuple(
        PanelRun(
            department=i.department, task_id=i.task_id, seed=i.seed, passed=index < passes,
            spend_usd=None, tokens=tokens, seconds=seconds, episode_id=f"l{index}",
        )
        for index, i in enumerate(ITEMS)
    )  # fmt: skip


def spec_data() -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "layers",
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0, 1],
        "budget": {"tokens": 10_000_000},
        "layers": {
            "model": {"options": ["4b-low", "gemma"]},
            "prompt": {"budget": 12},
            "harness": {"budget": 12},
            "environment": {"budget": 12},
        },
    }


# --- B131.1 and B131.3 ----------------------------------------------------------------------


@given("a layers spec for gus on retail with a prompt, a harness and an environment layer")
def a_spec(ctx: Ctx) -> None:
    ctx.data = spec_data()


@given(parsers.parse("prompt components [{names}]"))
def prompt_components(ctx: Ctx, names: str) -> None:
    ctx.data["layers"]["prompt"]["components"] = [n.strip() for n in names.split(",")]


@given(parsers.parse("harness components [{names}]"))
def harness_components(ctx: Ctx, names: str) -> None:
    ctx.data["layers"]["harness"]["components"] = [n.strip() for n in names.split(",")]


@given(parsers.parse("an environment band of [{low:g}, {high:g}]"))
def band(ctx: Ctx, low: float, high: float) -> None:
    ctx.data["layers"]["environment"]["band"] = [low, high]


@when("the spec is loaded")
def load(ctx: Ctx) -> None:
    found = load_lab_spec(ctx.data, "experiments/x.yaml")
    if isinstance(found, tuple):
        ctx.problems = found
    else:
        ctx.spec = found


@then(parsers.parse('it is refused naming "{field}"'))
def refused(ctx: Ctx, field: str) -> None:
    assert ctx.spec is None
    assert any(p.path == field for p in ctx.problems), ctx.problems


@then("its dump names no chain, components, band, adoption or carry")
def no_new_fields(ctx: Ctx) -> None:
    assert ctx.spec is not None
    dumped = ctx.spec.model_dump_json()
    for name in ("chain", "components", "band", "adoption", "carry"):
        assert f'"{name}"' not in dumped, name


@then("a layer's posterior starts from the policy's prior")
def policy_prior(ctx: Ctx) -> None:
    assert ctx.spec is not None
    policy = ctx.spec.policy
    assert posterior(LayerState(layer="prompt"), policy) == pytest.approx(
        (policy.min_gain, policy.prior_sd)
    )


# --- B131.4 ---------------------------------------------------------------------------------


@given(parsers.parse("the model layer with {history}"))
def model_history(ctx: Ctx, history: str) -> None:
    flat = Observation(gain=0.0, se=0.15)
    states = {
        "two steps without a promotion, no regression": LayerState(
            layer="model", steps=2, since_promotion=2, observations=(flat, flat)
        ),
        "one step that regressed by 30 points": LayerState(
            layer="model",
            steps=1,
            since_promotion=1,
            observations=(Observation(gain=-0.3, se=0.1),),
        ),
        "one step and no option left": LayerState(
            layer="model", steps=1, since_promotion=1, observations=(flat,)
        ),
        "four steps, the last one promoted": LayerState(
            layer="model", steps=4, promotions=1, observations=(flat,) * 4
        ),
    }
    ctx.state = states[history]
    ctx.exhausted = history == "one step and no option left"


@when("its stop is decided")
def decide_stop(ctx: Ctx) -> None:
    ctx.stopped = stop_reason(ctx.state, LabPolicy(), exhausted=ctx.exhausted, affordable=True)


@then(parsers.parse("the model layer {verdict}"))
def verdict(ctx: Ctx, verdict: str) -> None:
    if verdict == "does not stop":
        assert ctx.stopped is None
    else:
        assert verdict == f'stops as "{ctx.stopped}"'


# --- B131.5, B131.6 and B131.11 -------------------------------------------------------------


@given(
    parsers.parse(
        "an unpriced candidate that passes {mine:d} of 10 panel items where the incumbent "
        "passes {theirs:d}, in {how}"
    )
)
def unpriced_pair(ctx: Ctx, mine: int, theirs: int, how: str) -> None:
    factors = {
        "half the seconds per episode": (0.5, 1.0),
        "3 times the seconds per episode": (3.0, 1.0),
        "half the seconds per episode and twice the tokens": (0.5, 2.0),
    }
    seconds, tokens = factors[how]
    ctx.paired = pair(
        local(mine, seconds=60.0 * seconds, tokens=round(50_000 * tokens)), local(theirs)
    )


@when("the step is decided")
def decide(ctx: Ctx) -> None:
    found = decide_step(ctx.paired, LabPolicy())
    ctx.outcome, ctx.reasons = found.outcome, found.reasons


@when("the step is decided under frontier adoption")
def decide_frontier(ctx: Ctx) -> None:
    decide(ctx)
    assert ctx.paired is not None
    assert ctx.outcome is not None
    ctx.frontier_eligible = frontier_gain(ctx.paired, FRONTIER, ctx.outcome).eligible


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.outcome == outcome, ctx.reasons


@then(parsers.parse('note 098\'s rule says "{outcome}"'))
def rule_says(ctx: Ctx, outcome: str) -> None:
    outcome_is(ctx, outcome)


@then("the frontier says it is not eligible")
def not_eligible(ctx: Ctx) -> None:
    assert ctx.frontier_eligible is False


@then(parsers.parse('a reason names "{text}"'))
def reason_names(ctx: Ctx, text: str) -> None:
    assert any(text in r for r in ctx.reasons), ctx.reasons


def unpriced_log() -> Log:
    log: Log = ()
    log = add(log, run_started("workstation_fast"))
    log = add(
        log,
        ExperimentStarted(
            experiment="layers-test", arm="layers", seed=0, spec="sha256:" + "f" * 64, overrides={}
        ),
    )
    log = add(log, planned("workstation_fast"))
    base = local(4)
    log = add(log, step(0, "baseline", BASELINE, BASELINE, base, None, "measured", 0.0))
    return add(log, LabStopped(layer=None, reason="no_learning", step=1, text="nothing promoted"))


@given("a finished unpriced layers run")
def finished_unpriced(ctx: Ctx) -> None:
    ctx.log = unpriced_log()


@when("its scorecard is printed")
def printed(ctx: Ctx) -> None:
    report = lab_report(ctx.log)
    assert report is not None
    ctx.text = render_text(report)


@then(parsers.parse('it says "{text}"'))
def says(ctx: Ctx, text: str) -> None:
    assert text in ctx.text, ctx.text


# --- B131.7 ---------------------------------------------------------------------------------


def _names(text: str) -> tuple[str, ...]:
    return () if text == "nothing" else tuple(n.strip() for n in text.split(","))


@then(parsers.parse("the components named {named} of {available} are {expected}"))
def components_are(named: str, available: str, expected: str) -> None:
    found, _ = ordered_components(_names(available), _names(named))
    assert found == _names(expected)


@then(parsers.parse("the components named {named} of {available} leave out {left}"))
def components_leave_out(named: str, available: str, left: str) -> None:
    _, out = ordered_components(_names(available), _names(named))
    assert out == _names(left)


# --- B131.9 ---------------------------------------------------------------------------------


@given(
    "train tasks a to h, of which the incumbent passed a 0 of 4, b 1 of 4, c 4 of 4 and d 2 of 4"
)
def train_tasks(ctx: Ctx) -> None:
    ctx.rates = {
        t: TaskRate(department="retail", task_id=t, passes=p, graded=4)
        for t, p in (("a", 0), ("b", 1), ("c", 4), ("d", 2))
    }


@when("three targets are chosen in the band 0.3 to 0.7")
def three_targets(ctx: Ctx) -> None:
    ctx.targets = choose_targets(
        tuple("abcdefgh"), ctx.rates, 3, (0.3, 0.7), seed=4, department="retail"
    )


@then("the targets begin with a, b")
def begin_with(ctx: Ctx) -> None:
    assert ctx.targets[:2] == ("a", "b")


@then("the third target has no evidence")
def third_unseen(ctx: Ctx) -> None:
    assert ctx.targets[2] not in ctx.rates


@then("choosing again with the same seed gives the same targets")
def same_targets(ctx: Ctx) -> None:
    before = ctx.targets
    three_targets(ctx)
    assert ctx.targets == before


# --- B131.10 --------------------------------------------------------------------------------


@then(
    parsers.parse(
        "a candidate at {q_c:g} against {q_i:g} at cost ratio {cost:g} has a relative frontier "
        "gain of {gain:g}"
    )
)
def gain_is(q_c: float, q_i: float, cost: float, gain: float) -> None:
    assert relative_frontier_gain(q_c, q_i, (cost,), 0.05) == pytest.approx(gain)


# --- B131.12 --------------------------------------------------------------------------------


def frontier_step(
    index: int, layer: str, candidate: LabConfig, mine: tuple[PanelRun, ...], base: Any
) -> LabStepped:
    found = step(index, layer, candidate, BASELINE, mine, base, "eligible", 1.0)
    assert found.paired is not None
    return found.model_copy(update={"frontier": frontier_gain(found.paired, FRONTIER, "promoted")})


@given(
    "a frontier run whose prompt probe gained 2 of 10 and harness probe gained 4 of 10, "
    "both eligible"
)
def frontier_run(ctx: Ctx) -> None:
    base = runs(4)
    harnessed = BASELINE.model_copy(update={"harness": "sha256:" + "e" * 64})
    log: Log = ()
    log = add(log, planned(layers=("prompt", "harness")))
    log = add(log, step(0, "baseline", BASELINE, BASELINE, base, None, "measured", 1.0))
    ctx.found = add(log, frontier_step(1, "prompt", PROMPTED, runs(6), base))
    ctx.log = add(ctx.found, frontier_step(2, "harness", harnessed, runs(8), base))


@when("the sweep's adoption is decided")
def sweep(ctx: Ctx) -> None:
    ctx.found = (pending_adoption(lab_state(ctx.log), FRONTIER), ctx.found)


@then("harness is adopted, naming the ranking")
def harness_adopted(ctx: Ctx) -> None:
    adopted, _ = ctx.found
    assert adopted is not None
    chosen, reasons = adopted
    assert chosen.layer == "harness"
    assert any(r.startswith("ranking: harness") for r in reasons), reasons


@then("nothing is adopted before every layer has probed")
def not_before(ctx: Ctx) -> None:
    _, half = ctx.found
    assert pending_adoption(lab_state(half), FRONTIER) is None


# --- B131.14 to B131.17 ---------------------------------------------------------------------

OPTIONED = BASELINE.model_copy(update={"option": "4b-low"})
BOTH = OPTIONED.model_copy(update={"context": PROMPTED.context})


def chain_spec() -> LabSpec:
    data = spec_data()
    data["chain"] = True
    found = load_lab_spec(data, "x")
    assert isinstance(found, LabSpec)
    return found


def previous_log(*, measured: bool) -> Log:
    """Baseline 6 of 10; the model option promoted at 7; the prompt promoted at 10."""
    base, opt, best = runs(6), runs(7), runs(10)
    log: Log = ()
    log = add(log, planned(layers=("model", "prompt")))
    log = add(log, step(0, "baseline", BASELINE, BASELINE, base, None, "measured", 1.0))
    log = add(log, step(1, "model", OPTIONED, BASELINE, opt, base, "promoted", 1.0))
    log = add(log, step(2, "prompt", BOTH, OPTIONED, best, opt, "promoted", 2.0))
    if measured:
        log = add(
            log,
            LabMeasured(final=BOTH, baseline=BASELINE, sealed=sealed(0.7, 0.6), spend=spend(1.0)),
        )
    return add(log, LabStopped(layer=None, reason="done", step=3, text="done"))


@given(
    "a previous iteration that adopted a model option gaining 1 of 10 from 6 and a prompt "
    "gaining 3 more, with a sealed gain of a quarter of the panel's"
)
def previous_sealed(ctx: Ctx) -> None:
    ctx.log = previous_log(measured=True)


@given(
    "a previous iteration that adopted a model option gaining 1 of 10 from 6 and a prompt "
    "gaining 3 more, without a sealed measurement"
)
def previous_unsealed(ctx: Ctx) -> None:
    ctx.log = previous_log(measured=False)


@given(
    parsers.parse(
        'a previous iteration whose model option "{option}" was no gain against the start'
    )
)
def previous_rejected(ctx: Ctx, option: str) -> None:
    base = runs(6)
    tried = BASELINE.model_copy(update={"option": option})
    log: Log = ()
    log = add(log, planned(layers=("model", "prompt")))
    log = add(log, step(0, "baseline", BASELINE, BASELINE, base, None, "measured", 1.0))
    log = add(log, step(1, "model", tried, BASELINE, runs(6), base, "no_gain", 1.0))
    ctx.log = add(log, LabStopped(layer=None, reason="no_learning", step=2, text="none"))


@given(
    parsers.parse(
        'a previous iteration whose start\'s context failed train task "{failed}" and passed '
        '"{passed}"'
    )
)
def previous_failing(ctx: Ctx, failed: str, passed: str) -> None:
    log: Log = ()
    log = add(log, planned(layers=("prompt", "environment")))
    log = add(log, step(0, "baseline", BASELINE, BASELINE, runs(5), None, "measured", 1.0))
    graded: tuple[tuple[str, Literal["pass", "fail"]], ...] = ((failed, "fail"), (passed, "pass"))
    for task, outcome in graded:
        episode = f"ep-{task}"
        log = add(
            log,
            EpisodeStarted(
                agent="gus", department="retail", task_id=task, split="train", seed=0,
                context=BASELINE.context, episode_id=episode,
            ),
        )  # fmt: skip
        log = add(
            log,
            EpisodeGraded(
                episode_id=episode, agent="gus", department="retail", task_id=task,
                outcome=outcome, basis=(), checks=(), reported=(), termination="done",
                governed=False, trajectory="sha256:" + "a" * 64,
            ),
        )  # fmt: skip
    ctx.log = add(log, LabStopped(layer=None, reason="no_learning", step=1, text="none"))


@when("the next start is decided")
def next_start(ctx: Ctx) -> None:
    ctx.carried = carry_over(ctx.log, chain_spec(), "exp-x-layers-s0", 2)


@then("the context is carried and the option is not")
def context_carried(ctx: Ctx) -> None:
    carried = ctx.carried
    assert carried is not None
    assert carried.optimism == pytest.approx(0.25)
    assert carried.start.context == PROMPTED.context
    assert carried.start.option is None


@then("each piece's decision is recorded with its gain, discount and reason")
def pieces_recorded(ctx: Ctx) -> None:
    assert ctx.carried is not None
    pieces = {p.piece: p for p in ctx.carried.pieces}
    assert set(pieces) == {"option", "context"}
    assert pieces["option"].gain == pytest.approx(0.1 / 0.6, abs=1e-5)
    assert pieces["option"].discounted == pytest.approx(0.25 * 0.1 / 0.6, abs=1e-5)
    assert not pieces["option"].carried
    assert pieces["context"].carried
    assert "carried" in pieces["context"].reason


@then("the optimism is 0.5 and says it is assumed")
def assumed(ctx: Ctx) -> None:
    assert ctx.carried is not None
    assert ctx.carried.optimism == pytest.approx(0.5)
    assert "assumed" in ctx.carried.optimism_reason


@then("each layer's prior is its previous posterior widened by 0.05")
def widened(ctx: Ctx) -> None:
    assert ctx.carried is not None
    state = lab_state(ctx.log)
    for layer, mine in state.layers.items():
        mean, sd = posterior(mine, LabPolicy())
        prior = ctx.carried.priors[layer]
        assert prior.mean == pytest.approx(mean, abs=1e-5)
        assert prior.sd == pytest.approx(math.sqrt(sd**2 + 0.05**2), abs=1e-5)


@then("a run planned with them probes every layer once before any steps twice")
def probes_again(ctx: Ctx) -> None:
    assert ctx.carried is not None
    states: dict[LabLayer, LayerState] = {
        layer: LayerState(layer=layer, prior=prior) for layer, prior in ctx.carried.priors.items()
    }
    chosen: list[LabLayer] = []
    for index in range(len(states)):
        found = choose_step(
            states, dict.fromkeys(states, 1.0), dict.fromkeys(states, True),
            seed=0, step=index, policy=LabPolicy(),
        )  # fmt: skip
        assert found.layer is not None
        assert found.phase == "probe"
        chosen.append(found.layer)
        states[found.layer] = observe(states[found.layer], "no_gain", None, 1.0)
    assert sorted(chosen) == sorted(states)


@then(
    parsers.parse(
        '"{option}" is settled against a start with the same context, harness and curriculum'
    )
)
def settled_same(ctx: Ctx, option: str) -> None:
    assert ctx.carried is not None
    assert ctx.carried.start == BASELINE
    assert option in settled_options(ctx.carried, BASELINE)


@then(parsers.parse('"{option}" is not settled against a start with another context'))
def settled_other(ctx: Ctx, option: str) -> None:
    assert option not in settled_options(ctx.carried, PROMPTED)


@then(parsers.parse('the carried failing tasks are "{task}"'))
def failing_tasks(ctx: Ctx, task: str) -> None:
    assert ctx.carried is not None
    assert tuple(r.task_id for r in ctx.carried.failing) == (task,)


@then(parsers.parse('the next iteration\'s first targets begin with "{task}"'))
def targets_begin(ctx: Ctx, task: str) -> None:
    rates = target_rates((), BASELINE.context, "retail", ctx.carried)
    found = choose_targets(("9", "8", task), rates, 1, (0.3, 0.7), seed=1, department="retail")
    assert found == (task,)


# --- B131.18 --------------------------------------------------------------------------------


@given("two finished iterations of a chain, the second carrying the first's context")
def two_iterations(ctx: Ctx) -> None:
    first = finished_run()
    second_start = PROMPTED
    carried = carry_over(first, chain_spec(), "exp-layers-test-layers-s0", 2)
    assert carried.start == second_start
    log: Log = ()
    log = add(log, planned().model_copy(update={"baseline": second_start, "carried": carried}))
    log = add(log, step(0, "baseline", second_start, second_start, runs(7), None, "measured", 1.0))
    better = second_start.model_copy(update={"harness": "sha256:" + "9" * 64})
    log = add(log, step(1, "harness", better, second_start, runs(9), runs(7), "promoted", 1.0))
    log = add(log, LabStopped(layer=None, reason="done", step=2, text="done"))
    ctx.found = (first, log)


@when("the chain is reported twice")
def chain_twice(ctx: Ctx) -> None:
    first, second = ctx.found
    reports = [lab_report(first), lab_report(second)]
    assert all(r is not None for r in reports)
    found = [r for r in reports if r is not None]
    ctx.found = (chain_report(found), chain_report(found))


@then("the two reports are equal")
def reports_equal(ctx: Ctx) -> None:
    one, two = ctx.found
    assert one is not None
    assert one == two


@then("the trajectory runs from the first iteration's start to the second's end")
def trajectory(ctx: Ctx) -> None:
    report, _ = ctx.found
    assert report.start == pytest.approx(0.4)
    assert report.end == pytest.approx(0.9)
    assert [line.iteration for line in report.iterations] == [1, 2]


@then("the second iteration lists what it carried")
def lists_carried(ctx: Ctx) -> None:
    report, _ = ctx.found
    assert report.iterations[1].carried
    assert report.iterations[1].carried[0].startswith("context")
    assert report.iterations[1].adopted[0].startswith("harness")
