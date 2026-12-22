"""Step definitions for features/experiment_memory_loops.feature (design note 144). Offline:
the synthetic world, a chain of loops over the scenarios through the runner, with an
experiment memory, a deadline on a fixed clock and learners that can fail."""

import threading
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    AgentsRanked,
    AttemptProposed,
    ChainStopped,
    LabInterrupted,
    LabPlanned,
    LabStepped,
    LabStopped,
    Log,
    LoopChecked,
    LoopPlanned,
    MemoryUpdated,
    ModelsShortlisted,
    ModelTried,
    Payload,
    PlaysRecorded,
    ReferenceRecorded,
    ScenariosRan,
    ScreenRan,
    VisitsReplayed,
)
from habitat_core.lab_types import AgentMemory, LabConfig, LabLayer, RefusedCandidate, SpendTotal
from habitat_core.scenarios import failure_patterns
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    LabInterruptedError,
    LabRunner,
    LoadedLab,
    StepFailedError,
    lab_run_name,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_scenarios import variant_note
from habitat_control.shell.lab_scenarios_synthetic import (
    DEFAULT_SCENARIO_WORLD,
    LAYOUTS,
    STORES,
    ScenarioWorld,
    SyntheticScenariosExecutor,
    piece_id,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("experiment_memory_loops.feature")

NAME = "layers-commerce-memory-workstation"
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip
WORSE_OPTIONS = {"e4b-low": (-3.0, 0.6), "e4b-none": (-3.0, 0.2), "qwen2b-low": (-3.0, 0.7),
                 "qwen4b-none": (-3.0, 0.3)}  # fmt: skip
PASSING = dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 6.0)
NOW = datetime(2026, 10, 27, 0, 0, tzinfo=UTC).timestamp()


def _wall() -> float:
    return datetime.now(UTC).timestamp()


LAB = Actor(kind="system", id="lab")
CATALOGUE = ("qwen2b-none", "qwen2b-low", "qwen4b-none", "e4b-none", "e4b-low")
REFUSED = "refuse"
# B144.31: learners that propose no change, and a coding agent that submits no plugin, once
# each time they are named.
NO_CHANGE = "no change"
NO_PLUGIN = "no plugin"
# A learner that crashes the run (not a step's failure), once.
CRASH = "crash"
UNANSWERED = (
    "the learner failed: litellm.InternalServerError: Error code: 502 - {'error': {'message': "
    "'the harness exited 1: usage limit reached', 'type': 'harness_error'}}"
)


class Store:
    def __init__(
        self, root: Path, data: Path, run_id: str, seed: int, stop_after_replays: bool = False
    ) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)
        # Design note 156 (B156.14): the control process stops once, right after a step's
        # visit replays are recorded and before the step's record.
        self.stop_after_replays = stop_after_replays

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        if (
            self.stop_after_replays
            and isinstance(payload, LabStepped)
            and any(isinstance(e.payload, VisitsReplayed) for e in self.inner.read())
        ):
            self.stop_after_replays = False
            raise RuntimeError("the control process stopped")
        return self.inner.append(payload, actor, at)


@dataclass
class Watched:
    """The synthetic executor with learners that fail as told (per layer, in order) and
    every attempt's ask recorded."""

    inner: Any
    failures: dict[str, list[str]]
    asks: list[AttemptAsk]
    # The agents whose screen finds no canary in any run (B144.12, B144.16).
    unguarded: frozenset[str] = frozenset()
    agent: str | None = None
    # Design note 154 §6: contexts the learners propose first, in order, per agent.
    proposed: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    # Design note 156 §3: every visit replay asked of the executor, in order.
    replayed: list[Any] = field(default_factory=list[Any])
    # B156.24: plays of the evaluation layout wait here until enough are in flight.
    barrier: threading.Barrier | None = None
    # D7: every plan asked of the executor, in order.
    plans: list[Any] = field(default_factory=list[Any])
    # Design note 157: the layout whose plays wait at the barrier, and (when set) the prefix
    # of the works that do.
    barrier_layout: str = "evaluation"
    barrier_work: str = ""

    def plan_loop(self, ask: Any) -> Any:
        self.plans.append(ask)
        return self.inner.plan_loop(ask)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def processes(self, config: Any, layout: str, work: str) -> Any:
        if (
            self.barrier is not None
            and layout == self.barrier_layout
            and work.startswith(self.barrier_work)
        ):
            self.barrier.wait()
        return self.inner.processes(config, layout, work)

    def replay_visits(self, *args: Any, **kwargs: Any) -> Any:
        self.replayed.append((args, kwargs))
        return self.inner.replay_visits(*args, **kwargs)

    def for_agent(self, agent: str, store: str) -> "Watched":
        return Watched(
            self.inner.for_agent(agent, store), self.failures, self.asks, self.unguarded, agent,
            self.proposed, self.replayed, self.barrier, self.plans, self.barrier_layout,
            self.barrier_work,
        )  # fmt: skip

    def canaries(self, journeys: Any) -> Any:
        return () if self.agent in self.unguarded else self.inner.canaries(journeys)

    def attempt(self, ask: AttemptAsk) -> Attempted:
        self.asks.append(ask)
        queued = self.proposed.get(self.agent or "", [])
        if ask.layer == "prompt" and queued:
            context = queued.pop(0)
            return Attempted(
                surface="playbook", analysis=None,
                candidate=ask.incumbent.model_copy(update={"context": context}),
            )  # fmt: skip
        waiting = self.failures.get(ask.layer, [])
        if waiting:
            if waiting[0] == REFUSED:
                return Attempted(surface="curriculum", analysis=None, candidate=None,
                                 refused="no variant landed in the band")  # fmt: skip
            if waiting[0] == NO_CHANGE:
                waiting.pop(0)
                said = f"the playbook: no operation, ask {ask.attempt}"
                return Attempted(surface="playbook", analysis=None, candidate=None,
                                 refused=said)  # fmt: skip
            if waiting[0] == CRASH:
                waiting.pop(0)
                raise RuntimeError("the control process stopped")
            if waiting[0] == NO_PLUGIN:
                waiting.pop(0)
                return Attempted(surface="code", analysis=None, candidate=None,
                                 refused="the coding agent submitted nothing")  # fmt: skip
            raise StepFailedError(waiting.pop(0), SpendTotal())
        return self.inner.attempt(ask)


@dataclass
class Ctx:
    tmp: Path
    root: Path
    world: ScenarioWorld = field(
        default_factory=lambda: ScenarioWorld(attempts=QUIET, options=WORSE_OPTIONS)
    )
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    prior: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    failures: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    asks: list[AttemptAsk] = field(default_factory=list[AttemptAsk])
    sleeps: list[float] = field(default_factory=list[float])
    unguarded: frozenset[str] = frozenset()
    until: str | None = None
    batch: int = 0
    interrupted: bool = False
    # Design note 154 §1: the spec's checkpoint, as given (None: the spec's own).
    checkpoint: object = None
    proposed: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    sequential: bool = False
    plays: int = 1
    # Design note 155: the screen's variants a change, as given (None: the spec's own).
    variants: int | None = None
    result: Any = None
    # Design note 156: the visits out of reach, the visit replays, the replays asked, and the
    # clock reading when a crashed loop ran again.
    out_of_reach: dict[str, str] = field(default_factory=dict[str, str])
    visit_replays: int = 0
    replayed: list[Any] = field(default_factory=list[Any])
    resumed_at: float = 0.0
    # Design note 156, amendment of 7 Dec 2026 (B156.24): the plays in flight each play waits
    # for (0: none).
    in_flight: int = 0
    # D7: the plans the loops asked for.
    plans: list[Any] = field(default_factory=list[Any])
    # Design note 157: the reference plays, the named starting checkpoint, other runs' logs by
    # name, and the layout whose plays wait until enough are in flight.
    reference_plays: int | None = None
    starting_checkpoint: str | None = None
    named_logs: dict[str, Log] = field(default_factory=dict[str, Log])
    barrier_layout: str = "evaluation"
    barrier_work: str = ""
    failed: str = ""

    def loaded(self, seeds: int) -> LoadedLab:
        path = spec_file(self.root, "constitution", NAME)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["seeds"] = list(range(seeds))
        data["baseline"] = None
        if self.checkpoint is not None:
            data["checkpoint"] = self.checkpoint
        if self.plays > 1:
            data["plays"] = self.plays
        if self.sequential:
            data["screen"] = {**(data.get("screen") or {}), "sequential": True}
        if self.variants is not None:
            data["screen"] = {**(data.get("screen") or {}), "variants": self.variants}
        if self.visit_replays:
            data["screen"] = {**(data.get("screen") or {}), "visit_replays": self.visit_replays}
        if self.out_of_reach:
            data["out_of_reach"] = self.out_of_reach
        if self.reference_plays is not None:
            data["reference_plays"] = self.reference_plays
        if self.starting_checkpoint is not None:
            data["starting_checkpoint"] = self.starting_checkpoint
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.tmp / "runs")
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
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _run(ctx: Ctx, seeds: int, only: tuple[int, ...] | None = None) -> None:
    """The spec's seeds played in turn (only `only`, when given), each a fresh run."""
    ctx.batch += 1
    ctx.logs = list(ctx.prior)
    loaded = ctx.loaded(seeds)
    data = ctx.tmp / f"runs-{ctx.batch}"
    for seed in only if only is not None else loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
            earlier_logs=tuple(reversed(ctx.logs)), named_logs=ctx.named_logs,
        )  # fmt: skip
        store = Store(ctx.root, data, run_id, seed)
        runner = LabRunner(
            store=store, loaded=loaded, seed=seed,
            executor=Watched(inner, ctx.failures, ctx.asks, ctx.unguarded, proposed=ctx.proposed,
                             replayed=ctx.replayed,
                             barrier=threading.Barrier(ctx.in_flight, timeout=10)
                             if ctx.in_flight else None, plans=ctx.plans,
                             barrier_layout=ctx.barrier_layout,
                             barrier_work=ctx.barrier_work),  # type: ignore[arg-type]
            synthetic=True, until=ctx.until, sleep=ctx.sleeps.append,
            clock=(lambda: NOW) if ctx.until is not None else _wall,
        )  # fmt: skip
        try:
            runner.run()
        except LabInterruptedError:
            ctx.interrupted = True
        ctx.logs.append((run_id, store.read()))


# --- The worlds ------------------------------------------------------------------------------


@given("a chain of memory loops where nothing any agent tries helps")
def nothing_helps(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET, options=WORSE_OPTIONS)


@given("a chain of memory loops where a context change for Jun helps a lot")
def jun_helps(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("shopping_trip", "retail"): -6.0},
        attempts={**QUIET, ("jun", "prompt"): (12.0, 0.0)}, options=WORSE_OPTIONS,
    )  # fmt: skip


@given(
    parsers.parse(
        "a chain of memory loops where a context change for Jun helps a lot and the planner "
        "shortlists {named}"
    )
)
def jun_helps_shortlist(ctx: Ctx, named: str) -> None:
    jun_helps(ctx)
    options = () if named == "no option" else tuple(n.strip() for n in named.split(" and "))
    ctx.world = ScenarioWorld(
        base=ctx.world.base, attempts=ctx.world.attempts, options=ctx.world.options,
        shortlist=options,
    )  # fmt: skip


