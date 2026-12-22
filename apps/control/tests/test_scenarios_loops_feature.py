"""Step definitions for features/scenarios_loops.feature (design note 143). Offline: the
synthetic world, a chain of loops over the scenarios through the runner."""

from datetime import datetime
from pathlib import Path

import pytest
import yaml
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    AgentsRanked,
    ChainStopped,
    LabPlanned,
    LabStepped,
    LabStepStarted,
    Log,
    Payload,
    ScenariosRan,
)
from habitat_core.lab import lab_state
from habitat_core.lab_types import LabLayer
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LabRunner, LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_scenarios_synthetic import (
    DEFAULT_SCENARIO_WORLD,
    STORES,
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("scenarios_loops.feature")

NAME = "layers-commerce-workstation"
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip
WORSE_OPTIONS = {"e4b-low": (-3.0, 0.6), "e4b-none": (-3.0, 0.2), "qwen2b-low": (-3.0, 0.7),
                 "qwen4b-none": (-3.0, 0.3)}  # fmt: skip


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
        self.world: ScenarioWorld = ScenarioWorld(attempts=QUIET, options=WORSE_OPTIONS)
        self.logs: list[tuple[str, Log]] = []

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

    def loop(self, number: int) -> Log:
        return self.logs[number - 1][1]

    def payloads[T](self, number: int, kind: type[T]) -> list[T]:
        return [e.payload for e in self.loop(number) if isinstance(e.payload, kind)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a chain of loops over the scenarios")
def chain(ctx: Ctx) -> None:
    ctx.world = DEFAULT_SCENARIO_WORLD


@given("a chain of loops over the scenarios where nothing any agent tries helps")
def nothing_helps(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET, options=WORSE_OPTIONS)


# Every visit passes but those a scenario names: the agents' failures are those visits'.
PASSING = dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 6.0)


@given("a chain of loops over the scenarios where every agent's context change helps a lot")
def all_help(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base=dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, -6.0),
        attempts={**QUIET, **{(a, "prompt"): (12.0, 0.0) for a in STORES}},
        options=WORSE_OPTIONS,
    )  # fmt: skip


@given("a chain of loops over the scenarios where a context change for Jun helps a lot")
def jun_helps(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("shopping_trip", "retail"): -6.0},
        attempts={**QUIET, ("jun", "prompt"): (12.0, 0.0)}, options=WORSE_OPTIONS,
    )  # fmt: skip


@given(
    "a chain of loops over the scenarios where a context change for Dev fixes its failure but "
    "breaks travel abroad"
)
def dev_breaks(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("cancelled_trip", "airline"): -6.0},
        attempts={**QUIET, ("dev", "prompt"): (12.0, -12.0)}, options=WORSE_OPTIONS,
    )  # fmt: skip


@when(parsers.parse("it runs {count:d} loop on the synthetic world"))
@when(parsers.parse("it runs {count:d} loops on the synthetic world"))
def runs(ctx: Ctx, count: int) -> None:
    loaded = ctx.loaded(count)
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


# --- B143.11 ---------------------------------------------------------------------------------


@then("loops 1 to 4 took four agents and adopted nothing, and no loop records that the chain stops")
def four_without_adoption(ctx: Ctx) -> None:
    ends = [ctx.payloads(n, AgentLoopFinished)[-1] for n in (1, 2, 3, 4)]
    assert len({e.agent for e in ends}) == 4
    assert all(e.nothing_adopted for e in ends)
    for number in (1, 2, 3, 4):
        assert not ctx.payloads(number, ChainStopped), number


# --- B143.9 ----------------------------------------------------------------------------------


