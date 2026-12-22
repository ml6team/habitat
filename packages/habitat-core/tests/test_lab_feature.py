"""Step definitions for features/lab.feature (design note 098)."""

from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import LabStepped, Log
from habitat_core.lab import (
    Choice,
    LabBudget,
    LabPolicy,
    LabSpec,
    LayerState,
    StepCost,
    StepDecision,
    campaign_admits,
    choose_step,
    decide_step,
    fits,
    lab_problems,
    load_lab_spec,
    observe,
    pair,
    stop_reason,
)
from habitat_core.lab_report import (
    LabReport,
    campaign_report,
    lab_report,
    render_text,
)
from habitat_core.lab_types import LAB_LAYERS, LabLayer, Paired, SpendTotal
from habitat_core.problems import Problem
from habitat_core.state import check

from .lab_logs import ITEMS, add, finished_run, planned, run_started, runs

scenarios("lab.feature")

POLICY = LabPolicy()


class Ctx:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.priced = True
        self.validation: dict[str, tuple[str, ...]] = {"retail": ("1", "2", "3")}
        self.problems: tuple[Problem, ...] = ()
        self.paired: Paired | None = None
        self.decision: StepDecision | None = None
        self.states: dict[LabLayer, LayerState] = {}
        self.costs: dict[LabLayer, float] = {}
        self.chosen: list[LabLayer | None] = []
        self.choices: list[Choice] = []
        self.state = LayerState(layer="prompt")
        self.affordable = True
        self.stopped: str | None = None
        self.budget = LabBudget(eur=8)
        self.spent = SpendTotal()
        self.allowed: bool | None = None
        self.log: Log = ()
        self.reports: list[LabReport] = []
        self.text = ""
        self.problem_codes: tuple[str, ...] = ()
        self.pooled: Any = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B098.1 ---------------------------------------------------------------------------------


@given(parsers.parse("a layers spec for gus on retail with a budget of {amount:d} euros"))
def euros(ctx: Ctx, amount: int) -> None:
    ctx.data = {
        "version": 0,
        "kind": "layers",
        "agent": "gus",
        "departments": ["retail"],
        "seeds": [0],
        "budget": {"eur": amount},
        "layers": {"model": {"options": ["lite-low"]}, "prompt": {"budget": 12}},
    }


@given(parsers.parse("a layers spec for gus on retail with a budget of {amount:d} tokens"))
def tokens(ctx: Ctx, amount: int) -> None:
    euros(ctx, 8)
    ctx.data["budget"] = {"tokens": amount}


@given("the budget names neither euros nor tokens")
def no_cap(ctx: Ctx) -> None:
    ctx.data["budget"] = {"usd_per_eur": 1.1}


@given(parsers.parse('a layer called "{name}"'))
def unknown_layer(ctx: Ctx, name: str) -> None:
    ctx.data["layers"][name] = {"budget": 3}


@given(parsers.parse('the model option "{option}" the profile does not declare'))
def unknown_option(ctx: Ctx, option: str) -> None:
    ctx.data["layers"]["model"] = {"options": [option]}


@given(parsers.parse('the department "{department}", for which gus has no badge'))
def no_badge(ctx: Ctx, department: str) -> None:
    ctx.data["departments"] = [department]
    ctx.validation[department] = ("1",)


@given("the agent ava, who also holds a badge for airline")
def two_badges(ctx: Ctx) -> None:
    ctx.data["agent"] = "ava"


@given("a profile on which some role has no price")
def unpriced(ctx: Ctx) -> None:
    ctx.priced = False


@given("departments with no validation task")
def no_validation(ctx: Ctx) -> None:
    ctx.validation = {}


@when("the spec is checked against the reference workspace")
def checked(ctx: Ctx) -> None:
    loaded = load_lab_spec(ctx.data, "experiments/layers-test.yaml")
    if isinstance(loaded, tuple):
        ctx.problems = loaded
        return
    ctx.problems = lab_problems(
        loaded,
        "experiments/layers-test.yaml",
        badges={"ava": ("retail", "airline"), "ben": ("telecom",), "gus": ("retail",)},
        options=("lite-low", "lite-high", "flash-low"),
        priced=ctx.priced,
        validation=ctx.validation,
    )