@given("a chain of memory loops where every visit passes")
def all_pass(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base=dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 12.0), attempts=QUIET,
        options=WORSE_OPTIONS,
    )  # fmt: skip


def _prior(ctx: Ctx, memory: MemoryUpdated) -> None:
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "prior", run_id, 0)
    store.append(memory, LAB, datetime.now(UTC))
    ctx.prior = [(run_id, store.read())]


def _settled_jun() -> AgentMemory:
    return AgentMemory(
        agent="jun", store="retail", option="e4b-low", option_label="Gemma 4 E4B, low reasoning",
        settled_loop=1, settled_how="adopted", loops=(1,),
    )  # fmt: skip


@given("an earlier loop that settled Jun's model on Gemma 4 E4B in learning loop 1")
def earlier_jun(ctx: Ctx) -> None:
    _prior(ctx, MemoryUpdated(loop=1, agents=(_settled_jun(),), next="jun"))


@given(
    "an earlier loop that settled Jun's model on Gemma 4 E4B in learning loop 1, after 2 "
    "refused plugins"
)
def earlier_jun_plugins(ctx: Ctx) -> None:
    _prior(
        ctx,
        MemoryUpdated(
            loop=1, agents=(_settled_jun(),), next="jun", refused_plugins=2,
            plugin_route_closed=True,
        ),
    )  # fmt: skip


@given("an earlier loop that settled every agent's model")
def earlier_all(ctx: Ctx) -> None:
    agents = tuple(
        AgentMemory(agent=a, store=s, settled_loop=1, settled_how="kept", loops=(1,))
        for a, s in STORES.items()
    )
    _prior(ctx, MemoryUpdated(loop=1, agents=agents))


@given("a lab runner that answers the context and harness steps' learners 502 twice each")
def unanswered(ctx: Ctx) -> None:
    ctx.failures = {"prompt": [UNANSWERED, UNANSWERED], "harness": [UNANSWERED, UNANSWERED]}


@given("a learner that fails the context step with a defect")
def defect(ctx: Ctx) -> None:
    ctx.failures = {"prompt": ["the learner failed: KeyError: 'instructions'"]}


# --- Running ---------------------------------------------------------------------------------


@when(parsers.parse("it runs {count:d} memory loop on the synthetic world"))
@when(parsers.parse("it runs {count:d} memory loops on the synthetic world"))
def runs(ctx: Ctx, count: int) -> None:
    _run(ctx, count)
    assert not ctx.interrupted


@when("it runs 1 memory loop on the synthetic world, expecting an interruption")
def runs_interrupted(ctx: Ctx) -> None:
    _run(ctx, 1)


@when("the next memory loop runs on the synthetic world")
def next_loop(ctx: Ctx) -> None:
    _run(ctx, 2, only=(1,))
    assert not ctx.interrupted


@when(parsers.parse("the next {count:d} memory loops run on the synthetic world"))
def next_loops(ctx: Ctx, count: int) -> None:
    _run(ctx, count + 1, only=tuple(range(1, count + 1)))
    assert not ctx.interrupted


@when(parsers.parse("it runs 1 memory loop with {minutes:d} minutes before the deadline"))
def runs_until(ctx: Ctx, minutes: int) -> None:
    ctx.until = datetime.fromtimestamp(NOW + minutes * 60, UTC).isoformat()
    _run(ctx, 1)


def _steps(ctx: Ctx, number: int) -> list[LabStepped]:
    return [s for s in ctx.payloads(number, LabStepped) if s.agent is not None]


def _last(ctx: Ctx) -> int:
    return len(ctx.logs)


# --- B144.1 ----------------------------------------------------------------------------------


@then("Jun's shortlist is the fixed one, saying the planner named no valid option")
def fixed_invalid(ctx: Ctx) -> None:
    listed = ctx.payloads(1, ModelsShortlisted)[-1]
    assert listed.agent == "jun"
    assert listed.source == "fixed"
    assert listed.reason == "the planner named no valid option"
    assert [c.option for c in listed.chosen] == ["qwen2b-none", "qwen2b-low"]
    assert all(c.reason.startswith("fixed: ") for c in listed.chosen)


@then("nemo-9b is left out because the profile declares no such option")
def nemo_left_out(ctx: Ctx) -> None:
    listed = ctx.payloads(1, ModelsShortlisted)[-1]
    found = next(o for o in listed.left_out if o.option == "nemo-9b")
    assert found.reason == "discarded: the profile declares no such option"


@then(
    "the loop's shortlist is the fixed one, saying the planner does not run without a located "
    "failure"
)
def fixed_no_failure(ctx: Ctx) -> None:
    listed = ctx.payloads(1, ModelsShortlisted)[-1]
    assert listed.source == "fixed"
    assert listed.reason == "no located failure: the planner does not run"
    assert len(listed.chosen) == 2


# --- B144.4 ----------------------------------------------------------------------------------


@then(
    "Jun's models step screened e4b-low and qwen2b-low only, each named with the planner's reason"
)
def screened_shortlist(ctx: Ctx) -> None:
    models = [s for s in _steps(ctx, 1) if s.layer == "model"]
    options = [s.candidate.pieces("jun").option for s in models if s.candidate is not None]
    assert options == ["e4b-low", "qwen2b-low"]
    assert all(s.screen is not None for s in models)
    listed = ctx.payloads(1, ModelsShortlisted)[-1]
    assert listed.source == "planner"
    assert [(c.option, c.reason) for c in listed.chosen] == [
        ("e4b-low", "synthetic: e4b-low fits jun"),
        ("qwen2b-low", "synthetic: qwen2b-low fits jun"),
    ]


@then(
    "the shortlist's catalogue is the profile's options but its own route and the left-out "
    "Gemma 4 E2B"
)
def catalogue(ctx: Ctx) -> None:
    listed = ctx.payloads(1, ModelsShortlisted)[-1]
    assert listed.catalogue == CATALOGUE
    left = {o.option: o.reason for o in listed.left_out}
    assert left == {"qwen2b-none": "not shortlisted", "qwen4b-none": "not shortlisted",
                    "e4b-none": "not shortlisted"}  # fmt: skip


def _memory(ctx: Ctx, number: int, agent: str) -> AgentMemory:
    memory = ctx.payloads(number, MemoryUpdated)[-1]
    return next(m for m in memory.agents if m.agent == agent)


@then("the memory after the loop says Jun's model is settled in learning loop 1")
def memory_settled(ctx: Ctx) -> None:
    jun = _memory(ctx, 1, "jun")
    assert jun.settled_loop == 1
    assert jun.settled_how in ("adopted", "kept")
    assert [s.option for s in jun.screened] == ["e4b-low", "qwen2b-low"]
    assert jun.loops == (1,)


@then("Jun's models step asked nothing and recorded the model kept, the shortlist naming no option")
def none_shortlisted(ctx: Ctx) -> None:
    models = [s for s in _steps(ctx, 1) if s.layer == "model"]
    assert len(models) == 1
    assert models[0].outcome == "settled"
    assert models[0].screen is None
    assert "the shortlist named no option" in (models[0].label or "")
    assert ctx.payloads(1, ModelsShortlisted)[-1].reason == "synthetic: no option fits"


@then("the memory after the loop says Jun's model was settled with none shortlisted")
def memory_none(ctx: Ctx) -> None:
    jun = _memory(ctx, 1, "jun")
    assert (jun.settled_loop, jun.settled_how) == (1, "none_shortlisted")


# --- B144.3 ----------------------------------------------------------------------------------


@then(parsers.parse('Jun\'s models step records "{label}", asks nothing and takes no time'))
def settled_step(ctx: Ctx, label: str) -> None:
    number = _last(ctx)
    models = [s for s in _steps(ctx, number) if s.layer == "model"]
    assert len(models) == 1
    step = models[0]
    assert step.agent == "jun"
    assert step.outcome == "settled"
    assert step.label == label
    assert step.screen is None
    assert step.seconds == 0.0
    assert not ctx.payloads(number, ModelsShortlisted)


@then("the loop's steps are models, context, harness and environment, in that order")
def four_steps(ctx: Ctx) -> None:
    layers = list(dict.fromkeys(s.layer for s in _steps(ctx, _last(ctx))))
    assert layers == ["model", "prompt", "harness", "environment"]


@then("the planner's dossier says Jun's model was settled in learning loop 1")
def dossier(ctx: Ctx) -> None:
    planned = ctx.payloads(_last(ctx), LoopPlanned)[-1]
    assert (
        "Jun's model: Gemma 4 E4B, low reasoning, settled in learning loop 1 (adopted); it is "
        "not screened again."
    ) in planned.dossier
    assert planned.dossier[0].endswith("at its steps in order: context, harness and environment.")


# --- B144.15 ---------------------------------------------------------------------------------


@then(parsers.parse('the harness step was asked for settings only, its label reading "{label}"'))
def settings_only(ctx: Ctx, label: str) -> None:
    asked = [a for a in ctx.asks if a.layer == "harness"]
    assert asked
    assert all(a.settings_only for a in asked)
    assert not any(a.settings_only for a in ctx.asks if a.layer == "prompt")
    harness = next(s for s in _steps(ctx, _last(ctx)) if s.layer == "harness")
    assert harness.label == label


# --- B144.17 ---------------------------------------------------------------------------------


@then("loops 1 to 4 each took another agent and adopted nothing, and no loop recorded a stop")
def no_stop(ctx: Ctx) -> None:
    ends = [ctx.payloads(number, AgentLoopFinished)[-1] for number in (1, 2, 3, 4)]
    assert all(e.nothing_adopted for e in ends)
    assert len({e.agent for e in ends}) == 4
    for number in (1, 2, 3, 4):
        assert not ctx.payloads(number, ChainStopped), number


@then(parsers.parse("no learning step ran in loop {number:d}"))
def no_learning_step(ctx: Ctx, number: int) -> None:
    assert not _steps(ctx, number)
    assert not ctx.payloads(number, AgentLoopFinished)


@then(
    parsers.parse(
        "loops {first:d} and {second:d} end at once, saying the chain stopped before learning "
        "loop {stopped:d}"
    )
)
def end_at_once(ctx: Ctx, first: int, second: int, stopped: int) -> None:
    for number in (first, second):
        assert not ctx.payloads(number, LabStepped)
        assert not ctx.payloads(number, ScenariosRan)
        assert ctx.payloads(number, LabStopped)[-1].text.startswith(
            f"the chain stopped before learning loop {stopped}: "
        )


@then("every loop's end appends the experiment memory")
def memory_each(ctx: Ctx) -> None:
    for number in (1, 2, 3):
        assert ctx.payloads(number, MemoryUpdated), number
    first = ctx.payloads(1, MemoryUpdated)[-1]
    chosen = ctx.payloads(1, AgentLoopFinished)[-1].agent
    assert next(m for m in first.agents if m.agent == chosen).loops == (1,)


