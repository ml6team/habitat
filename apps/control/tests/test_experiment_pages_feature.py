"""Step definitions for features/experiment_pages.feature (design note 144 §7a). Offline: the
synthetic world, a chain of loops over the scenarios through the runner, its cards read from
the data volume as the Overview reads them."""

from datetime import datetime
from pathlib import Path

import pytest
import yaml
from habitat_core.events import (
    Actor,
    LabStepStarted,
    Log,
    Payload,
    ScenariosRan,
)
from habitat_core.lab_types import LabLayer
from habitat_core.runs import RunCard
from pytest_bdd import given, scenarios, then, when

from habitat_control.shell.lab import LabRunner, LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_scenarios_synthetic import (
    DEFAULT_SCENARIO_WORLD,
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.runner import ensure_run
from habitat_control.shell.runs import RunCards

from .fake_services import copy_reference, settings_for

scenarios("experiment_pages.feature")

NAME = "layers-commerce-workstation"
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip
WORSE_OPTIONS = {"e4b-low": (-3.0, 0.6), "e4b-none": (-3.0, 0.2), "qwen2b-low": (-3.0, 0.7),
                 "qwen4b-none": (-3.0, 0.3)}  # fmt: skip
PASSING = dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 6.0)


class Store:
    def __init__(self, root: Path, data: Path, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.world: ScenarioWorld = DEFAULT_SCENARIO_WORLD
        self.logs: list[tuple[str, Log]] = []
        self.cards: dict[str, RunCard] = {}

    def loaded(self, loops: int) -> LoadedLab:
        path = spec_file(self.root, "constitution", NAME)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["seeds"] = list(range(loops))
        data["baseline"] = None
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.data)
        found = load_layers(
            path, NAME, models=settings.workspace.models, profile="workstation_fast"
        )
        assert isinstance(found, LoadedLab), found
        return found

    def card(self, number: int) -> RunCard:
        return self.cards[self.logs[number - 1][0]]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a chain of loops over the scenarios where a context change for Jun helps a lot")
def jun_helps(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("shopping_trip", "retail"): -6.0},
        attempts={**QUIET, ("jun", "prompt"): (12.0, 0.0)}, options=WORSE_OPTIONS,
    )  # fmt: skip


@when("it runs 1 loop on the synthetic world")
def runs(ctx: Ctx) -> None:
    loaded = ctx.loaded(1)
    for seed in loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        executor = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
            earlier_logs=tuple(reversed(ctx.logs)),
        )  # fmt: skip
        store = Store(ctx.root, ctx.data, run_id, seed)
        runner = LabRunner(
            store=store, loaded=loaded, seed=seed, executor=executor,  # type: ignore[arg-type]
            synthetic=True,
        )  # fmt: skip
        runner.run()
        ctx.logs.append((run_id, store.read()))


@when("the data volume's cards are read")
def read_cards(ctx: Ctx) -> None:
    ctx.cards = {card.run: card for card in RunCards(ctx.data).view().runs}


@when("loop 1's log is cut at its first step")
def cut(ctx: Ctx) -> None:
    run_id = ctx.logs[0][0]
    path = ctx.data / run_id / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    log = ctx.logs[0][1]
    at = next(i for i, e in enumerate(log) if isinstance(e.payload, LabStepStarted))
    path.write_text("\n".join(lines[: at + 1]) + "\n", encoding="utf-8")
    ctx.cards = {card.run: card for card in RunCards(ctx.data).view().runs}


@then(
    "loop 1's card carries its start and its run after the adoption, each with its stores' visits"
)
def start_and_after(ctx: Ctx) -> None:
    loop = ctx.card(1).loop
    assert loop is not None
    purposes = [p.purpose for p in loop.processes]
    assert purposes[:2] == ["start", "after"], purposes
    for processes in loop.processes:
        assert sum(s.visits for s in processes.stores) == 7
        assert processes.journeys == 3
        # The synthetic world records no episodes: no store has a scorecard of other runs.
        assert {s.id for s in processes.scorecards} <= {s.store for s in processes.stores}


@then("the start's visits are read from the run it was copied from")
def start_from_source(ctx: Ctx) -> None:
    loop = ctx.card(1).loop
    assert loop is not None
    start = next(p for p in loop.processes if p.purpose == "start")
    ran = next(
        e.payload
        for e in ctx.logs[0][1]
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "start"
    )
    visits = {v.run for j in ran.journeys for v in j.visits}
    assert set(start.runs) == visits


@then("loop 1's card is running and names what it plays now")
def running_now(ctx: Ctx) -> None:
    loop = ctx.card(1).loop
    assert loop is not None
    assert loop.running is True
    assert loop.now is not None
    assert loop.now.label