@then(parsers.parse('it is refused naming "{field}"'))
def refused(ctx: Ctx, field: str) -> None:
    assert any(p.path is not None and p.path.startswith(field) for p in ctx.problems), ctx.problems


@then("it is accepted")
def accepted(ctx: Ctx) -> None:
    assert ctx.problems == ()


# --- B098.5 ---------------------------------------------------------------------------------


@given(
    parsers.re(
        r"a candidate that passes (?P<mine>\d+) of 10 panel items where the incumbent passes "
        r"(?P<theirs>\d+), at (?P<cost>the same|half the|3 times the) cost per episode"
    )
)
def compared(ctx: Ctx, mine: str, theirs: str, cost: str) -> None:
    factor = {"the same": 1.0, "half the": 0.5, "3 times the": 3.0}[cost]
    ctx.paired = pair(runs(int(mine), usd=0.1 * factor), runs(int(theirs), usd=0.1))


@when("the step is decided")
def decided(ctx: Ctx) -> None:
    ctx.decision = decide_step(ctx.paired, POLICY)


@then(parsers.parse('the outcome is "{outcome}"'))
def outcome_is(ctx: Ctx, outcome: str) -> None:
    assert ctx.decision is not None
    assert ctx.decision.outcome == outcome, ctx.decision


@then("a reason names the cost limit")
def cost_reason(ctx: Ctx) -> None:
    assert ctx.decision is not None
    assert any("limit" in r for r in ctx.decision.reasons), ctx.decision.reasons


# --- B098.6, B098.7 -------------------------------------------------------------------------


@given(
    parsers.parse(
        "four layers that have not stepped, with estimated step costs model {model:f}, "
        "prompt {prompt:f}, harness {harness:f} and environment {environment:f} dollars"
    )
)
def fresh(ctx: Ctx, model: float, prompt: float, harness: float, environment: float) -> None:
    ctx.states = {layer: LayerState(layer=layer) for layer in LAB_LAYERS}
    ctx.costs = {"model": model, "prompt": prompt, "harness": harness, "environment": environment}


@when("the runner chooses four steps, each layer observing no gain")
def four_steps(ctx: Ctx) -> None:
    for index in range(4):
        choice = choose_step(
            ctx.states, ctx.costs, dict.fromkeys(LAB_LAYERS, True), seed=0, step=index + 1,
            policy=POLICY,
        )  # fmt: skip
        assert choice.layer is not None
        ctx.chosen.append(choice.layer)
        ctx.states[choice.layer] = observe(
            ctx.states[choice.layer], "no_gain", pair(runs(5), runs(5)), 1.0
        )


@then(parsers.parse("the layers chosen are {names}"))
def chosen_order(ctx: Ctx, names: str) -> None:
    assert ctx.chosen == [n.strip() for n in names.split(",")]


def _stepped(gains: dict[LabLayer, float]) -> dict[LabLayer, LayerState]:
    states: dict[LabLayer, LayerState] = {}
    for layer, gain in gains.items():
        passes = 5 + round(gain * 10)
        states[layer] = observe(
            LayerState(layer=layer), "no_gain", pair(runs(passes), runs(5)), 1.0
        )
    return states


@given(
    parsers.parse(
        "four layers that have each stepped once with gains model {model:f}, prompt {prompt:f}, "
        "harness {harness:f} and environment {environment:f}"
    )
)
def stepped_once(ctx: Ctx, model: float, prompt: float, harness: float, environment: float) -> None:
    ctx.states = _stepped(
        {"model": model, "prompt": prompt, "harness": harness, "environment": environment}
    )
    ctx.costs = dict.fromkeys(LAB_LAYERS, 1.0)


@when("the runner chooses the next step twice with the same seed")
def twice(ctx: Ctx) -> None:
    for _ in range(2):
        ctx.choices.append(
            choose_step(
                ctx.states,
                ctx.costs,
                dict.fromkeys(LAB_LAYERS, True),
                seed=3,
                step=5,
                policy=POLICY,
            )
        )