@then("the loop records that the chain stops because no agent is open")
def no_open_last(ctx: Ctx) -> None:
    no_open(ctx, _last(ctx))


@then(parsers.parse("loop {number:d} records that the chain stops because no agent is open"))
def no_open(ctx: Ctx, number: int) -> None:
    stopped = ctx.payloads(number, ChainStopped)[-1]
    assert stopped.reason == "no_open_agent"
    assert stopped.text.startswith("the chain stops: no agent is open")
    assert ctx.payloads(number, AgentsRanked)[-1].chosen is None


# --- B144.18 ---------------------------------------------------------------------------------


@then(
    parsers.parse(
        "the loop records that the chain stops for the deadline, with {minutes:d} minutes left"
    )
)
def deadline_stop(ctx: Ctx, minutes: int) -> None:
    stopped = ctx.payloads(1, ChainStopped)[-1]
    assert stopped.reason == "deadline"
    assert stopped.minutes_left == minutes
    assert ctx.until is not None
    assert ctx.until in stopped.text
    assert not _steps(ctx, 1)


@then("its plan records the deadline")
def plan_deadline(ctx: Ctx) -> None:
    assert ctx.payloads(1, LabPlanned)[-1].until == ctx.until


@then("loop 1 takes Jun")
def takes_jun(ctx: Ctx) -> None:
    assert not ctx.payloads(1, ChainStopped)
    assert ctx.payloads(1, AgentLoopFinished)[-1].agent == "jun"


# --- B144.19 ---------------------------------------------------------------------------------


def _checkpoints(ctx: Ctx, number: int) -> list[ScenariosRan]:
    return [r for r in ctx.payloads(number, ScenariosRan) if r.purpose == "checkpoint"]


@then(parsers.parse("loop {number:d} plays the evaluation layout once and no other loop plays it"))
def final_after_stop(ctx: Ctx, number: int) -> None:
    found = _checkpoints(ctx, number)
    assert len(found) == 1
    assert found[0].layout == "evaluation"
    for other in range(1, len(ctx.logs) + 1):
        if other != number:
            assert not _checkpoints(ctx, other), other


@then("loop 1 plays the evaluation layout once, after its loop ended")
def final_last_seed(ctx: Ctx) -> None:
    found = _checkpoints(ctx, 1)
    assert len(found) == 1
    order = [type(e.payload).__name__ for e in ctx.loop(1)]
    played = max(
        i for i, e in enumerate(ctx.loop(1))
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "checkpoint"
    )  # fmt: skip
    assert order.index("AgentLoopFinished") < played


# --- B144.30 ---------------------------------------------------------------------------------


@then(
    "each loop's steps are models, context, harness and environment, in that order, all for its "
    "agent"
)
def every_loop_four_steps(ctx: Ctx) -> None:
    for number in range(1, len(ctx.logs) + 1):
        end = ctx.payloads(number, AgentLoopFinished)[-1]
        steps = _steps(ctx, number)
        assert {s.agent for s in steps} == {end.agent}
        assert list(dict.fromkeys(s.layer for s in steps)) == [
            "model", "prompt", "harness", "environment"
        ]  # fmt: skip
        assert {s.step for s in steps} == set(end.steps)


@then(
    parsers.parse("loop {number:d} plays no step after its loop ended, only the final checkpoint")
)
def nothing_after(ctx: Ctx, number: int) -> None:
    events = [e.payload for e in ctx.loop(number)]
    ended = next(i for i, e in enumerate(events) if isinstance(e, AgentLoopFinished))
    later = events[ended + 1 :]
    assert not [e for e in later if isinstance(e, LabStepped)]
    played = [e for e in later if isinstance(e, ScenariosRan)]
    assert [(r.purpose, r.layout) for r in played] == [("checkpoint", "evaluation")]


@given("an earlier loop after which every store was remembered as barren")
def earlier_all_barren(ctx: Ctx) -> None:
    _prior(ctx, MemoryUpdated(loop=1, barren_stores=tuple(dict.fromkeys(STORES.values()))))


@then("the loop's environment step searched its agent's store")
def searched_own(ctx: Ctx) -> None:
    number = _last(ctx)
    end = ctx.payloads(number, AgentLoopFinished)[-1]
    environment = [s for s in _steps(ctx, number) if s.layer == "environment"]
    assert environment
    assert {s.agent for s in environment} == {end.agent}
    assert any(a.layer == "environment" for a in ctx.asks)


@then("the memory after it records that store as barren")
def barren_recorded(ctx: Ctx) -> None:
    number = _last(ctx)
    end = ctx.payloads(number, AgentLoopFinished)[-1]
    environment = next(s for s in _steps(ctx, number) if s.layer == "environment")
    assert environment.outcome == "nothing_proposed"
    memory = ctx.payloads(number, MemoryUpdated)[-1]
    assert STORES[end.agent] in memory.barren_stores


# --- B144.23 ---------------------------------------------------------------------------------


@then(
    'the context step records "nothing proposed: the lab runner could not answer" with its '
    "reason, after waiting 180 seconds"
)
def lab_runner_context(ctx: Ctx) -> None:
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt")
    assert context.outcome == "nothing_proposed"
    assert context.reasons[0] == f"nothing proposed: the lab runner could not answer ({UNANSWERED})"
    assert ctx.sleeps[0] == 180.0


@then(
    "the harness step still ran, waiting 180 seconds too, and the loop counts as one that "
    "adopted nothing"
)
def lab_runner_harness(ctx: Ctx) -> None:
    harness = next(s for s in _steps(ctx, 1) if s.layer == "harness")
    assert harness.outcome == "nothing_proposed"
    assert ctx.sleeps == [180.0, 180.0]
    end = ctx.payloads(1, AgentLoopFinished)[-1]
    assert end.nothing_adopted
    assert "nothing proposed: the lab runner could not answer" in end.finding


@then(
    "the context step was recorded as failed with the defect, and the loop went on to its "
    "harness and environment steps"
)
def failed_and_on(ctx: Ctx) -> None:
    context = [s for s in _steps(ctx, 1) if s.layer == "prompt"]
    assert [s.outcome for s in context] == ["failed"]
    assert context[0].reasons[0] == "the learner failed: KeyError: 'instructions'"
    later = {s.layer for s in _steps(ctx, 1) if s.step > context[0].step}
    assert {"harness", "environment"} <= later, later
    assert ctx.payloads(1, AgentLoopFinished)


@then("nothing waited for a person")
def nothing_waited(ctx: Ctx) -> None:
    assert not ctx.interrupted
    assert ctx.sleeps == []
    assert not ctx.payloads(1, LabInterrupted)


@then("neither step asked its learners again after the lab runner could not answer (B144.31)")
def no_more_asks(ctx: Ctx) -> None:
    for layer in ("prompt", "harness"):
        asked = [a for a in ctx.asks if a.layer == layer]
        assert len(asked) == 2, layer
        assert {a.attempt for a in asked} == {1}, layer
    assert not [p for p in ctx.payloads(1, AttemptProposed) if p.layer in ("prompt", "harness")]


# --- B144.31 ---------------------------------------------------------------------------------


@given(parsers.parse("learners that propose no change at the context step {count:d} time"))
@given(parsers.parse("learners that propose no change at the context step {count:d} times"))
def no_change(ctx: Ctx, count: int) -> None:
    ctx.failures = {"prompt": [NO_CHANGE] * count}


@given("learners that propose no change at the context step 2 times, then crash")
def no_change_then_crash(ctx: Ctx) -> None:
    ctx.failures = {"prompt": [NO_CHANGE, NO_CHANGE, CRASH]}


@when("it runs 1 memory loop on the synthetic world, crashing once, and the loop runs again")
def crash_and_resume(ctx: Ctx) -> None:
    loaded = ctx.loaded(1)
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "runs-resumed", run_id, 0)

    def runner() -> LabRunner:
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world, earlier_logs=()
        )
        return LabRunner(
            store=store, loaded=loaded, seed=0,
            executor=Watched(inner, ctx.failures, ctx.asks, ctx.unguarded),  # type: ignore[arg-type]
            synthetic=True, sleep=ctx.sleeps.append,
        )  # fmt: skip

    with pytest.raises(RuntimeError, match="the control process stopped"):
        runner().run()
    runner().run()
    ctx.logs = [(run_id, store.read())]


@then(
    "the context step's asks were 1, 2, 3 and then 3 again, each refusal recorded once, and its "
    "change screened"
)
def resumed(ctx: Ctx) -> None:
    asked = [a.attempt for a in ctx.asks if a.layer == "prompt"]
    assert asked == [1, 2, 3, 3]
    proposed = _proposed(ctx, "prompt")
    assert [(p.attempt, p.candidate is None) for p in proposed] == [
        (1, True), (2, True), (3, False)
    ]  # fmt: skip
    context = [s for s in _steps(ctx, 1) if s.layer == "prompt"]
    assert len(context) == 1
    assert context[0].screen is not None
    assert context[0].attempt == 3


@given("a coding agent that submits no plugin at the harness step's first ask")
def no_plugin(ctx: Ctx) -> None:
    ctx.failures = {"harness": [NO_PLUGIN]}


def _proposed(ctx: Ctx, layer: str) -> list[AttemptProposed]:
    return [p for p in ctx.payloads(1, AttemptProposed) if p.layer == layer]


@then(
    "the context step asked its learners 3 times, recorded as attempts 1, 2 and 3 that proposed "
    "nothing"
)
def asked_three(ctx: Ctx) -> None:
    asked = [a for a in ctx.asks if a.layer == "prompt"]
    assert [a.attempt for a in asked] == [1, 2, 3]
    assert len({a.step for a in asked}) == 1
    proposed = _proposed(ctx, "prompt")
    assert [(p.attempt, p.candidate) for p in proposed] == [(1, None), (2, None), (3, None)]
    assert len({p.step for p in proposed}) == 1


@then("the context step records nothing proposed, its reasons naming each of the 3 refusals")
def every_refusal(ctx: Ctx) -> None:
    context = [s for s in _steps(ctx, 1) if s.layer == "prompt"]
    assert len(context) == 1
    step = context[0]
    assert step.outcome == "nothing_proposed"
    assert step.screen is None
    assert step.reasons == tuple(
        f"refused before its screen, ask {n} of 3: the playbook: no operation, ask {n}"
        for n in (1, 2, 3)
    )
    end = ctx.payloads(1, AgentLoopFinished)[-1]
    assert "nothing proposed in 3 asks" in end.finding


@then("the learners' later asks read why the earlier ones proposed nothing")
def later_asks_read(ctx: Ctx) -> None:
    asked = [a for a in ctx.asks if a.layer == "prompt"]
    said = "this step's ask 1 proposed nothing: the playbook: no operation, ask 1"
    assert said not in asked[0].earlier
    assert said in asked[1].earlier
    assert said in asked[2].earlier
    assert "this step's ask 2 proposed nothing: the playbook: no operation, ask 2" in (
        asked[2].earlier
    )


