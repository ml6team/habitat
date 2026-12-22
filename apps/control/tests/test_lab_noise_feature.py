"""Step definitions for features/lab_noise.feature (design note 137). Offline: the synthetic
world, through the command line's runner."""

import dataclasses
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from habitat_core.environment import EnvVariant
from habitat_core.events import Actor, LabPlanned, LabStepped, Log, Payload
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import (
    PROMOTED,
    LabSpec,
    config_key,
    curtail_order,
    discordant,
    lab_state,
)
from habitat_core.lab_learning import move_weight
from habitat_core.lab_types import LabConfig
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld
from habitat_core.learning import LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import run_layers
from habitat_control.shell.improve import weighted
from habitat_control.shell.lab import (
    CONFIRM,
    LabRunner,
    LoadedLab,
    Played,
    SyntheticExecutor,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.pacing import episode_claim
from habitat_control.shell.runner import ensure_run

from .fake_services import REGISTRY, copy_reference, settings_for

scenarios("lab_noise.feature")

ADOPTED = (*PROMOTED, "eligible")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.name = ""
        self.seeds: tuple[int, ...] = (0,)
        self.direct = False
        self.losing = False

    def log(self, seed: int) -> Log:
        path = self.data / f"sim-{self.name}-s{seed}" / "events.jsonl"
        found = load(path.read_text(encoding="utf-8"))
        assert isinstance(found, Loaded)
        return found.log

    def spec(self) -> LabSpec:
        path = spec_file(self.root, "constitution", self.name)
        settings = settings_for(self.root, self.data)
        found = load_layers(path, self.name, models=settings.workspace.models, profile=None)
        assert isinstance(found, LoadedLab), found
        return found.spec

    def steps(self) -> list[LabStepped]:
        return [
            e.payload for s in self.seeds for e in self.log(s) if isinstance(e.payload, LabStepped)
        ]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def configure(ctx: Ctx, name: str, seeds: list[int], chain: bool) -> None:
    path = spec_file(ctx.root, "constitution", name)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["seeds"] = seeds
    data["chain"] = chain
    data["panel"] = {"tasks": 10, "repeats": 3}
    data["budget"]["eur"] = 80.0
    data["policy"].update({"promote_probability": 0.9, "confirm": True, "curtail": True})
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    ctx.name, ctx.seeds = name, tuple(seeds)


# A world where the prompt layer gains and the harness layer harms, strongly: quality
# promotions to confirm, and candidates that can no longer be adopted.
WORLD = SyntheticWorld(
    base_rate=0.35,
    task_sd=0.5,
    layers={
        "prompt": SyntheticLayer(gain=1.2, sd=0.05, decay=0.9),
        "harness": SyntheticLayer(gain=-1.5, sd=0.05, decay=0.9),
        "environment": SyntheticLayer(gain=0.0, sd=0.0),
    },
    options=dict.fromkeys(("lite-low", "lite-high", "flash-low"), (0.0, 1.0)),
)


class Store:
    """The run's log in a file, as the runner keeps it."""

    def __init__(self, ctx: Ctx, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(ctx.root, ctx.data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


@given(parsers.parse('the layers spec "{name}" with confirmation and curtailment'))
def spec_with(ctx: Ctx, name: str) -> None:
    configure(ctx, name, [0, 1, 2], chain=False)
    ctx.direct = True


@given(
    parsers.parse(
        'the layers spec "{name}" chained over seeds {first:d} and {second:d}, with confirmation '
        "and curtailment"
    )
)
def chained_with(ctx: Ctx, name: str, first: int, second: int) -> None:
    configure(ctx, name, [first, second], chain=True)


class Losing:
    """The synthetic executor, on whose fresh customers the incumbent wins every pair. The
    candidate is the configuration whose panel last started in curtailment's order."""

    def __init__(self, inner: SyntheticExecutor) -> None:
        self.inner = inner
        self.candidate: str | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def panel(self, config: LabConfig, items: Any, **kwargs: Any) -> Played:
        played = self.inner.panel(config, items, **kwargs)
        if kwargs.get("order") is not None:
            self.candidate = config_key(config)
        if kwargs.get("tag") != CONFIRM:
            return played
        mine = config_key(config) == self.candidate
        return dataclasses.replace(
            played, runs=tuple(r.model_copy(update={"passed": not mine}) for r in played.runs)
        )


@given("fresh customers on which the incumbent wins every confirmation pair")
def losing(ctx: Ctx) -> None:
    ctx.losing = True


@when("it runs on the synthetic world")
def run_all(ctx: Ctx) -> None:
    if ctx.direct:
        settings = settings_for(ctx.root, ctx.data)
        path = spec_file(ctx.root, "constitution", ctx.name)
        loaded = load_layers(path, ctx.name, models=settings.workspace.models, profile=None)
        assert isinstance(loaded, LoadedLab), loaded
        for seed in ctx.seeds:
            executor: Any = SyntheticExecutor(spec=loaded.spec, seed=seed, world=WORLD)
            if ctx.losing:
                executor = Losing(executor)
            LabRunner(
                store=Store(ctx, f"sim-{ctx.name}-s{seed}", seed), loaded=loaded, seed=seed,
                executor=executor, synthetic=True,
            ).run()  # fmt: skip
        return
    try:
        run_layers(
            settings_for(ctx.root, ctx.data), ctx.name, seed=None, report_only=False,
            plan_only=False, simulate=True, campaign=None,
        )  # fmt: skip
    except typer.Exit as error:
        raise AssertionError(f"the run exited {error.exit_code}") from error


@then("no step whose confirmation did not hold is promoted or eligible")
def unconfirmed_not_adopted(ctx: Ctx) -> None:
    unconfirmed = [s for s in ctx.steps() if s.confirmation and not s.confirmation.held]
    for s in unconfirmed:
        assert s.outcome not in ADOPTED, s
        assert any("not confirmed" in r for r in s.reasons)


@then(
    parsers.parse(
        'some step the panel promoted on quality was not confirmed and recorded as "{outcome}"'
    )
)
def not_confirmed(ctx: Ctx, outcome: str) -> None:
    found = [s for s in ctx.steps() if s.confirmation is not None]
    assert found, "the panel promoted something on quality"
    for s in found:
        assert s.confirmation is not None
        assert not s.confirmation.held
        assert s.confirmation.losses > 0
        assert s.confirmation.wins == 0
        assert s.outcome == outcome
        assert any(r.startswith("not confirmed") for r in s.reasons)


@then("every step promoted on quality, or eligible, carries a confirmation")
def promoted_confirmed(ctx: Ctx) -> None:
    adopted = [
        s
        for s in ctx.steps()
        if s.phase != "adopt" and s.layer != "baseline" and s.outcome in ("promoted", "eligible")
    ]
    assert adopted, "the synthetic world promotes something on quality"
    for s in adopted:
        assert s.confirmation is not None, s
        assert s.confirmation.held


@then(
    "each confirmation played the panel's discordant items at their seed plus the panel's repeats"
)
def confirmation_items(ctx: Ctx) -> None:
    spec = ctx.spec()
    for seed in ctx.seeds:
        log = ctx.log(seed)
        planned = next(e.payload for e in log if isinstance(e.payload, LabPlanned))
        state = lab_state(log)
        for s in (e.payload for e in log if isinstance(e.payload, LabStepped)):
            if s.confirmation is None:
                continue
            theirs = state.runs[config_key(s.incumbent)]
            wanted = {
                (i.department, i.task_id, i.seed + spec.panel.repeats)
                for i in (planned.panel[n] for n in discordant(planned.panel, s.runs, theirs))
            }
            for arm in (s.confirmation.candidate, s.confirmation.incumbent):
                assert {(r.department, r.task_id, r.seed) for r in arm} == wanted


@then("some candidate's panel stopped before the panel's end")
def some_curtailed(ctx: Ctx) -> None:
    found = [s for s in ctx.steps() if s.curtailed is not None]
    assert found, "a candidate in the synthetic world can no longer be adopted"
    for s in found:
        assert s.curtailed is not None
        assert len(s.runs) == s.curtailed.played < s.curtailed.of


@then("a stopped panel played the items its incumbent failed first")
def failed_first(ctx: Ctx) -> None:
    for seed in ctx.seeds:
        log = ctx.log(seed)
        planned = next(e.payload for e in log if isinstance(e.payload, LabPlanned))
        state = lab_state(log)
        for s in (e.payload for e in log if isinstance(e.payload, LabStepped)):
            if s.curtailed is None:
                continue
            order = curtail_order(planned.panel, state.runs[config_key(s.incumbent)])
            played = {(r.department, r.task_id, r.seed) for r in s.runs}
            first = {
                (i.department, i.task_id, i.seed)
                for i in (planned.panel[n] for n in order[: len(s.runs)])
            }
            assert played == first


@then("no stopped panel's step is promoted or eligible")
def curtailed_not_adopted(ctx: Ctx) -> None:
    for s in ctx.steps():
        if s.curtailed is not None:
            assert s.outcome in ("no_gain", "regressed"), s


@then("the second iteration's start reuses every panel item the first played on that configuration")
def start_reused(ctx: Ctx) -> None:
    first, second = (lab_state(ctx.log(s)) for s in ctx.seeds)
    assert second.planned is not None
    start = second.planned.baseline
    zero = next(s for s in second.steps if s.layer == "baseline")
    before = first.runs.get(config_key(start), ())
    previous = f"sim-{ctx.name}-s{ctx.seeds[0]}"
    if before:
        assert zero.reused == len(before)
        assert zero.reused_from == previous
        assert {r.episode_id for r in before} <= {r.episode_id for r in zero.runs}
    else:
        assert zero.reused == 0
        assert zero.reused_from is None


def test_b13712_a_rounds_base_train_items_weigh_the_runs_evidence() -> None:
    """B137.12: with evidence, each base train item weighs how much its outcome varies, a
    task never played 0.25; a curriculum variant keeps no weight; without evidence nothing
    changes."""
    variant = EnvVariant(department="retail", task_id="3", rules="a rule")
    items = (
        LearnTask(department="retail", task_id="1", split="train"),
        LearnTask(department="retail", task_id="2", split="train"),
        LearnTask(department="retail", task_id="3", split="train", variant=variant),
    )
    found = weighted(items, {("retail", "1"): (2, 4), ("retail", "3"): (0, 4)})
    assert [t.weight for t in found] == [move_weight(2, 4), move_weight(0, 0), None]
    assert weighted(items, {}) == items
    assert weighted(items, None) == items


def test_b13713_a_runs_panels_share_one_slot_pool(tmp_path: Path) -> None:
    """B137.13: the stack executor keeps one slot pool for every panel and confirmation of its
    run, so a panel starts at the limit the one before it ramped to."""
    root = copy_reference(tmp_path)
    settings = settings_for(root, tmp_path / "runs")
    path = spec_file(root, "constitution", "layers-retail")
    loaded = load_layers(path, "layers-retail", models=settings.workspace.models, profile=None)
    assert isinstance(loaded, LoadedLab)
    unused = LabLearners(context=None, harness=None, searcher=None)  # type: ignore[arg-type]
    executor = StackExecutor(
        settings=settings, services=REGISTRY, run_id="r", spec=loaded.spec, seed=0,
        learners=unused,
    )  # fmt: skip
    pools = executor.pools()
    claim = episode_claim(settings.workspace, "fast", "gus")
    start = [p.slots.limit for p in pools.pools(claim)]
    with pools.changed:
        assert pools.try_take(claim)
    pools.give(claim, calls=10, throttled=0)
    ramped = [p.slots.limit for p in pools.pools(claim)]
    assert ramped
    assert all(after > before for after, before in zip(ramped, start, strict=True))
    assert executor.pools() is pools
    assert [p.slots.limit for p in executor.pools().pools(claim)] == ramped


def test_b13716_a_rounds_id_names_its_runs_instance(tmp_path: Path) -> None:
    """B137.16: a step's round id holds its seed, step and layer and the run's first event, so
    it is the same after control restarts and differs for another experiment at the same seed
    or a run made again under a deleted one's id."""
    root = copy_reference(tmp_path)
    settings = settings_for(root, tmp_path / "runs")
    path = spec_file(root, "constitution", "layers-retail")
    loaded = load_layers(path, "layers-retail", models=settings.workspace.models, profile=None)
    assert isinstance(loaded, LoadedLab)
    unused = LabLearners(context=None, harness=None, searcher=None)  # type: ignore[arg-type]

    def round_id(run_id: str) -> str:
        return StackExecutor(
            settings=settings, services=REGISTRY, run_id=run_id, spec=loaded.spec, seed=0,
            learners=unused,
        ).round_id(2, "prompt")  # fmt: skip

    first = round_id("exp-a-layers-s0")
    assert first.startswith("lab-s0-2-prompt-")
    assert round_id("exp-a-layers-s0") == first
    assert round_id("exp-b-layers-s0") != first
    shutil.rmtree(settings.data_dir / "exp-a-layers-s0")
    assert round_id("exp-a-layers-s0") != first