@then("both choices name the same layer and record the same draws")
def same_choice(ctx: Ctx) -> None:
    first, second = ctx.choices
    assert first == second
    assert first.phase == "thompson"
    assert first.layer is not None


@when("the runner chooses the next step with seeds 0 to 19")
def many_seeds(ctx: Ctx) -> None:
    for seed in range(20):
        found = choose_step(
            ctx.states, ctx.costs, dict.fromkeys(LAB_LAYERS, True), seed=seed, step=5,
            policy=POLICY,
        )  # fmt: skip
        ctx.chosen.append(found.layer)


@then(parsers.parse("{layer} is chosen most often"))
def most_often(ctx: Ctx, layer: str) -> None:
    counts = {name: ctx.chosen.count(name) for name in LAB_LAYERS}
    assert max(counts, key=lambda name: counts[name]) == layer, counts


# --- B098.8 ---------------------------------------------------------------------------------


@given(parsers.parse("a layer with {history}"))
def history(ctx: Ctx, history: str) -> None:
    state = LayerState(layer="prompt")
    match history:
        case "two steps in a row that proposed nothing":
            for _ in range(2):
                state = observe(state, "nothing_proposed", None, 0.1)
        case "four steps, the last one promoted":
            for _ in range(3):
                state = observe(state, "no_gain", pair(runs(6), runs(5)), 1.0)
            state = observe(state, "promoted", pair(runs(9), runs(5)), 1.0)
        case "one step that regressed by 30 points":
            state = observe(state, "regressed", pair(runs(2), runs(5)), 1.0)
        case "two steps without a promotion, no regression":
            for _ in range(2):
                state = observe(state, "no_gain", pair(runs(6), runs(5)), 1.0)
        case "one promoted step and no affordable next step":
            state = observe(state, "promoted", pair(runs(9), runs(5)), 1.0)
            ctx.affordable = False
        case "one promoted step that gained 20 points":
            state = observe(state, "promoted", pair(runs(7), runs(5)), 1.0)
        case _:
            raise AssertionError(history)
    ctx.state = state


@when("its stop is decided")
def stop_decided(ctx: Ctx) -> None:
    ctx.stopped = stop_reason(ctx.state, POLICY, exhausted=False, affordable=ctx.affordable)


@then(parsers.parse('it stops as "{reason}"'))
def stops_as(ctx: Ctx, reason: str) -> None:
    assert ctx.stopped == reason, ctx.stopped


@then("it does not stop")
def keeps_going(ctx: Ctx) -> None:
    assert ctx.stopped is None, ctx.stopped


# --- B098.2 ---------------------------------------------------------------------------------


@given(
    parsers.parse(
        "a budget of {eur:d} euros at {rate:f} dollars to the euro and {usd:f} dollars spent"
    )
)
def money_spent(ctx: Ctx, eur: int, rate: float, usd: float) -> None:
    ctx.budget = LabBudget(eur=eur, usd_per_eur=rate)
    ctx.spent = SpendTotal(usd=usd)


@given(parsers.parse("a budget of {cap:d} tokens and {used:d} tokens spent"))
def tokens_spent(ctx: Ctx, cap: int, used: int) -> None:
    ctx.budget = LabBudget(tokens=cap)
    ctx.spent = SpendTotal(tokens=used)


@when(
    parsers.parse(
        "a step estimated at {usd:f} dollars is checked with a reserve of {reserve:f} dollars"
    )
)
def money_check(ctx: Ctx, usd: float, reserve: float) -> None:
    ctx.data["reserve"] = reserve
    held = StepCost(usd=reserve, tokens=0, episodes=0)
    ctx.allowed = fits(ctx.spent, StepCost(usd=usd, tokens=0, episodes=1), held, ctx.budget)


@when(parsers.parse("a step estimated at {count:d} tokens is checked with no reserve"))
def token_check(ctx: Ctx, count: int) -> None:
    none = StepCost(usd=0, tokens=0, episodes=0)
    ctx.allowed = fits(ctx.spent, StepCost(usd=0, tokens=count, episodes=1), none, ctx.budget)