@then(
    "the context step asked its learners 2 times and screened the second ask's change, adopting it"
)
def second_ask(ctx: Ctx) -> None:
    asked = [a for a in ctx.asks if a.layer == "prompt"]
    assert [a.attempt for a in asked] == [1, 2]
    proposed = _proposed(ctx, "prompt")
    assert [p.attempt for p in proposed] == [1, 2]
    assert proposed[0].candidate is None
    assert proposed[1].candidate is not None
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt")
    assert context.attempt == 2
    assert context.outcome in ("promoted", "promoted_efficiency")
    screened = [r for r in ctx.payloads(1, ScreenRan) if r.step == context.step]
    assert screened
    assert {r.attempt for r in screened} == {2}


@then("the harness step's first ask allowed a plugin and its second asked for settings only")
def settings_after_plugin(ctx: Ctx) -> None:
    asked = [a for a in ctx.asks if a.layer == "harness"]
    assert [(a.attempt, a.settings_only) for a in asked] == [(1, False), (2, True)]
    harness = next(s for s in _steps(ctx, 1) if s.layer == "harness")
    assert harness.screen is not None
    assert harness.label == "new harness settings"


# --- B144.2 ----------------------------------------------------------------------------------


@given("the memory experiment's workspace on a stack")
def on_a_stack(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.tmp / "data"))
    monkeypatch.setenv("HABITAT_GATEWAY_URL", "http://gateway:4000")