@then(
    "loop 1's start is a run of every scenario once, three journeys and seven visits, copied "
    "from the baseline condition's run"
)
def start_run(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert [j.scenario for j in start.journeys] == [
        "shopping_trip", "cancelled_trip", "travel_abroad"
    ]  # fmt: skip
    assert sum(len(j.visits) for j in start.journeys) == 7
    assert start.source is not None
    assert "baseline" in start.source


@then("each failed visit names the agent whose decision failed and its kind")
def failed_named(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    failed = [v for j in start.journeys for v in j.visits if v.outcome == "fail"]
    assert failed
    assert all(v.failure is not None and v.failure.agent and v.failure.turn.kind for v in failed)


# --- B143.12 ---------------------------------------------------------------------------------


def _steps(ctx: Ctx, number: int) -> list[LabStepped]:
    return [s for s in ctx.payloads(number, LabStepped) if s.agent is not None]


@then(
    "loop 1 takes Jun, the Shop, and its steps are models, context, harness and environment in "
    "that order"
)
def takes_jun(ctx: Ctx) -> None:
    steps = _steps(ctx, 1)
    assert {s.agent for s in steps} == {"jun"}
    layers = list(dict.fromkeys(s.layer for s in steps))
    assert layers == ["model", "prompt", "harness", "environment"]
    # Design note 144 §9 (B144.30): the environment step is the loop's last.
    loop_steps = ctx.payloads(1, AgentLoopFinished)[-1].steps
    assert {s.step for s in steps} == set(loop_steps)


@then("the context step is adopted and the harness step starts from it")
def adopted_before(ctx: Ctx) -> None:
    steps = _steps(ctx, 1)
    context = next(s for s in steps if s.layer == "prompt")
    assert context.outcome in ("promoted", "promoted_efficiency")
    later = [s for s in steps if s.layer == "harness"]
    assert later
    assert all(s.incumbent == context.candidate for s in later)


@then("only a shortlist of 2 of the spec's model options was screened for Jun")
def shortlist_only(ctx: Ctx) -> None:
    options = [s.candidate.pieces("jun").option for s in _steps(ctx, 1)
               if s.layer == "model" and s.candidate is not None]  # fmt: skip
    assert len(options) == 2
    assert set(options) <= {"e4b-low", "e4b-none", "qwen2b-low", "qwen4b-none"}
    assert all(s.screen is not None for s in _steps(ctx, 1) if s.layer == "model")


@then(parsers.parse('the loop\'s name reads "{name}"'))
def loop_named(ctx: Ctx, name: str) -> None:
    from habitat_core.jsonl import load  # noqa: F401
    from habitat_core.lab_report import lab_report

    report = lab_report(ctx.loop(1))
    assert report is not None
    assert report.scenarios is not None
    assert report.scenarios.name == name


# --- B143.14 ---------------------------------------------------------------------------------


@then("the run after it fails travel abroad at Dev, a journey that passed in the start")
def after_breaks(ctx: Ctx) -> None:
    runs = {r.purpose: r for r in ctx.payloads(1, ScenariosRan)}
    start, after = runs["start"], runs["after"]
    before = next(j for j in start.journeys if j.scenario == "travel_abroad")
    now = next(j for j in after.journeys if j.scenario == "travel_abroad")
    assert before.outcome == "pass"
    assert now.outcome == "fail"
    assert any(v.failure is not None and v.failure.agent == "dev" for v in now.visits)


@then("the break's asks withdrew the context step, and the run was repeated without it")
def withdrew(ctx: Ctx) -> None:
    runs = {r.purpose: r for r in ctx.payloads(1, ScenariosRan)}
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt")
    assert any(context.step in b.withdrawn for b in runs["after"].breaks)
    assert runs["repeat"].withdrawn == (context.step,)
    end = ctx.payloads(1, AgentLoopFinished)[0]
    assert end.withdrawn == (context.step,)
    assert context.step not in end.adopted


@then("the configuration in effect after the loop is its start's")
def back_to_start(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert lab_state(ctx.loop(1)).incumbent == start.config


@then("the loop's finding names the withdrawn intervention by its number from 1")
def withdrawn_number(ctx: Ctx) -> None:
    finished = ctx.payloads(1, AgentLoopFinished)[-1]
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt")
    assert f"intervention {context.step + 1}" in (finished.finding or "")


# --- B143.29 ---------------------------------------------------------------------------------


@then("loop 1's plan records 2 loops, 10 asks per arm and a checkpoint every 4th loop")
def plan_policy(ctx: Ctx) -> None:
    planned = ctx.payloads(1, LabPlanned)[0]
    assert planned.policy["loops"] == 2
    assert planned.policy["asks"] == 10
    assert planned.policy["checkpoint_every"] == 4


@then(parsers.parse('its screening label counts "{words}" in the singular'))
def singular(ctx: Ctx, words: str) -> None:
    labels = [s.label or "" for s in ctx.payloads(1, LabStepStarted) if s.layer == "model"]
    assert labels, "no screening started"
    assert all(words in label and "1 failure points" not in label for label in labels), labels


# --- B143.15 ---------------------------------------------------------------------------------


@then("the run after it checks each failure point the context step won against its visit")
def checks(ctx: Ctx) -> None:
    after = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "after")
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt")
    assert after.checks
    assert {c.step for c in after.checks} == {context.step}


@then("the loop's finding gives the steps' counts and the journeys before and after")
def finding(ctx: Ctx) -> None:
    end = ctx.payloads(1, AgentLoopFinished)[0]
    assert "The context step: a new playbook, adopted; positive" in end.finding
    assert "won " in end.finding
    assert "In the run of the processes after it" in end.finding


# --- B143.16 ---------------------------------------------------------------------------------


@then("loop 2 does not take Jun and starts from the run of the processes loop 1 ended on")
def second_loop(ctx: Ctx) -> None:
    ranked = ctx.payloads(2, AgentsRanked)[-1]
    assert ranked.chosen != "jun"
    start = next(r for r in ctx.payloads(2, ScenariosRan) if r.purpose == "start")
    ended = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose in ("after", "repeat"))
    assert start.journeys == ended.journeys
    assert start.source == ctx.logs[0][0]


# --- B143.18 ---------------------------------------------------------------------------------


@then("loop 4 records a checkpoint on the evaluation layout and loops 1 to 3 none")
def checkpoint(ctx: Ctx) -> None:
    for number in (1, 2, 3):
        assert not any(r.purpose == "checkpoint" for r in ctx.payloads(number, ScenariosRan))
    found = next(r for r in ctx.payloads(4, ScenariosRan) if r.purpose == "checkpoint")
    assert found.layout == "evaluation"
    assert len(found.journeys) == 3


@then("loop 4's ranking reads its start, not the checkpoint")
def ranking_reads_start(ctx: Ctx) -> None:
    log = ctx.loop(4)
    order = [type(e.payload).__name__ for e in log]
    assert order.index("AgentsRanked") < max(
        i for i, e in enumerate(log)
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "checkpoint"
    )  # fmt: skip