@then("it may not start")
def may_not(ctx: Ctx) -> None:
    assert ctx.allowed is False


@then(parsers.parse("a step estimated at {usd:f} dollars may start"))
def may_start(ctx: Ctx, usd: float) -> None:
    reserve = StepCost(usd=ctx.data["reserve"], tokens=0, episodes=0)
    assert fits(ctx.spent, StepCost(usd=usd, tokens=0, episodes=1), reserve, ctx.budget)


# --- B098.11, B098.12 -----------------------------------------------------------------------


@given("a finished layers run in which prompt was promoted once and harness regressed")
def finished(ctx: Ctx) -> None:
    ctx.log = finished_run()


@given(parsers.parse('a finished layers run on the "{profile}" profile'))
def finished_on(ctx: Ctx, profile: str) -> None:
    ctx.log = finished_run(profile)


@given(parsers.parse('a finished layers run on the "{profile}" profile, simulated'))
def simulated(ctx: Ctx, profile: str) -> None:
    del profile
    ctx.log = finished_run("synthetic")


@when("its scorecard is folded twice")
def folded_twice(ctx: Ctx) -> None:
    for _ in range(2):
        found = lab_report(ctx.log)
        assert found is not None
        ctx.reports.append(found)


@then("the two scorecards are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.reports[0] == ctx.reports[1]


@then("prompt's gain is the paired gain of its promoted step")
def prompt_gain(ctx: Ctx) -> None:
    promoted = next(
        e.payload
        for e in ctx.log
        if isinstance(e.payload, LabStepped) and e.payload.layer == "prompt"
    )
    assert promoted.paired is not None
    line = next(line for line in ctx.reports[0].layers if line.layer == "prompt")
    assert line.gain == pytest.approx(promoted.paired.gain)
    assert line.gain == pytest.approx(0.3)


@then("the layers' spends, the baseline's and the measurement's sum to the run's spend")
def spends_add_up(ctx: Ctx) -> None:
    report = ctx.reports[0]
    baseline = next(s for s in report.steps if s.layer == "baseline").spend_usd
    measurement = report.sealed.spend_usd if report.sealed is not None else 0.0
    layers = sum(line.spend_usd for line in report.layers)
    assert layers + baseline + measurement == pytest.approx(report.spent.usd)


@when("its scorecard is printed")
def printed(ctx: Ctx) -> None:
    found = lab_report(ctx.log)
    assert found is not None
    ctx.text = render_text(found)


@then(parsers.parse('it says "{words}"'))
def says(ctx: Ctx, words: str) -> None:
    assert words in ctx.text, ctx.text


# --- B098.13, B098.14 -----------------------------------------------------------------------


@given(
    "three finished runs in which prompt gained 0.10, 0.20 and 0.0, and model stepped only "
    "in the first, gaining 0.10"
)
def three_runs(ctx: Ctx) -> None:
    template = lab_report(finished_run())
    assert template is not None
    for index, gain in enumerate((0.10, 0.20, 0.0)):
        lines = []
        for line in template.layers:
            if line.layer == "prompt":
                lines.append(line.model_copy(update={"gain": gain, "steps": 1, "spend_usd": 2.0}))
            elif line.layer == "harness":
                lines.append(line)
        first = index == 0
        model = template.layers[0].model_copy(
            update={
                "layer": "model",
                "steps": int(first),
                "gain": 0.10 if first else 0.0,
                "spend_usd": 1.0 if first else 0.0,
                "promotions": int(first),
            }
        )
        ctx.reports.append(template.model_copy(update={"layers": (model, *lines)}))


@when("the campaign is reported")
def pooled(ctx: Ctx) -> None:
    ctx.pooled = campaign_report(ctx.reports)


@then(parsers.parse("prompt's pooled gain is {gain:f} over {n:d} runs with a 95% t interval"))
def prompt_pooled(ctx: Ctx, gain: float, n: int) -> None:
    line = next(p for p in ctx.pooled.layers if p.layer == "prompt")
    assert line.runs == n
    assert line.gain_mean == pytest.approx(gain)
    assert line.gain_low is not None
    assert line.gain_high is not None
    assert line.gain_low < gain < line.gain_high


@then(parsers.parse("model's pooled gain is {gain:f} over {n:d} run with no interval"))
def model_pooled(ctx: Ctx, gain: float, n: int) -> None:
    line = next(p for p in ctx.pooled.layers if p.layer == "model")
    assert line.runs == n
    assert line.gain_mean == pytest.approx(gain)
    assert line.gain_low is None
    assert line.gain_high is None


@then(
    parsers.parse(
        "a run capped at {cap:d} dollars is admitted after {spent:d} dollars of an {total:d} "
        "dollar campaign"
    )
)
def admitted(cap: int, spent: int, total: int) -> None:
    assert campaign_admits(spent, cap, total)


@then(
    parsers.parse(
        "a run capped at {cap:d} dollars is not admitted after {spent:d} dollars of an "
        "{total:d} dollar campaign"
    )
)
def not_admitted(cap: int, spent: int, total: int) -> None:
    assert not campaign_admits(spent, cap, total)


# --- B098.4 ---------------------------------------------------------------------------------


@given("a run that is not an experiment's")
def plain_run(ctx: Ctx) -> None:
    ctx.log = add((), run_started())


@when("a layer experiment's plan is appended to it")
def plan_appended(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, planned())
    ctx.problem_codes = tuple(p.code for p in check(ctx.log))


@then(parsers.parse('the log is refused with "{code}"'))
def refused_code(ctx: Ctx, code: str) -> None:
    assert code in ctx.problem_codes, ctx.problem_codes


def test_panel_items_are_fixed_by_the_seed() -> None:
    """The panel is a seeded draw (note 098): the same seed draws the same items."""
    from habitat_core.lab import PanelSpec, panel_items

    tasks = {"retail": tuple(str(i) for i in range(15))}
    first = panel_items(tasks, PanelSpec(tasks=6, repeats=2), ("retail",), 4)
    assert first == panel_items(tasks, PanelSpec(tasks=6, repeats=2), ("retail",), 4)
    assert len(first) == 12
    assert len({(i.department, i.task_id) for i in first}) == 6
    assert ITEMS[0].department == "retail"


def test_spec_examples_load() -> None:
    """The reference workspace's layers specs load (note 098)."""
    import yaml

    from habitat_core.model_arms import Resolved, resolve_choices
    from habitat_core.workspace import ModelsManifest

    from .workspaces import REFERENCE

    found = sorted((REFERENCE / "constitution" / "experiments").glob("layers-*.yaml"))
    assert found, "no layers spec in the reference workspace"
    models = ModelsManifest.model_validate(yaml.safe_load((REFERENCE / "models.yaml").read_text()))
    for path in found:
        resolved = resolve_choices(yaml.safe_load(path.read_text()), models, None, path.name)
        assert isinstance(resolved, Resolved), resolved
        loaded = load_lab_spec(resolved.data, path.name)
        assert isinstance(loaded, LabSpec), loaded


def test_a_lab_job_runs_one_seed_in_its_quarantined_run() -> None:
    """Design note 098: a `lab` job is `habitat experiment <name> --seed S`, claims the model
    backends and holds the seed's run; inside a campaign it names the campaign."""
    from habitat_core.jobs import LabJob, argv, make_job

    from .workspaces import reference_workspace

    workspace = reference_workspace()
    job = make_job(
        LabJob(experiment="layers-retail", seed=2, campaign="campaign-week-42"),
        workspace=workspace,
        workspace_path="/workspace",
        profile="fast",
        direct=False,
        salt="test",
    )
    assert job.run == "exp-layers-retail-layers-s2"
    assert job.claims
    assert argv(job) == (
        "experiment", "layers-retail", "--workspace", "/workspace", "--profile", "fast",
        "--seed", "2", "--campaign", "campaign-week-42",
    )  # fmt: skip