@when("it is submitted with a deadline 30 minutes from now")
def submit_soon(ctx: Ctx) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    ctx.until = datetime.fromtimestamp(datetime.now(UTC).timestamp() + 30 * 60, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    result = CliRunner().invoke(
        cli.app,
        ["jobs", "submit", "experiment", NAME, "--workspace", str(ctx.root), "--profile",
         "workstation_fast", "--until", ctx.until],
    )  # fmt: skip
    ctx.result = (result.exit_code, result.output)


@then("it is refused naming the deadline, and nothing is queued")
def refused_soon(ctx: Ctx) -> None:
    from habitat_control.shell.jobstore import job_store

    code, output = ctx.result
    assert code == 2, output
    assert f"refused: the deadline {ctx.until} leaves" in output
    assert "need 66" in output
    assert job_store(ctx.tmp / "data").read() == ()


@then("a loop's job with a deadline runs its seed with that deadline")
def job_argv() -> None:
    from habitat_core.jobs import LabJob, argv, make_job
    from habitat_sdk.workspace import load_workspace

    from .fake_services import REFERENCE

    loaded = load_workspace(REFERENCE)
    assert not isinstance(loaded, tuple)
    job = make_job(
        LabJob(experiment=NAME, seed=2, until="2026-10-27T04:45:00Z"), workspace=loaded,
        workspace_path="/workspace", profile="workstation_fast", direct=False, salt="s",
    )  # fmt: skip
    line = argv(job)
    assert line[line.index("--until") + 1] == "2026-10-27T04:45:00Z"
    plain = LabJob(experiment=NAME, seed=2)
    assert "until" not in plain.model_dump(mode="json")


# --- B144.11 ---------------------------------------------------------------------------------


@given("an earlier loop that found Jun's failure point not measurable at one decision")
def earlier_unmeasurable(ctx: Ctx) -> None:
    # The synthetic baseline's visit of the shopping trip at the Shop, its action 4.
    marked = AgentMemory(
        agent="jun", store="retail", settled_loop=1, settled_how="kept", loops=(1,),
        unmeasurable=("baseline-shopping_trip-0#4",),
    )  # fmt: skip
    _prior(ctx, MemoryUpdated(loop=1, agents=(marked,)))


@then("the loop does not take Jun, ranking it set aside as not measurable at its failures")
def not_jun(ctx: Ctx) -> None:
    ranked = ctx.payloads(_last(ctx), AgentsRanked)[-1]
    assert ranked.chosen not in (None, "jun")
    jun = next(r for r in ranked.ranks if r.agent == "jun")
    assert jun.failures == 1
    assert jun.set_aside
    assert jun.why.startswith("not measurable at its failures")


@given("Jun has no decision it got right to guard in any run of the experiment")
def jun_unguarded(ctx: Ctx) -> None:
    ctx.unguarded = frozenset({"jun"})


@then("the loop does not take Jun, ranking it set aside with no decision it got right to guard")
def not_jun_unguarded(ctx: Ctx) -> None:
    ranked = ctx.payloads(_last(ctx), AgentsRanked)[-1]
    assert ranked.chosen not in (None, "jun")
    jun = next(r for r in ranked.ranks if r.agent == "jun")
    assert jun.failures == 1
    assert jun.set_aside
    assert jun.why == "set aside: no decision it got right to guard"


@given("an environment designer that finds no variant in the band")
def no_variant(ctx: Ctx) -> None:
    ctx.failures = {"environment": [REFUSED]}


# --- B144.32 ---------------------------------------------------------------------------------


@given("an environment search for Jun that keeps no variant in its band")
def jun_nearest(ctx: Ctx) -> None:
    ctx.world = replace(ctx.world, environment_band={"jun": "nearest"})


@given("an environment search for Jun that finds no usable variant")
def jun_no_usable(ctx: Ctx) -> None:
    ctx.world = replace(ctx.world, environment_band={"jun": "none"})


@then("the environment step asked its search for the nearest variant outside the band")
def asked_nearest(ctx: Ctx) -> None:
    asked = [a for a in ctx.asks if a.layer == "environment"]
    assert asked
    assert all(a.nearest_outside_band for a in asked)
    assert not any(a.nearest_outside_band for a in ctx.asks if a.layer != "environment")


@then(parsers.parse('it screened a change labelled "{label}", its kept lines saying so'))
def screened_outside(ctx: Ctx, label: str) -> None:
    environment = next(s for s in _steps(ctx, 1) if s.layer == "environment")
    assert environment.label == label
    assert environment.screen is not None
    proposed = next(p for p in _proposed(ctx, "environment") if p.candidate is not None)
    assert any("outside the band of learnability" in line for line in proposed.lines)


@then(
    "the environment step records nothing proposed after 3 asks, each saying the search found no "
    "usable variant"
)
def no_usable(ctx: Ctx) -> None:
    environment = next(s for s in _steps(ctx, 1) if s.layer == "environment")
    assert environment.outcome == "nothing_proposed"
    assert environment.reasons == tuple(
        f"refused before its screen, ask {n} of 3: the search found no usable variant"
        for n in (1, 2, 3)
    )


@then("the memory after the loop records the Shop as barren")
def shop_barren(ctx: Ctx) -> None:
    assert "retail" in ctx.payloads(1, MemoryUpdated)[-1].barren_stores


@then(
    'a kept variant outside the band reads "outside the band of learnability" in the learners\' '
    "lines, one inside it does not"
)
def kept_lines() -> None:
    from habitat_core.environment import CustomerVariant, EnvVariant

    from habitat_control.shell.lab_stack import search_kept

    variant = EnvVariant(department="retail", task_id="22", customer=CustomerVariant(patience=6))
    assert search_kept([variant], outside=True) == (
        "the environment search kept a variant of task 22 outside the band of learnability: 0 "
        "setup calls, customer patience 6",
    )
    assert search_kept([variant], outside=False) == (
        "the environment search kept a variant of task 22: 0 setup calls, customer patience 6",
    )


@then(
    "a search asked for the nearest that kept nothing says it found no usable variant, one not "
    "asked says none was in the band"
)
def refusals() -> None:
    from habitat_control.shell.lab_stack import search_refusal

    assert search_refusal(nearest=True) == "the search found no usable variant"
    assert search_refusal(nearest=False) == (
        "the search found no variant in the band of learnability"
    )


# --- B144.33 ---------------------------------------------------------------------------------

WRITING = ("prompt", "harness", "environment")


@then('the loop\'s agent has no located failure and no step of it says "nothing to write for"')
def no_failure_writes(ctx: Ctx) -> None:
    end = ctx.payloads(1, AgentLoopFinished)[-1]
    assert end.failures == ()
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert all(v.outcome == "pass" for j in start.journeys for v in j.visits)
    steps = _steps(ctx, 1)
    assert [layer for layer in dict.fromkeys(s.layer for s in steps) if layer in WRITING] == list(
        WRITING
    )
    for step in steps:
        assert step.label != "nothing to write for"
        assert not any("nothing to write for" in r for r in step.reasons)


@then(
    "its context, harness and environment steps each asked its learners to keep its decisions "
    "that went right and make it faster"
)
def asked_to_keep(ctx: Ctx) -> None:
    agent = ctx.payloads(1, AgentLoopFinished)[-1].agent
    for layer in WRITING:
        asked = [a for a in ctx.asks if a.layer == layer]
        assert asked, layer
        for ask in asked:
            assert ask.focus.startswith(
                f"keep {agent.title()}'s decisions that went right and make it faster"
            ), ask.focus
            assert ask.hypothesis, layer
            assert ask.screened_at
            assert all(line.startswith("canary in ") for line in ask.screened_at)


@then("each of those steps screened a change at the agent's canaries only")
def screened_canaries(ctx: Ctx) -> None:
    for layer in WRITING:
        step = next(s for s in _steps(ctx, 1) if s.layer == layer)
        assert step.screen is not None, layer
        assert step.screen.points
        assert not any(p.failure for p in step.screen.points)


@then(
    "the loop's plan and dossier say its changes keep its decisions that went right and make it "
    "faster"
)
def plan_says(ctx: Ctx) -> None:
    planned = ctx.payloads(1, LoopPlanned)[-1]
    assert planned.source == "fixed"
    assert "has no located failure" in planned.summary
    assert "keeps its decisions that went right and makes it faster" in planned.summary
    assert len(planned.hypotheses) == 3
    assert planned.dossier[-1] == (
        "The context, harness and environment steps each write one change that keeps this "
        "agent's decisions that went right and makes it faster; each is measured at its "
        "canaries."
    )


# --- B144.38 ---------------------------------------------------------------------------------


@then(
    "each writing step's ask names Jun's failure point and canaries with their visits, the "
    "failure point first"
)
def asks_name_points(ctx: Ctx) -> None:
    for layer in WRITING:
        asked = [a for a in ctx.asks if a.layer == layer]
        assert asked, layer
        for ask in asked:
            lines = ask.screened_at
            assert lines[0] == (
                "failure point in the shopping trip, at the Shop: synthetic: went wrong at "
                "action 4, a missing write"
            ), lines
            assert len(lines) >= 2
            assert all(line.startswith("canary in ") for line in lines[1:])
            assert "decided at action" in lines[1]


# --- B144.37 ---------------------------------------------------------------------------------


@then(
    "the loop's dossier holds Jun's failed visit's turns before its located decision, after its "
    "located sentence"
)
def dossier_turns(ctx: Ctx) -> None:
    planned = ctx.payloads(1, LoopPlanned)[-1]
    lines = list(planned.dossier)
    located = next(i for i, line in enumerate(lines) if line.startswith("the shopping trip: "))
    assert "at Jun, synthetic: went wrong at action 4, a missing write" in lines[located]
    head = next(
        i for i, line in enumerate(lines)
        if line == "Jun's failed visit in the shopping trip, at the Shop: the 6 turns before its "
        "located decision (action 4):"
    )  # fmt: skip
    assert head > located
    turns = lines[head + 1 : head + 7]
    assert turns[0] == "- customer: synthetic: I need help at the Shop with task 22."
    assert turns[1] == '- agent calls synthetic_lookup({"task": "22"})'
    assert turns[2] == "- result: synthetic: []"
    assert all(len(t) <= 302 for t in turns)
    assert not lines[head + 7].startswith("- ")


# --- Design note 154 §1: the starting checkpoint ------------------------------------------------


@given("a spec whose checkpoint is off")
def checkpoint_off(ctx: Ctx) -> None:
    ctx.checkpoint = False


@then(
    "loop 1 recorded the starting checkpoint on the evaluation layout with its start's "
    "configuration, before ranking the agents"
)
def starting_checkpoint(ctx: Ctx) -> None:
    events = [e.payload for e in ctx.loop(1)]
    played = [e for e in events if isinstance(e, ScenariosRan)]
    start = next(r for r in played if r.purpose == "start")
    found = [r for r in played if r.purpose == "starting_checkpoint"]
    assert len(found) == 1
    assert found[0].layout == "evaluation"
    assert found[0].config == start.config
    assert found[0].journeys
    ranked = next(i for i, e in enumerate(events) if isinstance(e, AgentsRanked))
    assert events.index(found[0]) < ranked


@then(parsers.parse("loop {number:d} played no starting checkpoint"))
def no_starting_checkpoint(ctx: Ctx, number: int) -> None:
    played = ctx.payloads(number, ScenariosRan)
    assert not [r for r in played if r.purpose == "starting_checkpoint"]


# --- Design note 154 §3 (B154.6): the chain stops for nothing measurable ------------------------

DEV_KEYS = tuple(
    f"{scenario}/{store}/{kind}"
    for scenario, visits in LAYOUTS["scenarios"].items()
    for store, _, _, failing, kind in visits
    if failing == "dev"
)


@given("a chain of memory loops where every visit passes but Dev's, which no arm answers right")
def only_dev_fails(ctx: Ctx) -> None:
    base = {key: (-12.0 if key[1] == "airline" else 12.0) for key in DEFAULT_SCENARIO_WORLD.base}
    ctx.world = ScenarioWorld(base=base, attempts=QUIET, options=WORSE_OPTIONS)


@given("an earlier loop that settled every agent's model and found Dev's failure not measurable")
def earlier_dev_unmeasurable(ctx: Ctx) -> None:
    agents = tuple(
        AgentMemory(
            agent=a, store=s, settled_loop=1, settled_how="kept", loops=(1,),
            unmeasurable_failures=DEV_KEYS if a == "dev" else (),
        )
        for a, s in STORES.items()
    )  # fmt: skip
    _prior(ctx, MemoryUpdated(loop=1, agents=agents))


@then(parsers.parse("loop {number:d} records that the chain stops because nothing is measurable"))
def nothing_measurable(ctx: Ctx, number: int) -> None:
    stopped = ctx.payloads(number, ChainStopped)[-1]
    assert stopped.reason == "nothing_measurable"
    assert stopped.text.startswith("the chain stops: nothing measurable")
    ranked = ctx.payloads(number, AgentsRanked)[-1]
    assert ranked.chosen is None
    dev = next(r for r in ranked.ranks if r.agent == "dev")
    assert dev.set_aside
    assert dev.why.startswith("not measurable at its failures")


# --- Design note 154 §6 (B154.10, B154.21): what was refused --------------------------------------

REFUSED_PLAYBOOK = piece_id("context", 0.0, 0.0, "refused-playbook")


def _refused_prior(ctx: Ctx, layer: LabLayer) -> None:
    jun = _settled_jun().model_copy(
        update={
            "refused": (
                RefusedCandidate(
                    layer=layer, loop=1, label="a new playbook", key=REFUSED_PLAYBOOK, wins=5,
                    losses=2,
                ),
            )
        }
    )  # fmt: skip
    _prior(ctx, MemoryUpdated(loop=1, agents=(jun,), next="jun"))


@given("an earlier loop that settled Jun's model and refused a playbook for Jun at its screen")
def refused_playbook(ctx: Ctx) -> None:
    _refused_prior(ctx, "prompt")


@given(
    "an earlier loop that settled Jun's model and refused that piece for Jun at its harness step"
)
def refused_elsewhere(ctx: Ctx) -> None:
    _refused_prior(ctx, "harness")


@given("Jun's learners propose that playbook again first")
def proposes_again(ctx: Ctx) -> None:
    ctx.proposed = {"jun": [REFUSED_PLAYBOOK]}


def _context_asks(ctx: Ctx) -> list[AttemptAsk]:
    return [a for a in ctx.asks if a.layer == "prompt"]


@then(
    "the context step's asks named the refused playbook to the learners as refused in learning "
    "loop 1"
)
def named_refused(ctx: Ctx) -> None:
    asks = _context_asks(ctx)
    assert asks
    for ask in asks:
        assert any(
            line.startswith("refused in learning loop 1: a new playbook (won 5, lost 2")
            for line in ask.avoid
        ), ask.avoid


@then(
    "the playbook was not screened again: its ask is recorded as identical to the refused one, "
    "and the learners were asked again"
)
def not_screened(ctx: Ctx) -> None:
    screened = [r.candidate for r in ctx.payloads(2, ScreenRan)]
    assert all(REFUSED_PLAYBOOK not in str(c.model_dump()) for c in screened)
    refused = [
        p for p in ctx.payloads(2, AttemptProposed) if p.layer == "prompt" and p.candidate is None
    ]
    assert refused
    assert refused[0].refused is not None
    assert refused[0].refused.startswith("identical to the candidate refused in learning loop 1")
    assert len(_context_asks(ctx)) >= 2


@then("the playbook was screened in the context step")
def screened(ctx: Ctx) -> None:
    found = [r.candidate for r in ctx.payloads(2, ScreenRan)]
    assert any(REFUSED_PLAYBOOK in str(c.model_dump()) for c in found)


# --- Design note 154 §4 (B154.7): sequential screens ---------------------------------------------


@given("a spec whose screens are sequential")
def sequential_spec(ctx: Ctx) -> None:
    ctx.sequential = True


@then(
    "Jun's context step was adopted on a sequential screen of a multiple of five asks a point, "
    "fewer than twenty"
)
def adopted_sequentially(ctx: Ctx) -> None:
    steps = [
        s for s in ctx.payloads(1, LabStepped)
        if s.agent == "jun" and s.layer == "prompt" and s.screen is not None
    ]  # fmt: skip
    assert steps
    verdict = steps[-1].screen
    assert verdict is not None
    assert steps[-1].outcome == "promoted"
    assert verdict.sequential
    assert verdict.asks % 5 == 0
    assert verdict.asks < 20


@then("every screen of the loop says it was sequential")
def all_sequential(ctx: Ctx) -> None:
    screened = [s.screen for s in ctx.payloads(1, LabStepped) if s.screen is not None]
    assert screened
    assert all(v.sequential for v in screened)


# --- Design note 154 §2 (B154.3, B154.23): three plays ------------------------------------------


@given("a spec with three plays")
def three_plays(ctx: Ctx) -> None:
    ctx.plays = 3


@then(
    "loop 1 recorded two more plays of its start and two more of its run after the adoption, "
    "each of every journey"
)
def recorded_plays(ctx: Ctx) -> None:
    found = {p.purpose: p for p in ctx.payloads(1, PlaysRecorded) if p.layout == "scenarios"}
    # Design note 155 §4: the checkpoints' plays are of the evaluation layout (B155.7).
    assert set(found) == {"start", "after"}, set(found)
    played = ctx.payloads(1, ScenariosRan)
    for purpose, record in found.items():
        first = next(r for r in played if r.purpose == purpose)
        assert len(record.plays) == 2
        for play in record.plays:
            assert [j.scenario for j in play] == [j.scenario for j in first.journeys]


@then("loop 2's start copied loop 1's plays after the adoption")
def copied_plays(ctx: Ctx) -> None:
    after = next(p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "after")
    start = [p for p in ctx.payloads(2, PlaysRecorded) if p.purpose == "start"]
    assert len(start) == 1
    assert start[0].plays == after.plays
    assert start[0].source == ctx.logs[0][0]


@then("the ranking of loop 2 read every play of its start, its failures counted on the first")
def ranked_every_play(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(2, ScenariosRan) if r.purpose == "start")
    after = [r for r in ctx.payloads(1, ScenariosRan) if r.purpose in ("after", "repeat")][-1]
    assert start.journeys == after.journeys
    ranked = ctx.payloads(2, AgentsRanked)[-1]
    assert sum(r.failures for r in ranked.ranks) == sum(
        1 for j in start.journeys for v in j.visits if v.failure is not None
    )
    # Design note 156 §1 (B156.4): each agent's failures over every play of the start.
    more = next(p for p in ctx.payloads(2, PlaysRecorded) if p.purpose == "start").plays
    plays = (start.journeys, *more)
    for rank in ranked.ranks:
        if not rank.set_aside:
            over = sum(p.plays for p in failure_patterns(plays, rank.agent))
            assert rank.over_plays == over, (rank.agent, rank.over_plays, over)


@then("loop 1 recorded no plays")
def no_plays(ctx: Ctx) -> None:
    assert not ctx.payloads(1, PlaysRecorded)


# --- Design note 155 (B155.1, B155.3 to B155.5, B155.7): the gate and the checkpoints' plays -----

# Dev fails at the shopping trip and the cancelled trip (its primary scenario) and passes abroad
# (its side scenario, so its canary is there); the start never answers right at its failures.
DEV_FAILS = {
    **dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 12.0),
    ("shopping_trip", "airline"): -12.0,
    ("cancelled_trip", "airline"): -12.0,
}


def _dev_world(ctx: Ctx, context: tuple[float, float]) -> None:
    ctx.world = ScenarioWorld(
        base=DEV_FAILS, attempts={**QUIET, ("dev", "prompt"): context}, options=WORSE_OPTIONS,
        failure_lean={"dev": -12.0},
    )  # fmt: skip


@given(
    "a chain of memory loops where only Dev fails, no model option and no start answers right at "
    "Dev's failures, and a context change fixes them"
)
def dev_fixed_by_context(ctx: Ctx) -> None:
    _dev_world(ctx, (12.0, 0.0))


@given("a chain of memory loops where only Dev fails, and no arm answers right at Dev's failures")
def dev_blind(ctx: Ctx) -> None:
    _dev_world(ctx, (0.0, 0.0))


@given(
    "a chain of memory loops where only Dev fails, no arm answers right at Dev's failures, and a "
    "context change breaks Dev's canaries"
)
def dev_breaks(ctx: Ctx) -> None:
    _dev_world(ctx, (0.0, -6.0))


