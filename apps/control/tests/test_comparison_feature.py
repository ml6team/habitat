"""Step definitions for features/comparison.feature (design note 105). Offline: the reference
workspace; the synthetic world for B105.2, B105.4, B105.5 and B105.14; for B105.6 the stack
executor on control's fake services, with a baseline condition measured on them and layer
optimisers that freeze their candidates at once. No model is called.

The helpers at the top (`StackComparisonCase` and its pieces) also serve the comparison
scenarios of features/baseline.feature (B119.10, B119.16)."""

import dataclasses
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.comparison import (
    ComparisonLayer,
    calibrate,
    comparison_run_name,
    fold_comparison,
)
from habitat_core.episodes import Outcome
from habitat_core.events import (
    Actor,
    CandidateFrozen,
    ComparisonClaimed,
    ComparisonRegistered,
    ConditionItemRecorded,
    EpisodeStarted,
    ExperimentStarted,
    FrontierBatchPlayed,
    HandOverRecorded,
    Log,
    RunStarted,
)
from habitat_core.model_arms import resolve_choices
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.artefacts import get_context, put_context
from habitat_control.shell.baselines import adopt, baselines_log, measure_condition
from habitat_control.shell.comparison import (
    ComparisonRefusedError,
    ComparisonResult,
    ComparisonWorld,
    Executor,
    LayerRequest,
    LayerResult,
    LoadedComparison,
    Play,
    Played,
    Resolved,
    StackComparison,
    SyntheticComparison,
    load_comparison,
    run_comparison,
    spec_path,
)
from habitat_control.shell.runner import Settings, artefact_store, event_store

from .fake_services import (
    REGISTRY,
    TEST_SPECS,
    FakeServices,
    copy_reference,
    reference_models,
    settings_for,
)

scenarios("comparison.feature")

DRY_RUN = "comparison-dry-run"
SEED = 0
PERSON = Actor(kind="human", id="tester")
STUB = {"FAKE_LLM_BASE_URL": "http://stub:8080"}
EPSILON = 1e-9


class RunInterruptedError(Exception):
    """The test's own interruption of a run, as a crash or a stopped job would be."""


# --- Shared: a stack comparison on the fakes (also used by baseline.feature) ----------------