@given("a spec whose screens are sequential, with one variant a change")
def sequential_one_variant(ctx: Ctx) -> None:
    ctx.sequential = True
    ctx.variants = 1


@given("learners that propose no change at any writing step")
def no_change_anywhere(ctx: Ctx) -> None:
    ctx.failures = {layer: [NO_CHANGE] * 3 for layer in ("prompt", "harness", "environment")}


def _dev_steps(ctx: Ctx, layer: LabLayer, number: int = 1) -> list[LabStepped]:
    return [s for s in _steps(ctx, number) if s.agent == "dev" and s.layer == layer]


@then("loop 1 takes Dev and its models step marks no point not measurable")
def models_marks_nothing(ctx: Ctx) -> None:
    assert ctx.payloads(1, AgentsRanked)[-1].chosen == "dev"
    models = [s for s in _dev_steps(ctx, "model") if s.screen is not None]
    assert models, "the models step screened"
    for step in models:
        assert step.screen is not None
        assert step.screen.unmeasurable == ()
        assert not step.screen.positive
        assert step.screen.reason.startswith("no option was right at its decisions")


@then("Dev's context step screened at Dev's failure points and was adopted")
def context_adopted(ctx: Ctx) -> None:
    screened = [s for s in _dev_steps(ctx, "prompt") if s.screen is not None]
    assert screened, [s.label for s in _dev_steps(ctx, "prompt")]
    assert sum(1 for p in screened[0].screen.points if p.failure) == 2  # type: ignore[union-attr]
    assert any(s.outcome == "promoted" for s in screened)


@then("Dev's context step screened at Dev's failure points and judged them not measurable")
def context_judged(ctx: Ctx) -> None:
    screened = [s for s in _dev_steps(ctx, "prompt") if s.screen is not None]
    assert screened, [s.label for s in _dev_steps(ctx, "prompt")]
    verdict = screened[0].screen
    assert verdict is not None
    failures = [p for p in verdict.points if p.failure]
    assert len(failures) == 2
    assert len(verdict.unmeasurable) == 2
    assert verdict.reason.startswith("not measurable at its decisions")


@then(parsers.parse('Dev\'s harness and environment steps record "{label}"'))
def later_skipped(ctx: Ctx, label: str) -> None:
    for layer in ("harness", "environment"):
        steps = _dev_steps(ctx, layer)  # type: ignore[arg-type]
        assert steps
        assert steps[-1].label == label, [s.label for s in steps]
        assert steps[-1].screen is None


def _dev_memory(ctx: Ctx, number: int) -> AgentMemory:
    memory = ctx.payloads(number, MemoryUpdated)[-1]
    return next(m for m in memory.agents if m.agent == "dev")


@then("the memory after loop 1 remembers Dev's failures as not measurable")
def remembered(ctx: Ctx) -> None:
    dev = _dev_memory(ctx, 1)
    assert len(dev.failures) == 2
    assert set(dev.unmeasurable_failures) == set(dev.failures)
    assert len(dev.unmeasurable) == 2


@then("the memory after loop 1 remembers none of Dev's failures as not measurable")
def not_remembered(ctx: Ctx) -> None:
    dev = _dev_memory(ctx, 1)
    assert dev.unmeasurable == ()
    assert dev.unmeasurable_failures == ()
    models = [s for s in _dev_steps(ctx, "model") if s.screen is not None]
    assert models
    assert all(not s.screen.measurable for s in models if s.screen)


@then("the ranking of loop 2 does not set Dev aside as not measurable")
def not_set_aside(ctx: Ctx) -> None:
    ranked = ctx.payloads(2, AgentsRanked)[-1]
    dev = next(r for r in ranked.ranks if r.agent == "dev")
    assert not dev.why.startswith("not measurable"), dev.why
    assert not any(s.reason == "nothing_measurable" for s in ctx.payloads(2, ChainStopped))


@then("Dev's context step stopped its candidates after 5 asks a point")
def stopped_at_five(ctx: Ctx) -> None:
    screened = [s for s in _dev_steps(ctx, "prompt") if s.screen is not None]
    assert screened
    for step in screened:
        assert step.screen is not None
        assert step.screen.sequential
        assert step.screen.asks == 5, step.screen.asks


@then(
    "the start was asked again at Dev's failure points until at least 10 asks, recorded on the "
    "step's verdicts"
)
def topped_up(ctx: Ctx) -> None:
    verdict = next(s for s in _dev_steps(ctx, "prompt") if s.screen is not None).screen
    assert verdict is not None
    failures = {i for i, p in enumerate(verdict.points) if p.failure}
    assert {a.point for a in verdict.topped_up} == failures
    for answer in verdict.topped_up:
        assert answer.asks + verdict.asks >= 10
        assert answer.candidate_right == 0
        assert answer.candidate_classes == ()
        assert len(answer.start_classes) == answer.asks


@then("Dev's context step judged Dev's failure points not measurable")
def judged_after_top_up(ctx: Ctx) -> None:
    verdict = next(s for s in _dev_steps(ctx, "prompt") if s.screen is not None).screen
    assert verdict is not None
    assert len(verdict.unmeasurable) == 2


@then(
    "loop 1 recorded two more plays of the starting checkpoint and two more of the final "
    "checkpoint, each of the evaluation layout"
)
def checkpoint_plays(ctx: Ctx) -> None:
    found = {p.purpose: p for p in ctx.payloads(1, PlaysRecorded)}
    played = ctx.payloads(1, ScenariosRan)
    for purpose in ("starting_checkpoint", "checkpoint"):
        assert purpose in found, set(found)
        record = found[purpose]
        assert record.layout == "evaluation"
        assert len(record.plays) == 2
        first = next(r for r in played if r.purpose == purpose)
        for play in record.plays:
            assert [j.scenario for j in play] == [j.scenario for j in first.journeys]


# --- Design note 156 -------------------------------------------------------------------------

BANK = "cancelled_trip/banking_knowledge"


@given("a chain of memory loops where only the cancelled trip's Bank visit fails")
def only_bank(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("cancelled_trip", "banking_knowledge"): -12.0}, attempts=QUIET,
        options=WORSE_OPTIONS,
    )  # fmt: skip


@given("a spec that names the cancelled trip's Bank visit out of reach")
def bank_out_of_reach(ctx: Ctx) -> None:
    ctx.out_of_reach = {BANK: "the customer cannot run the tool the agent gives it"}


@then("the ranking of loop 1 counts no failure of Fatima's")
def fatima_not_counted(ctx: Ctx) -> None:
    ranked = ctx.payloads(1, AgentsRanked)[-1]
    fatima = next(r for r in ranked.ranks if r.agent == "fatima")
    assert (fatima.failures, fatima.reproducible) == (0, 0)


@then("no screen of loop 1 asked at a point of the Bank's visit")
def no_bank_point(ctx: Ctx) -> None:
    for screened in ctx.payloads(1, ScreenRan):
        assert not any(p.failure and p.department == "banking_knowledge" for p in screened.points)
    for step in _steps(ctx, 1):
        if step.screen is not None:
            assert not any(
                p.failure and p.department == "banking_knowledge" for p in step.screen.points
            )


@then("loop 1's start still counts the Bank's visit as failed")
def bank_still_failed(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    journey = next(j for j in start.journeys if j.scenario == "cancelled_trip")
    assert [v.outcome for v in journey.visits if v.store == "banking_knowledge"] == ["fail"]
    assert journey.outcome == "fail"


@given("a spec with three plays and three visit replays")
def plays_and_replays(ctx: Ctx) -> None:
    ctx.plays = 3
    ctx.visit_replays = 3


@given("a spec with three visit replays")
def replays_only(ctx: Ctx) -> None:
    ctx.visit_replays = 3


@given("a spec with twenty visit replays")
def twenty_replays(ctx: Ctx) -> None:
    ctx.visit_replays = 20


@given("a spec with three plays and twenty visit replays")
def plays_and_twenty(ctx: Ctx) -> None:
    ctx.plays = 3
    ctx.visit_replays = 20


def _replays(ctx: Ctx, number: int, layer: str = "prompt") -> list[VisitsReplayed]:
    return [r for r in ctx.payloads(number, VisitsReplayed) if r.layer == layer]


@then(
    parsers.parse(
        "Jun's context step replayed the shopping trip's Shop visit {k:d} times with the change "
        "and {j:d} times without, and was adopted"
    )
)
def replayed_and_adopted(ctx: Ctx, k: int, j: int) -> None:
    (replayed,) = _replays(ctx, 1)
    assert replayed.agent == "jun"
    assert [(t.scenario, t.store) for t in replayed.targets] == [("shopping_trip", "retail")]
    assert [len(v) for v in replayed.changed] == [k]
    assert [len(v) for v in replayed.unchanged] == [j]
    assert replayed.verdict.adopted
    assert replayed.verdict.wins > replayed.verdict.losses
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "jun")
    assert context.outcome == "promoted"
    assert replayed.verdict.text in context.reasons


@then("loop 1 recorded two more plays of its start and none of its run after the adoption")
def start_plays_only(ctx: Ctx) -> None:
    found = {p.purpose for p in ctx.payloads(1, PlaysRecorded) if p.layout == "scenarios"}
    assert found == {"start"}, found
    assert any(r.purpose == "after" for r in ctx.payloads(1, ScenariosRan))


@given(
    "a chain of memory loops where a context change for Jun helps at its decisions but not on "
    "its visits"
)
def jun_helps_decisions(ctx: Ctx) -> None:
    jun_helps(ctx)
    ctx.world = replace(ctx.world, visit_carry={"jun": 0.0})


@then(
    "Jun's context step was positive at its screen, replayed its visits and was not adopted, its "
    "reasons giving the counts"
)
def replayed_not_adopted(ctx: Ctx) -> None:
    (replayed,) = _replays(ctx, 1)
    assert not replayed.verdict.adopted
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "jun")
    assert context.screen is not None
    assert context.screen.positive
    assert context.outcome == "not_confirmed"
    assert any(r.startswith("on its visits: passed ") for r in context.reasons), context.reasons
    assert replayed.verdict.text.endswith(": not adopted")


@then("loop 1 played no run of the processes after it")
def no_after(ctx: Ctx) -> None:
    assert not any(r.purpose in ("after", "repeat") for r in ctx.payloads(1, ScenariosRan))


@then("loop 1 replayed no visit")
def replayed_none(ctx: Ctx) -> None:
    assert not ctx.payloads(1, VisitsReplayed)
    assert ctx.replayed == []


@given("a learner that crashes the run at the harness step")
def crash_at_harness(ctx: Ctx) -> None:
    ctx.failures = {"harness": [CRASH]}


@when(
    "it runs 1 memory loop on the synthetic world, stopping once right after a step's visit "
    "replays, and the loop runs again"
)
def stop_after_replays(ctx: Ctx) -> None:
    loaded = ctx.loaded(1)
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "runs-replays", run_id, 0, stop_after_replays=True)

    def runner() -> LabRunner:
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world, earlier_logs=()
        )
        return LabRunner(
            store=store, loaded=loaded, seed=0,
            executor=Watched(inner, ctx.failures, ctx.asks, ctx.unguarded,
                             replayed=ctx.replayed),  # type: ignore[arg-type]
            synthetic=True, sleep=ctx.sleeps.append,
        )  # fmt: skip

    with pytest.raises(RuntimeError, match="the control process stopped"):
        runner().run()
    runner().run()
    ctx.logs = [(run_id, store.read())]


@then("Jun's context step's visits were replayed once, and the step adopted once")
def replayed_once(ctx: Ctx) -> None:
    assert len(_replays(ctx, 1)) == 1
    assert len(ctx.replayed) == 1
    context = [s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "jun"]
    assert [s.outcome for s in context] == ["promoted"]


@when(
    "it runs 1 memory loop on the synthetic world on a clock a minute a read, crashing once, and "
    "the loop runs again"
)
def crash_on_clock(ctx: Ctx) -> None:
    loaded = ctx.loaded(1)
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "runs-clocked", run_id, 0)
    ticks = [NOW]

    def clock() -> float:
        ticks[0] += 60.0
        return ticks[0]

    def runner() -> LabRunner:
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world, earlier_logs=()
        )
        return LabRunner(
            store=store, loaded=loaded, seed=0,
            executor=Watched(inner, ctx.failures, ctx.asks, ctx.unguarded),  # type: ignore[arg-type]
            synthetic=True, sleep=ctx.sleeps.append, clock=clock,
        )  # fmt: skip

    with pytest.raises(RuntimeError, match="the control process stopped"):
        runner().run()
    ctx.resumed_at = ticks[0]
    runner().run()
    ctx.logs = [(run_id, store.read())]


@then(
    "loop 1's minutes run from its ranking's clock to its end, the minutes before the crash "
    "included"
)
def minutes_from_ranking(ctx: Ctx) -> None:
    ranked = ctx.payloads(1, AgentsRanked)[-1]
    assert ranked.began is not None
    finished = ctx.payloads(1, AgentLoopFinished)[-1]
    before_crash = (ctx.resumed_at - ranked.began) / 60
    assert before_crash > 1
    assert finished.minutes > before_crash


@given(
    "a chain of memory loops where a context change for Jun helps a lot, each run of the "
    "processes taking 80 minutes"
)
def jun_helps_slowly(ctx: Ctx) -> None:
    jun_helps(ctx)
    ctx.world = replace(ctx.world, processes_seconds=80 * 60.0)


@then(
    "the loop records that the chain stops for the deadline, its words naming the final "
    "checkpoint's 80 minutes"
)
def stopped_for_measured(ctx: Ctx) -> None:
    stopped = ctx.payloads(1, ChainStopped)[-1]
    assert stopped.reason == "deadline"
    assert "the final checkpoint (80)" in stopped.text, stopped.text


@then('of 3 variants written, the second with no change, the third reads " (variant 3 of 3)"')
def third_of_three() -> None:
    assert variant_note(3, 3) == " (variant 3 of 3)"


@then("of 1 variant written it reads nothing")
def one_of_one() -> None:
    assert variant_note(1, 1) == ""


# --- Design note 156, amendment of 7 Dec 2026: a fixed configuration played side by side ------


def _load_with(ctx: Ctx, **fields: object) -> object:
    path = spec_file(ctx.root, "constitution", NAME)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["baseline"] = None
    data.update(fields)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = settings_for(ctx.root, ctx.tmp / "runs")
    return load_layers(path, NAME, models=settings.workspace.models, profile="workstation_fast")


@then("a spec with ten plays and the final checkpoint is refused, naming plays")
def ten_plays_refused(ctx: Ctx) -> None:
    found = _load_with(ctx, plays=10, checkpoint="final")
    assert not isinstance(found, LoadedLab)
    assert "plays" in str(found), found


@then("a spec with ten plays that only plays the checkpoint loads, and one with eleven is refused")
def ten_plays_only(ctx: Ctx) -> None:
    found = _load_with(ctx, plays=10, checkpoint="only")
    assert isinstance(found, LoadedLab), found
    assert found.spec.plays == 10
    eleven = _load_with(ctx, plays=11, checkpoint="only")
    assert not isinstance(eleven, LoadedLab)
    assert "plays" in str(eleven), eleven


@given("a spec that only plays the checkpoint, four times")
def checkpoint_only(ctx: Ctx) -> None:
    ctx.checkpoint = "only"
    ctx.plays = 4


@given("plays that each wait until four are in flight")
def wait_in_flight(ctx: Ctx) -> None:
    ctx.in_flight = 4


@then(
    "loop 1 recorded the starting checkpoint and three more plays of it, each of the evaluation "
    "layout with its start's configuration"
)
def only_plays(ctx: Ctx) -> None:
    played = ctx.payloads(1, ScenariosRan)
    start = next(r for r in played if r.purpose == "start")
    first = [r for r in played if r.purpose == "starting_checkpoint"]
    assert len(first) == 1
    assert first[0].layout == "evaluation"
    assert first[0].config == start.config
    more = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "starting_checkpoint"]
    assert len(more) == 1
    assert more[0].layout == "evaluation"
    assert len(more[0].plays) == 3
    for play in more[0].plays:
        assert [j.scenario for j in play] == [j.scenario for j in first[0].journeys]


@then("loop 1 ranked no agent, asked no learner and played no final checkpoint")
def only_learns_nothing(ctx: Ctx) -> None:
    assert not ctx.payloads(1, AgentsRanked)
    assert not ctx.asks
    assert not [r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "checkpoint"]
    assert not ctx.payloads(1, AgentLoopFinished)


@then(parsers.parse("loop 1 ended, saying it played the checkpoint {times:d} times"))
def only_ended(ctx: Ctx, times: int) -> None:
    stopped = ctx.payloads(1, LabStopped)
    assert stopped, "the run did not end"
    assert stopped[-1].reason == "done"
    assert f"{times} times" in stopped[-1].text, stopped[-1].text


# --- Design note 156, D7: one hypothesis per writing step ---------------------------------------


@then(
    "loop 1 asked its planner for its context, harness and environment steps, in the order the "
    "steps read the hypotheses"
)
def planner_steps(ctx: Ctx) -> None:
    from habitat_control.shell.lab_scenarios import HYPOTHESIS

    assert ctx.plans, "no plan was asked for"
    steps = ctx.plans[0].steps
    assert steps == ("context", "harness", "environment"), steps
    layers: dict[str, LabLayer] = {
        "context": "prompt", "harness": "harness", "environment": "environment",
    }  # fmt: skip
    assert [HYPOTHESIS[layers[s]] for s in steps] == [0, 1, 2]


# --- Design note 156, D8: a failed step is not a layer tried ------------------------------------


@then(
    "the memory after loop 1 holds the agent's harness and environment steps as tried, and not "
    "its failed context step"
)
def failed_not_tried(ctx: Ctx) -> None:
    failed = [s for s in ctx.payloads(1, LabStepped) if s.outcome == "failed"]
    assert failed
    assert {s.layer for s in failed} == {"prompt"}, [s.layer for s in failed]
    agent = failed[0].agent
    memory = ctx.payloads(1, MemoryUpdated)[-1]
    found = next(a for a in memory.agents if a.agent == agent)
    layers = {t.layer for t in found.tried if t.loop == 1}
    assert "prompt" not in layers, found.tried
    assert {"harness", "environment"} <= layers, found.tried


# --- Design note 157: adoption with an error rate -----------------------------------------------


@then(
    parsers.parse(
        "Jun's context step replayed the shopping trip's Shop visit 3 times with the change and 3 "
        'times without, and was not adopted, its reasons reading "{words}"'
    )
)
def three_not_adopted(ctx: Ctx, words: str) -> None:
    (replayed,) = _replays(ctx, 1)
    assert [len(v) for v in replayed.changed] == [3]
    assert not replayed.verdict.adopted
    assert words in replayed.verdict.text, replayed.verdict.text
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "jun")
    assert context.outcome == "not_confirmed"


@given("plays that each wait until three are in flight")
def three_in_flight(ctx: Ctx) -> None:
    ctx.in_flight = 3


@given("plays of the scenarios' layout that each wait until three are in flight")
def three_scenarios_in_flight(ctx: Ctx) -> None:
    ctx.in_flight = 3
    ctx.barrier_layout = "scenarios"


@then("loop 1 recorded the starting checkpoint and the final checkpoint, each with two more plays")
def both_checkpoints(ctx: Ctx) -> None:
    for purpose in ("starting_checkpoint", "checkpoint"):
        assert [r for r in ctx.payloads(1, ScenariosRan) if r.purpose == purpose], purpose
        more = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == purpose]
        assert [len(p.plays) for p in more] == [2], purpose


@given("a chain of memory loops where Dev fails at two visits and his context change fixes both")
def dev_fails_twice(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base={**PASSING, ("cancelled_trip", "airline"): -6.0, ("travel_abroad", "airline"): -6.0},
        attempts={**QUIET, ("dev", "prompt"): (12.0, 12.0)}, options=WORSE_OPTIONS,
    )  # fmt: skip


@then("every step of loop 1 that replayed visits replayed one")
def one_target(ctx: Ctx) -> None:
    found = ctx.payloads(1, VisitsReplayed)
    assert found, "no step replayed a visit"
    for replayed in found:
        assert len(replayed.targets) == 1, replayed.targets
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "dev")
    assert context.screen is not None
    stores = {(p.journey or "").split("~")[0] for p in context.screen.points if p.failure}
    assert len(stores) == 2, stores


@given("a spec with three plays, twenty visit replays and ten reference plays")
def reference_spec(ctx: Ctx) -> None:
    ctx.plays = 3
    ctx.visit_replays = 20
    ctx.reference_plays = 10


@then("before its ranking loop 1 recorded nine more plays of its start and a reference of all ten")
def reference_recorded(ctx: Ctx) -> None:
    log = list(ctx.loop(1))
    kinds = [type(e.payload).__name__ for e in log]
    assert kinds.index("ReferenceRecorded") < kinds.index("AgentsRanked")
    start = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "start"]
    assert len(start[-1].plays) == 9
    (reference,) = ctx.payloads(1, ReferenceRecorded)
    assert len(reference.plays) == 10
    first = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert reference.plays[0] == first.journeys
    assert reference.plays[1:] == start[-1].plays


@then("loop 1's ranking read Jun's visit failed in ten plays")
def ranked_on_ten(ctx: Ctx) -> None:
    ranked = ctx.payloads(1, AgentsRanked)[-1]
    jun = next(r for r in ranked.ranks if r.agent == "jun")
    assert jun.reproducible == 10, jun


@then(
    "loop 2 recorded loop 1's reference, copied from loop 1's run, and no more plays of its start"
)
def reference_copied(ctx: Ctx) -> None:
    (first,) = ctx.payloads(1, ReferenceRecorded)
    (second,) = ctx.payloads(2, ReferenceRecorded)
    assert second.plays == first.plays
    assert second.source == ctx.logs[0][0]
    start = [p for p in ctx.payloads(2, PlaysRecorded) if p.purpose == "start"]
    assert len(start) <= 1
    assert all(p.source is not None for p in start)