def everyone_passes(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return "pass", False


class LockedFakes(FakeServices):
    """The fakes, one request at a time: on a paced profile episodes run in parallel, and the
    fakes name sessions by counting them."""

    def __init__(self) -> None:
        super().__init__(behaviour=everyone_passes)
        self.lock = threading.Lock()

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            return super().handle(request)


def write_lineage(
    root: Path, *, size: int, block: int, customers: dict[str, Any] | None = None
) -> None:
    """Retail's lineage with a held-out draw of `size` tasks from its evaluation split in
    blocks of `block`, and no selection part, so a scenario plays few items; `customers`
    measures it on a simulator pool (note 122 §2)."""
    path = root / "constitution" / "baseline-conditions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["baselines"] = {
        "retail": {
            "department": "retail",
            "agent": "gus",
            "selection": False,
            "held_out": {"split": "evaluation"},
            "draw": {"seed": 7, "size": size, "block": block},
            **({"customers": customers} if customers is not None else {}),
        }
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def write_calibration(root: Path, name: str, *, block: int, cap: int, candidates: int) -> None:
    """A threshold calibrated for the design on a few null worlds: enough for plumbing."""
    found = calibrate(
        block=block, cap=cap, futility=0.1, candidates=candidates, discordance=0.28,
        worlds=200, seed=1,
    )  # fmt: skip
    path = root / "constitution" / f"{name}.yaml"
    path.write_text(yaml.safe_dump(found.model_dump(mode="json"), sort_keys=False))


def write_spec(
    root: Path,
    name: str,
    *,
    layers: Sequence[ComparisonLayer],
    block: int,
    cap: int,
    calibration: str,
    profile: str = "stub",
    customers: dict[str, Any] | None = None,
) -> None:
    # Design note 123: the model layer names the stub's models and reasoning levels.
    choice = {
        "baseline": {"model": "stub-agent", "reasoning": "medium"},
        "models": {"stub-agent": ["low", "high"], "stub-agent-flash": ["low", "medium"]},
    }
    budgets = {
        "model": {"eur": 0.5, "roles": ["resolve"], "batch": 3, **choice},
        "prompt": {"eur": 0.5, "minibatch": 2, "validation_limit": 1},
        "harness": {"eur": 0.5, "minibatch": 2, "validation_limit": 1},
    }
    spec = {
        "version": 0,
        "kind": "comparison",
        "profile": profile,
        "calibration": calibration,
        "agent": "gus",
        "department": "retail",
        "baseline": "retail",
        "held_out": {"split": "evaluation"},
        "budget": {"eur": 3.0, "evaluation_eur": 1.5, "reserve_eur": 0.3, "usd_per_eur": 1.1},
        "layers": {layer: budgets[layer] for layer in layers},
        "statistics": {"alpha": 0.05, "margin": 0.1, "futility": 0.1, "block": block, "cap": cap},
        **({"customers": customers} if customers is not None else {}),
    }
    path = root / "constitution" / "experiments" / f"{name}.yaml"
    path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")


def loaded_spec(settings: Settings, name: str, *, simulate: bool = False) -> LoadedComparison:
    found = load_comparison(
        spec_path(settings, name), name, models=settings.workspace.models,
        profile=None if simulate else settings.profile,
    )  # fmt: skip
    assert isinstance(found, LoadedComparison), found
    return found


Optimiser = Callable[[LayerRequest], LayerResult]


def frozen_option(option: str) -> Optimiser:
    """A model layer that freezes `option` for the resolve module at once."""

    def optimise(request: LayerRequest) -> LayerResult:
        choice = {"resolve": option}
        return LayerResult(candidate=request.start.model_copy(update={"options": choice}))

    return optimise


def frozen_context(settings: Settings, line: str) -> Optimiser:
    """A prompt layer that freezes the baseline's context with one more line for resolve."""

    def optimise(request: LayerRequest) -> LayerResult:
        store = artefact_store(settings)
        start = get_context(store, request.start.context)
        instructions = dict(start.instructions)
        instructions["resolve"] = f"{instructions.get('resolve', '')}\n{line}".strip()
        changed = start.model_copy(update={"instructions": instructions})
        return LayerResult(
            candidate=request.start.model_copy(update={"context": put_context(store, changed)})
        )

    return optimise


@dataclass
class StackComparisonCase:
    """One stack on the fakes, on the stub profile: the reference workspace, its data, a
    lineage of `size` held-out tasks, version 1 adopted and its condition measured."""

    tmp: Path
    fakes: LockedFakes = field(default_factory=LockedFakes)

    def __post_init__(self) -> None:
        self.root = copy_reference(self.tmp)
        self.data = self.tmp / "runs"
        base = settings_for(self.root, self.data)
        self.settings: Settings = dataclasses.replace(base, profile="stub", environ=STUB)

    def measured(self, *, size: int, block: int, customers: dict[str, Any] | None = None) -> None:
        write_lineage(self.root, size=size, block=block, customers=customers)
        self.adopt()
        found = measure_condition(
            self.settings, REGISTRY, "retail", budget_eur=5.0, client=self.fakes.client,
            sleep=lambda _: None,
        )  # fmt: skip
        assert found.coverage.covered

    def adopt(self) -> None:
        adopt(self.settings, REGISTRY, "retail", "new_scan", actor=PERSON, client=self.fakes.client)

    def executor(
        self, loaded: LoadedComparison, optimisers: Mapping[ComparisonLayer, Optimiser]
    ) -> StackComparison:
        return StackComparison.open(
            self.settings, REGISTRY, loaded, SEED, optimisers=optimisers,
            client=self.fakes.client,
        )  # fmt: skip

    def run(self, name: str, optimisers: Mapping[ComparisonLayer, Optimiser]) -> ComparisonResult:
        loaded = loaded_spec(self.settings, name)
        return run_comparison(self.settings, loaded, SEED, self.executor(loaded, optimisers))

    def log(self, run: str) -> Log:
        return event_store(self.settings, run).read()

    def items(self) -> list[ConditionItemRecorded]:
        return [
            e.payload
            for e in baselines_log(self.settings)
            if isinstance(e.payload, ConditionItemRecorded)
        ]


# --- The synthetic world, watched -------------------------------------------------------------


class Spy:
    """An executor that records what the runner asks of it, and whether the run's log held
    the registration at each ask; it can interrupt the run at an ask, as a crash would."""

    def __init__(self, inner: Executor, settings: Settings, interrupt_at: int | None) -> None:
        self.inner = inner
        self.run_id = inner.run_id
        self.meter = inner.meter
        self.synthetic = inner.synthetic
        self.settings = settings
        self.interrupt_at = interrupt_at
        self.requests: list[LayerRequest] = []
        self.results: dict[str, LayerResult] = {}
        self.plays: list[Play] = []
        self.registered: list[bool] = []
        self.resolved: Resolved | None = None

    def _ask(self) -> None:
        log = event_store(self.settings, self.run_id).read()
        self.registered.append(any(isinstance(e.payload, ComparisonRegistered) for e in log))

    def resolve(self, version: int | None) -> Resolved:
        self.resolved = self.inner.resolve(version)
        return self.resolved

    def baselines(self) -> Any:
        return self.inner.baselines()

    def start(self, resolved: Resolved) -> None:
        self._ask()
        self.inner.start(resolved)

    def optimise(self, request: LayerRequest) -> LayerResult:
        self._ask()
        if self.interrupt_at is not None and len(self.requests) == self.interrupt_at:
            raise RunInterruptedError(f"interrupted before the {request.layer} layer")
        self.requests.append(request)
        found = self.inner.optimise(request)
        self.results[request.layer] = found
        return found

    def play(self, plays: Sequence[Play]) -> Played:
        self._ask()
        self.plays.extend(plays)
        return self.inner.play(plays)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.settings: Settings = settings_for(self.root, self.data)
        self.world = ComparisonWorld()
        self.name = DRY_RUN
        self.spy: Spy | None = None
        self.result: ComparisonResult | None = None
        self.refusal = ""
        self.length = 0
        self.asks = 0
        self.stack: StackComparisonCase | None = None

    def loaded(self) -> LoadedComparison:
        return loaded_spec(self.settings, self.name, simulate=True)

    def run(self, interrupt_at: int | None = None) -> ComparisonResult:
        loaded = self.loaded()
        inner = SyntheticComparison.open(self.settings, loaded, SEED, world=self.world)
        self.spy = Spy(inner, self.settings, interrupt_at)
        self.result = run_comparison(self.settings, loaded, SEED, self.spy)
        return self.result

    def run_id(self) -> str:
        return comparison_run_name(self.name, SEED, simulated=True)

    def log(self) -> Log:
        return event_store(self.settings, self.run_id()).read()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def payloads[T](log: Log, kind: type[T]) -> list[T]:
    return [e.payload for e in log if isinstance(e.payload, kind)]


def frozen(log: Log) -> dict[str, CandidateFrozen]:
    return {f.layer: f for f in payloads(log, CandidateFrozen)}


# --- B105.2: nothing plays before the registration; a changed registration refuses ---------


@given("a comparison spec on the synthetic world")
def synthetic_spec(ctx: Ctx) -> None:
    ctx.name = DRY_RUN


@when("the run starts")
def run_starts(ctx: Ctx) -> None:
    ctx.run()


@then("the run's first lab event is the registration")
def first_is_registration(ctx: Ctx) -> None:
    log = ctx.log()
    assert isinstance(log[0].payload, RunStarted)
    # The run is an experiment's quarantined arm (note 025), then registered: no lab event
    # comes before the registration.
    assert isinstance(log[1].payload, ExperimentStarted)
    assert isinstance(log[2].payload, ComparisonRegistered), log[2].payload.type


@then("no episode precedes it")
def nothing_before(ctx: Ctx) -> None:
    spy = ctx.spy
    assert spy is not None
    # The synthetic world plays its episodes when asked: every ask found the run registered.
    assert spy.requests
    assert spy.plays
    assert spy.registered
    assert all(spy.registered)
    log = ctx.log()
    first = next(e.seq for e in log if isinstance(e.payload, ComparisonRegistered))
    before = [e.payload.type for e in log[:first]]
    assert before == ["RunStarted", "ExperimentStarted"]


@given("a comparison run registered and interrupted after its first layer")
def interrupted_run(ctx: Ctx) -> None:
    ctx.name = DRY_RUN
    with pytest.raises(RunInterruptedError):
        ctx.run(interrupt_at=1)
    log = ctx.log()
    assert len(payloads(log, ComparisonRegistered)) == 1
    assert list(frozen(log)) == ["model"]


@given("its spec's evaluation cap changed since")
def evaluation_changed(ctx: Ctx) -> None:
    path = spec_path(ctx.settings, ctx.name)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["budget"]["evaluation_eur"] == 1.5
    data["budget"]["evaluation_eur"] = 1.2
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@when("the run is started again")
def started_again(ctx: Ctx) -> None:
    ctx.length = len(ctx.log())
    with pytest.raises(ComparisonRefusedError) as raised:
        ctx.run()
    ctx.refusal = str(raised.value)


@then("it refuses naming the changed registration and asks for a new run")
def refuses_changed(ctx: Ctx) -> None:
    assert "budget.evaluation_eur" in ctx.refusal, ctx.refusal
    assert "registration" in ctx.refusal
    assert "new run" in ctx.refusal


@then("no episode is played")
def nothing_played(ctx: Ctx) -> None:
    spy = ctx.spy
    assert spy is not None
    assert spy.requests == []
    assert spy.plays == []
    assert len(ctx.log()) == ctx.length


# --- B105.4: every layer from the baseline, within its budget --------------------------------


@given("a comparison spec over the model and prompt layers on the synthetic world")
def model_and_prompt(ctx: Ctx) -> None:
    ctx.name = DRY_RUN
    spec = ctx.loaded().spec
    assert spec.layers.chosen() == ("model", "prompt")


@when("the run optimises its layers")
def optimises(ctx: Ctx) -> None:
    ctx.run()


@then("the prompt layer's round started from the baseline's context and model choice")
def prompt_from_baseline(ctx: Ctx) -> None:
    spy = ctx.spy
    assert spy is not None
    assert spy.resolved is not None
    baseline = spy.resolved.configuration
    assert [r.layer for r in spy.requests] == ["model", "prompt"]
    model, prompt = spy.requests
    assert model.start == baseline
    assert prompt.start == baseline
    found = frozen(ctx.log())
    model_candidate = found["model"].candidate
    prompt_candidate = found["prompt"].candidate
    assert model_candidate is not None
    assert prompt_candidate is not None
    # The model layer froze a model choice before the prompt round; the round never saw it.
    assert model_candidate.options
    assert prompt_candidate.option == baseline.option is None
    assert prompt_candidate.harness == baseline.harness
    assert prompt_candidate.context != baseline.context


@then("each layer's spend on the meter stayed within its budget")
def within_budget(ctx: Ctx) -> None:
    spy = ctx.spy
    assert spy is not None
    spec = ctx.loaded().spec
    rate = spec.budget.usd_per_eur
    budgets = {"model": spec.layers.model, "prompt": spec.layers.prompt}
    for layer, found in frozen(ctx.log()).items():
        layer_spec = budgets[layer]
        assert layer_spec is not None
        assert 0 < found.spend.usd <= layer_spec.eur * rate + EPSILON, (layer, found.spend)
        assert set(found.spend.by_purpose) == {"discovery"}
    # The prompt round would have played on: its layer's cap stopped it.
    assert "layer" in spy.results["prompt"].note, spy.results["prompt"].note


# --- B105.5: a layer that proposed nothing ----------------------------------------------------


@given("a prompt round that proposes nothing")
def silent_prompt(ctx: Ctx) -> None:
    ctx.world = ctx.world.model_copy(update={"silent": ("prompt",)})


@when("the run finishes")
def run_finishes(ctx: Ctx) -> None:
    ctx.run()


@then('the prompt layer records "none" with its spend')
def prompt_none(ctx: Ctx) -> None:
    found = frozen(ctx.log())["prompt"]
    assert found.candidate is None
    assert found.spend.usd > 0
    assert "nothing" in found.note


@then("its gain in the report is zero at that spend")
def zero_gain(ctx: Ctx) -> None:
    assert ctx.result is not None
    log = ctx.log()
    found = frozen(log)["prompt"]
    (claimed,) = payloads(log, ComparisonClaimed)
    (prompt,) = [c for c in claimed.claims if c.layer == "prompt"]
    assert (prompt.kind, prompt.gain, prompt.tasks) == ("none", 0.0, 0)
    rate = ctx.loaded().spec.budget.usd_per_eur
    line = next(line for line in ctx.result.report.splitlines() if "prompt: none" in line)
    assert f"zero gain at €{found.spend.usd / rate:.4f}" in line, line


# --- B105.6: a block on the stack, paired with the condition's first episode -----------------


@given("a comparison run in phase 3 with two running candidates and a block of 10 tasks")
def stack_phase_3(ctx: Ctx) -> None:
    case = StackComparisonCase(ctx.tmp / "stack")
    case.measured(size=10, block=10)
    write_calibration(case.root, "comparison-check", block=10, cap=10, candidates=2)
    write_spec(
        case.root, "comparison-check", layers=("model", "prompt"), block=10, cap=10,
        calibration="comparison-check",
    )  # fmt: skip
    ctx.stack = case
    ctx.name = "comparison-check"


@when("the block is played")
def block_played(ctx: Ctx) -> None:
    case = ctx.stack
    assert case is not None
    try:
        ctx.result = case.run(
            ctx.name,
            {
                "model": frozen_option("lite-low"),
                "prompt": frozen_context(case.settings, "Check the order twice."),
            },
        )
    except ComparisonRefusedError as error:
        ctx.refusal = str(error)


def stack_log(ctx: Ctx) -> Log:
    assert ctx.stack is not None
    return ctx.stack.log(comparison_run_name(ctx.name, SEED))


@then(parsers.parse("each candidate played each of the {count:d} tasks once"))
def each_task_once(ctx: Ctx, count: int) -> None:
    log = stack_log(ctx)
    state = fold_comparison(log)
    registration = state.registration
    assert registration is not None
    (block,) = state.blocks
    assert block.block == registration.draw.order[0]
    tasks = registration.draw.blocks[block.block]
    assert len(tasks) == count
    starts = {s.episode_id: s for s in payloads(log, EpisodeStarted)}
    candidates = {layer: f.candidate for layer, f in frozen(log).items()}
    for layer in ("model", "prompt"):
        mine = [p for p in block.pairs if p.layer == layer]
        assert sorted(p.task_id for p in mine) == sorted(tasks)
        assert len({p.candidate_episode for p in mine}) == count
        candidate = candidates[layer]
        assert candidate is not None
        for pair in mine:
            started = starts[pair.candidate_episode]
            assert (started.task_id, started.split) == (pair.task_id, "evaluation")
            assert started.model_options == candidate.options
            assert started.context == candidate.context
    # Nothing but the block and the sentinel's replays was played in phase 3.
    assert not payloads(log, FrontierBatchPlayed)


@then("each pair names the baseline condition's episode of repeat 0 on that task")
def paired_with_repeat_0(ctx: Ctx) -> None:
    assert ctx.stack is not None
    state = fold_comparison(stack_log(ctx))
    registration = state.registration
    assert registration is not None
    items = [i for i in ctx.stack.items() if i.condition == registration.baseline.condition]
    first = {i.task_id: i for i in items if i.repeat == 0}
    (block,) = state.blocks
    assert block.pairs
    for pair in block.pairs:
        item = first[pair.task_id]
        assert pair.condition_episode == item.episode_id
        assert pair.condition_passed == (item.outcome == "pass")


# --- B105.14: the dry run on the synthetic world ---------------------------------------------


@given(
    parsers.parse(
        'the comparison spec "{name}" on the synthetic world with a measured baseline condition'
    )
)
def dry_run_spec(ctx: Ctx, name: str) -> None:
    ctx.name = name


@then(
    "its log holds the registration, two frozen candidates, the blocks and the claims or estimates"
)
def log_holds(ctx: Ctx) -> None:
    log = ctx.log()
    assert len(payloads(log, ComparisonRegistered)) == 1
    found = frozen(log)
    assert list(found) == ["model", "prompt"]
    assert all(f.candidate is not None for f in found.values())
    state = fold_comparison(log)
    assert state.blocks, "phase 3 played no block"
    (claimed,) = payloads(log, ComparisonClaimed)
    assert [c.layer for c in claimed.claims] == ["model", "prompt"]
    for claim in claimed.claims:
        assert claim.kind in ("gain", "as_good_cheaper", "none")
        assert claim.tasks > 0
        assert claim.gain is not None
        assert claim.low is not None
        assert claim.high is not None
    assert len(payloads(log, HandOverRecorded)) == 1


@then(
    "its report names the baseline version, the split lock's and the draw's digests, each "
    "layer's spend by purpose and the utility of each candidate"
)
def report_names(ctx: Ctx) -> None:
    assert ctx.result is not None
    report = ctx.result.report
    state = fold_comparison(ctx.log())
    registration = state.registration
    assert registration is not None
    assert f"version {registration.baseline.version}" in report
    assert registration.baseline.content_id in report
    assert registration.split_lock in report
    assert registration.draw.digest in report
    for layer in ("model", "prompt"):
        line = next(line for line in report.splitlines() if line.startswith(f"- {layer}:"))
        assert "discovery €" in line, line
    (claimed,) = payloads(ctx.log(), ComparisonClaimed)
    for claim in claimed.claims:
        assert claim.utility, claim
        assert f"U €{claim.utility['registered']:.3f}" in report
    assert "fast" in report  # only `fast` runs may reach the post
    path = ctx.data / ctx.run_id() / "comparison" / "report.md"
    assert path.read_text(encoding="utf-8").strip() == report.strip()


def test_the_reference_dry_run_loads() -> None:
    """The dry run's spec (B105.14) loads, with its own calibration's design."""
    from habitat_core.comparison import load_comparison_spec

    root = TEST_SPECS / "constitution"
    data = yaml.safe_load((root / "experiments" / f"{DRY_RUN}.yaml").read_text())
    resolved = resolve_choices(data, reference_models(), "fast", f"experiments/{DRY_RUN}.yaml")
    assert not isinstance(resolved, tuple), resolved
    spec = load_comparison_spec(resolved.data, f"experiments/{DRY_RUN}.yaml")
    assert not isinstance(spec, tuple), spec
    assert spec.layers.chosen() == ("model", "prompt")
    assert spec.layers.model is not None
    assert spec.layers.model.options == ("lite-low", "lite-high", "flash-low", "flash-medium")
    assert (spec.statistics.block, spec.statistics.cap, spec.calibration) == (5, 10, DRY_RUN)


# --- `--plan`, the command line, job submission and the factorial ---------------------------


def test_the_dry_run_plans_against_the_reference_workspace_and_records_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without an adopted version the plan names the first adoption and the condition it will
    need, with its estimated cost at the lineage's prior; nothing is created (B119.2)."""
    from habitat_control.lab_cli import run_comparison as cli_comparison

    ctx = Ctx(tmp_path)
    cli_comparison(
        dataclasses.replace(ctx.settings, profile="fast"), DRY_RUN, seed=None,
        report_only=False, plan_only=True, simulate=False, factorial=False,
    )  # fmt: skip
    out = capsys.readouterr().out
    assert "no version adopted yet" in out
    assert "habitat baseline adopt retail --reason new_scan" in out
    # Retail's 15 selection and 15 evaluation tasks, two repeats each, at $0.10.
    assert "30 tasks, 60 episodes, estimated $6.00" in out
    assert "graduation at P(better) >= 0.964844" in out
    assert "Nothing was played or recorded." in out
    assert not ctx.data.exists()


def test_the_plan_of_an_unmeasured_version_names_its_shortfall(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from habitat_control.lab_cli import run_comparison as cli_comparison

    case = StackComparisonCase(tmp_path)
    write_lineage(case.root, size=10, block=5)
    case.adopt()
    write_spec(
        case.root, "comparison-short", layers=("model", "prompt"), block=5, cap=10,
        calibration="comparison-check",
    )  # fmt: skip
    write_calibration(case.root, "comparison-check", block=5, cap=10, candidates=2)
    before = len(baselines_log(case.settings))
    cli_comparison(
        case.settings, "comparison-short", seed=None, report_only=False, plan_only=True,
        simulate=False, factorial=False,
    )  # fmt: skip
    out = capsys.readouterr().out
    assert "a run registers on version 1" in out
    assert "Condition: short; 10 tasks, 20 episodes missing, estimated $2.00" in out
    assert "habitat baseline measure retail --budget EUR" in out
    assert len(baselines_log(case.settings)) == before
    assert case.fakes.rollouts == []
    assert not (case.data / comparison_run_name("comparison-short", SEED)).exists()


def test_the_command_line_simulates_the_dry_run_and_reports_it_from_its_log(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    arguments = ["experiment", DRY_RUN, "--workspace", str(ctx.root), "--simulate"]
    ran = CliRunner().invoke(cli.app, arguments)
    assert ran.exit_code == 0, ran.output
    assert "Synthetic world: never for the post." in ran.output
    reported = CliRunner().invoke(cli.app, [*arguments, "--report"])
    assert reported.exit_code == 0, reported.output
    assert "## Held-out blocks and claims" in reported.output
    assert "Fingerprint: not compared again for this report" in reported.output
    # The run is finished: started again, it plays nothing more.
    length = len(ctx.log())
    again = CliRunner().invoke(cli.app, arguments)
    assert again.exit_code == 0, again.output
    assert len(ctx.log()) == length


def test_a_comparison_is_submitted_as_a_lab_job_of_its_seed(
    ctx: Ctx, monkeypatch: pytest.MonkeyPatch
) -> None:
    from habitat_core.jobs import JobSubmitted, LabJob, argv
    from typer.testing import CliRunner

    from habitat_control import cli
    from habitat_control.shell.jobstore import job_store

    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    for name in (DRY_RUN, "frontier-retail"):
        ran = CliRunner().invoke(
            cli.app,
            [
                "jobs",
                "submit",
                "experiment",
                name,
                "--workspace",
                str(ctx.root),
                "--profile",
                "fast",
            ],
        )
        assert ran.exit_code == 0, ran.output
    jobs = [
        e.payload.job for e in job_store(ctx.data).read() if isinstance(e.payload, JobSubmitted)
    ]
    assert [(j.spec.kind, getattr(j.spec, "experiment", None)) for j in jobs] == [
        ("lab", DRY_RUN),
        ("lab", "frontier-retail"),
    ]
    assert isinstance(jobs[0].spec, LabJob)
    command = argv(jobs[0])
    assert command[:2] == ("experiment", DRY_RUN)
    assert command[-2:] == ("--seed", "0")


def test_the_factorial_composes_the_frozen_candidates_on_fresh_blocks(ctx: Ctx) -> None:
    """Note 105 §6 on the synthetic world: 2^2 cells play the fresh blocks after phase 3 in one
    window; the report gives main effects and Shapley values that sum to the full gain."""
    from habitat_core.comparison import cell_label, factorial_result

    loaded = ctx.loaded()
    inner = SyntheticComparison.open(ctx.settings, loaded, SEED, world=ctx.world)
    result = run_comparison(ctx.settings, loaded, SEED, inner, factorial=True)
    state = fold_comparison(ctx.log())
    assert state.cells, "the factorial played no block"
    assert not {b.block for b in state.cells} & {b.block for b in state.blocks}
    labels = {p.layer for b in state.cells for p in b.pairs}
    assert labels == {cell_label(c) for c in ((), ("model",), ("prompt",), ("model", "prompt"))}
    for block in state.cells:
        tasks = {p.task_id for p in block.pairs}
        for label in labels:
            assert sorted(p.task_id for p in block.pairs if p.layer == label) == sorted(tasks)
    found = factorial_result(state)
    assert found is not None
    full = found.cells[cell_label(("model", "prompt"))][0] - found.cells[cell_label(())][0]
    assert sum(found.shapley.values()) == pytest.approx(full)
    assert "## Factorial" in result.report
    assert "Shapley values" in result.report


def test_the_stack_optimises_with_the_frontier_and_a_round_from_the_frozen_baseline(
    tmp_path: Path,
) -> None:
    """B105.4 over the services: the model layer is the frontier's own search in the run's log
    under the layer's budget, and the prompt round (a scripted learner on the job API) starts
    from the version's context on the profile's routes, though the model layer froze an
    option first."""
    from habitat_core.events import FrontierChosen
    from habitat_core.learning import ContextRequest, ContextResult, ProposedContext

    from habitat_control.shell.comparison import Learners

    case = StackComparisonCase(tmp_path)
    case.measured(size=5, block=5)
    write_calibration(case.root, "comparison-check", block=5, cap=5, candidates=2)
    write_spec(
        case.root, "comparison-stack", layers=("model", "prompt"), block=5, cap=5,
        calibration="comparison-check",
    )  # fmt: skip
    requests: list[ContextRequest] = []
    better = "Check the order number before acting."

    def learner(request: ContextRequest, token: str) -> ContextResult:
        requests.append(request)
        headers = {"authorization": f"Bearer {token}"}
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for task in ("1", "2"):
                body = {
                    "department": "retail",
                    "task_id": task,
                    "context": request.active.model_dump(mode="json"),
                }
                answer = http.post("/jobs/episodes", json=body, headers=headers)
                assert answer.status_code == 200, answer.text
        return ContextResult(
            candidates=(
                ProposedContext(instructions=dict(request.active.instructions), parents=()),
                ProposedContext(
                    instructions={**request.active.instructions, "resolve": better},
                    parents=(0,),
                ),
            ),
            best=1,
            episodes=2,
        )

    def unused(round_id: str) -> Any:
        raise AssertionError(f"no harness round in this spec ({round_id})")

    loaded = loaded_spec(case.settings, "comparison-stack")
    executor = StackComparison.open(
        case.settings, REGISTRY, loaded, SEED, client=case.fakes.client,
        learners=Learners(context=lambda _: learner, harness=unused),
    )  # fmt: skip
    run_comparison(case.settings, loaded, SEED, executor)
    run = comparison_run_name("comparison-stack", SEED)
    log = case.log(run)
    state = fold_comparison(log)
    registration = state.registration
    assert registration is not None
    assert payloads(log, FrontierBatchPlayed), "the model layer ran the frontier's search"
    assert [c.role for c in payloads(log, FrontierChosen)] == ["resolve"]
    found = frozen(log)
    spec = loaded.spec
    for layer, eur in (("model", 0.5), ("prompt", 0.5)):
        assert found[layer].spend.usd <= eur * spec.budget.usd_per_eur + EPSILON
    (request,) = requests
    start = get_context(artefact_store(case.settings), registration.start.context)
    assert request.active == start
    prompt = found["prompt"].candidate
    assert prompt is not None
    assert prompt.option is None
    assert (
        get_context(artefact_store(case.settings), prompt.context).instructions["resolve"] == better
    )
    round_starts = [s for s in payloads(log, EpisodeStarted) if s.round == "cmp-s0-prompt"]
    assert len(round_starts) == 2
    assert all(
        not s.model_options and s.context == registration.start.context for s in round_starts
    )


# --- Note 122 §2: a crossed comparison on the stack --------------------------------------------


def crossed_case(ctx: Ctx, a: str, b: str, *, spec_pool: bool) -> None:
    pool = {"pool": [a, b], "mode": "crossed"}
    case = StackComparisonCase(ctx.tmp / "stack")
    case.measured(size=10, block=10, customers=pool)
    write_calibration(case.root, "comparison-check", block=10, cap=10, candidates=2)
    write_spec(
        case.root, "comparison-check", layers=("model", "prompt"), block=10, cap=10,
        calibration="comparison-check", customers=pool if spec_pool else None,
    )  # fmt: skip
    ctx.stack = case
    ctx.name = "comparison-check"


@given(
    parsers.parse(
        "a comparison run in phase 3 with two running candidates and a block of 10 tasks, on "
        'the crossed pool "{a}" and "{b}"'
    )
)
def crossed_phase_3(ctx: Ctx, a: str, b: str) -> None:
    crossed_case(ctx, a, b, spec_pool=True)


@given(
    parsers.parse(
        'a condition measured on the crossed pool "{a}" and "{b}" and a comparison spec '
        "without a pool"
    )
)
def lineage_pool_only(ctx: Ctx, a: str, b: str) -> None:
    crossed_case(ctx, a, b, spec_pool=False)


def condition_starts(ctx: Ctx) -> dict[str, EpisodeStarted]:
    assert ctx.stack is not None
    log = ctx.stack.log("baseline-retail-v1")
    return {s.episode_id or "": s for s in payloads(log, EpisodeStarted)}


@then(parsers.parse('the condition played repeat 0 of every task on "{a}" and repeat 1 on "{b}"'))
def condition_on_members(ctx: Ctx, a: str, b: str) -> None:
    assert ctx.stack is not None
    starts = condition_starts(ctx)
    items = ctx.stack.items()
    held_out = [i for i in items if i.part == "held_out"]
    assert {i.repeat for i in held_out} == {0, 1}
    for item in held_out:
        assert starts[item.episode_id].customer_member == (a if item.repeat == 0 else b)


@then("each pair names the condition's episode of the repeat on its task's drawn member")
def paired_on_member(ctx: Ctx) -> None:
    assert ctx.stack is not None
    state = fold_comparison(stack_log(ctx))
    registration = state.registration
    assert registration is not None
    pool = registration.customers.pool
    items = {(i.task_id, i.repeat): i for i in ctx.stack.items()}
    (block,) = state.blocks
    assert {p.member for p in block.pairs} == set(pool)
    for pair in block.pairs:
        assert pair.member == registration.members[pair.task_id]
        item = items[(pair.task_id, pool.index(pair.member or ""))]
        assert pair.condition_episode == item.episode_id
        assert pair.condition_passed == (item.outcome == "pass")


@then("each candidate played its task on that member with that repeat's seed")
def candidate_on_member(ctx: Ctx) -> None:
    log = stack_log(ctx)
    state = fold_comparison(log)
    registration = state.registration
    assert registration is not None
    starts = {s.episode_id: s for s in payloads(log, EpisodeStarted)}
    (block,) = state.blocks
    for pair in block.pairs:
        started = starts[pair.candidate_episode]
        assert started.customer_member == pair.member
        assert started.seed == registration.customers.pool.index(pair.member or "")


@then("the report gives each claim's effect per simulator")
def report_per_simulator(ctx: Ctx) -> None:
    assert ctx.result is not None
    text = ctx.result.report
    assert "per simulator alpha" in text, text


@then(parsers.parse('the comparison is refused naming "{name}"'))
def comparison_refused(ctx: Ctx, name: str) -> None:
    assert name in ctx.refusal, ctx.refusal


@then("no comparison episode was played")
def no_comparison_episode(ctx: Ctx) -> None:
    assert not payloads(stack_log(ctx), EpisodeStarted)