def _fixed_log(ctx: Ctx, plays: int, other: bool) -> Log:
    """A run that played the evaluation layout `plays` times as its starting checkpoint, with
    the start's configuration (or, with `other`, another), on the synthetic world."""
    loaded = ctx.loaded(1)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id="sim-fixed", world=ctx.world
    )
    config = inner.start_record(inner.plan()).config  # type: ignore[attr-defined]
    if other:
        config = LabConfig(agents={})
    played = [inner.processes(config, "evaluation", f"fixed-{n}") for n in range(plays)]
    store = Store(ctx.root, ctx.tmp / "fixed", "sim-fixed", 0)
    store.append(
        ScenariosRan(
            purpose="starting_checkpoint", layout="evaluation", config=config,
            journeys=played[0].journeys,
        ),
        LAB, datetime.now(UTC),
    )  # fmt: skip
    if plays > 1:
        store.append(
            PlaysRecorded(
                purpose="starting_checkpoint", layout="evaluation",
                plays=tuple(p.journeys for p in played[1:]),
            ),
            LAB, datetime.now(UTC),
        )  # fmt: skip
    return store.read()


@given(
    parsers.parse(
        "a run that played the start's configuration on the evaluation layout four times, named "
        '"{name}"'
    )
)
def named_fixed(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _fixed_log(ctx, 4, other=False)


@given(
    parsers.parse(
        'a run that played another configuration on the evaluation layout, named "{name}"'
    )
)
def named_other(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _fixed_log(ctx, 1, other=True)


@given(
    parsers.parse(
        "a spec with three plays, twenty visit replays and ten reference plays, whose starting "
        'checkpoint is "{name}"'
    )
)
def reference_named(ctx: Ctx, name: str) -> None:
    reference_spec(ctx)
    ctx.starting_checkpoint = name


@then(
    parsers.parse(
        'loop 1\'s starting checkpoint and its three other plays are those of "{name}", and loop 1 '
        "played the evaluation layout only for its final checkpoint"
    )
)
def named_copied(ctx: Ctx, name: str) -> None:
    named = ctx.named_logs[name]
    theirs = next(
        e.payload for e in named
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "starting_checkpoint"
    )  # fmt: skip
    mine = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "starting_checkpoint")
    assert mine.journeys == theirs.journeys
    assert mine.source == name
    more = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "starting_checkpoint"]
    assert [len(p.plays) for p in more] == [3]
    played = [r for r in ctx.payloads(1, ScenariosRan) if r.layout == "evaluation"]
    assert sorted(r.purpose for r in played) == ["checkpoint", "starting_checkpoint"]


@when("it runs 1 memory loop on the synthetic world, expecting it to fail")
def runs_failing(ctx: Ctx) -> None:
    with pytest.raises(StepFailedError) as raised:
        _run(ctx, 1)
    ctx.failed = raised.value.text
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / f"runs-{ctx.batch}", run_id, 0)
    ctx.logs = [(run_id, store.read())]


@then(
    parsers.parse(
        'it failed saying "{name}" was played with another configuration than the start\'s, and '
        "loop 1 ranked no agent"
    )
)
def failed_other(ctx: Ctx, name: str) -> None:
    assert name in ctx.failed, ctx.failed
    assert "another configuration" in ctx.failed, ctx.failed
    assert not ctx.payloads(1, AgentsRanked)


@then(
    parsers.parse(
        'it failed saying "{name}" recorded no starting checkpoint, and loop 1 ranked no agent'
    )
)
def failed_missing(ctx: Ctx, name: str) -> None:
    assert name in ctx.failed, ctx.failed
    assert "recorded no starting checkpoint" in ctx.failed, ctx.failed
    assert not ctx.payloads(1, AgentsRanked)


@then("loop 1's run after the adoption has two more plays")
def after_three(ctx: Ctx) -> None:
    assert [r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "after"]
    more = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "after"]
    assert [len(p.plays) for p in more] == [2]


@then("loop 2's start carries the run after and its two more plays")
def start_carries(ctx: Ctx) -> None:
    after = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "after")
    more = next(p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "after")
    start = next(r for r in ctx.payloads(2, ScenariosRan) if r.purpose == "start")
    assert start.journeys == after.journeys
    plays = next(p for p in ctx.payloads(2, PlaysRecorded) if p.purpose == "start")
    assert plays.plays == more.plays


@then("loop 1's check against the reference read every visit and found none broken")
def checked_clean(ctx: Ctx) -> None:
    (checked,) = ctx.payloads(1, LoopChecked)
    assert len(checked.verdicts) == 7
    assert checked.broken == ()
    assert checked.reverted == ()


@then("loop 1 kept Jun's context change")
def kept_jun(ctx: Ctx) -> None:
    finished = ctx.payloads(1, AgentLoopFinished)[-1]
    assert finished.agent == "jun"
    assert finished.adopted
    assert not finished.withdrawn


@given(
    "a chain of memory loops where Dev's context change fixes his cancelled trip and breaks his "
    "travel abroad, which no screen can see"
)
def dev_breaks_unseen(ctx: Ctx) -> None:
    # The side effect reaches the visits twenty times as hard as the screen's decisions.
    ctx.world = ScenarioWorld(
        base={**PASSING, ("cancelled_trip", "airline"): -6.0, ("travel_abroad", "airline"): 3.0},
        attempts={**QUIET, ("dev", "prompt"): (12.0, -0.3)}, options=WORSE_OPTIONS,
        visit_carry={"dev": 20.0},
    )  # fmt: skip


@then(
    "loop 1's check found the travel abroad's Airline visit broken against the reference and "
    "reverted Dev's context step"
)
def checked_broken(ctx: Ctx) -> None:
    (checked,) = ctx.payloads(1, LoopChecked)
    assert [v.visit for v in checked.broken] == ["travel_abroad/airline"], checked.broken
    context = next(s for s in _steps(ctx, 1) if s.layer == "prompt" and s.agent == "dev")
    assert context.outcome == "promoted"
    assert checked.reverted == (context.step,)


@then("loop 1 adopted nothing, its finding saying the visit, its counts and its p")
def reverted_finding(ctx: Ctx) -> None:
    finished = ctx.payloads(1, AgentLoopFinished)[-1]
    assert finished.adopted == ()
    assert finished.nothing_adopted
    (checked,) = ctx.payloads(1, LoopChecked)
    assert set(checked.reverted) <= set(finished.withdrawn)
    assert "Reverted, against the start: the travel abroad's Airline visit, " in finished.finding
    broken = checked.broken[0]
    assert (
        f"{broken.after} of {broken.after_plays} against {broken.before} of 10" in finished.finding
    )
    assert "(broken, p " in finished.finding, finished.finding


@then("the configuration loop 1 leaves in effect is its start's")
def start_in_effect(ctx: Ctx) -> None:
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    final = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "checkpoint")
    assert final.config == start.config


@then("loop 2's start is loop 1's start, with its ten plays")
def start_again(ctx: Ctx) -> None:
    first = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    second = next(r for r in ctx.payloads(2, ScenariosRan) if r.purpose == "start")
    assert second.config == first.config
    assert second.journeys == first.journeys
    plays = [p for p in ctx.payloads(2, PlaysRecorded) if p.purpose == "start"]
    assert [len(p.plays) for p in plays] == [9]


# --- Design note 157 §4 (B157.22, B157.23): a model change on the evaluation layout ----------

# Gemma 4 E4B lifts every Dev visit on the scenarios layout; on the evaluation layout it also
# carries `evaluation_options`' effect, which turns his travel abroad visit from passing to
# failing.
E4B_FIXES = {**WORSE_OPTIONS, "e4b-low": (24.0, 0.6)}
SHORTLIST = ("e4b-low", "qwen2b-low")


@given(
    "a chain of memory loops where only Dev fails and Gemma 4 E4B fixes his visits but breaks "
    "his visits on the evaluation layout"
)
def e4b_breaks_evaluation(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base=DEV_FAILS, attempts=QUIET, options=E4B_FIXES, failure_lean={"dev": -12.0},
        shortlist=SHORTLIST, evaluation_options={"e4b-low": -40.0},
    )  # fmt: skip
    # B157.22: the trial's five plays wait until all five are in flight.
    ctx.in_flight, ctx.barrier_work = 5, "model-trial"


@given("a chain of memory loops where only Dev fails and Gemma 4 E4B fixes his visits everywhere")
def e4b_fixes(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        base=DEV_FAILS,
        attempts=QUIET,
        options=E4B_FIXES,
        failure_lean={"dev": -12.0},
        shortlist=SHORTLIST,
    )
    ctx.in_flight, ctx.barrier_work = 5, "model-trial"


def _e4b_step(ctx: Ctx) -> LabStepped:
    return next(
        s for s in _steps(ctx, 1)
        if s.layer == "model" and s.candidate is not None
        and s.candidate.pieces("dev").option == "e4b-low"
    )  # fmt: skip


@then(
    parsers.parse(
        "Dev's models step played Gemma 4 E4B five times on the evaluation layout, every play at "
        'once, against the four plays of "{name}"'
    )
)
def e4b_tried(ctx: Ctx, name: str) -> None:
    (tried,) = ctx.payloads(1, ModelTried)
    step = _e4b_step(ctx)
    assert tried.step == step.step
    assert tried.agent == "dev"
    assert tried.candidate.pieces("dev").option == "e4b-low"
    assert tried.floor == name
    assert len(tried.plays) == 5
    assert all(v.before_plays == 4 and v.after_plays == 5 for v in tried.verdicts)
    # Every play at once: each waited at a barrier of five (its Given) until all were in flight.


@then(
    "the option was not adopted, outcome not_confirmed, its reasons naming a broken visit with "
    "its counts and p"
)
def e4b_refused(ctx: Ctx) -> None:
    (tried,) = ctx.payloads(1, ModelTried)
    assert [v.visit for v in tried.broken] == ["travel_abroad/airline"], tried.verdicts
    step = _e4b_step(ctx)
    assert step.outcome == "not_confirmed"
    said = " ".join(step.reasons)
    assert "on the evaluation layout, 5 plays against the 4 of sim-noise" in said, said
    assert (
        "the travel abroad's Airline visit, 0 of 5 against 4 of 4 (broken, p 0.008 lower)" in said
    )
    assert said.endswith("not adopted"), said


@then("the option was adopted, its reasons saying no visit broke on the evaluation layout")
def e4b_adopted(ctx: Ctx) -> None:
    (tried,) = ctx.payloads(1, ModelTried)
    assert tried.broken == ()
    step = _e4b_step(ctx)
    assert step.outcome == "promoted"
    said = " ".join(step.reasons)
    assert "on the evaluation layout, 5 plays against the 4 of sim-noise: no visit broken" in said


@then("Dev's models step tried no option on the evaluation layout, and adopted Gemma 4 E4B")
def e4b_untried(ctx: Ctx) -> None:
    assert ctx.payloads(1, ModelTried) == []
    assert _e4b_step(ctx).outcome == "promoted"
