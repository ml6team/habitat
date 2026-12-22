"""Step definitions for features/closed_open_items.feature (design note 159, the open items of
steps 1 and 2: B159.46 to B159.48). Offline: the synthetic world's class loops through the
runner, with partitions given to its executor, a deadline on a fixed clock, runs started again
on the same store, and other runs' logs as the environment's record."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    AgentsRanked,
    ChainResumed,
    ChainStopped,
    ClassNamed,
    LabStopped,
    Log,
    PinnedSetRecorded,
    PlaysRecorded,
    ReferenceRecorded,
    RunStarted,
    ScenariosRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.lab import lab_state
from habitat_core.lab_types import LabLayer
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    LabRunner,
    LoadedLab,
    lab_run_name,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_scenarios import STOPPED_BEFORE, earlier_stop
from habitat_control.shell.lab_scenarios_synthetic import (
    SURVEY_TASKS,
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("closed_open_items.feature")

NAME = "layers-commerce-open-items-test"
BASE = "layers-commerce-memory-workstation"
NOW = datetime(2026, 12, 11, 0, 0, tzinfo=UTC).timestamp()
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip
# What a record's run is played with, and the spec the scenarios of B159.48 run.
MEASURED: dict[str, Any] = {"plays": 3, "reference_plays": 10}


class Store:
    def __init__(self, root: Path, data: Path, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Any, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


@dataclass
class Seen:
    """The synthetic executor with what it was asked for recorded, in order."""

    inner: Any
    run: str
    calls: dict[str, list[Any]]
    order: list[tuple[str, str, Any]]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def for_agent(self, agent: str, store: str) -> "Seen":
        return Seen(self.inner.for_agent(agent, store), self.run, self.calls, self.order)

    def assign_partitions(self, stores: Any, seed: int) -> None:
        self.order.append(("assign", self.run, (tuple(stores), seed)))
        self.inner.assign_partitions(stores, seed)

    def survey_visits(self, *args: Any) -> Any:
        self.calls.setdefault("survey", []).append(args)
        self.order.append(("survey", self.run, args[1]))
        return self.inner.survey_visits(*args)

    def processes(self, config: Any, layout: str, work: str) -> Any:
        self.calls.setdefault("processes", []).append(work)
        return self.inner.processes(config, layout, work)

    def replay_visits(self, *args: Any) -> Any:
        self.calls.setdefault("replays", []).append(args)
        return self.inner.replay_visits(*args)

    def attempt(self, ask: AttemptAsk) -> Attempted:
        self.calls.setdefault("asks", []).append(ask)
        return self.inner.attempt(ask)


@dataclass
class Ctx:
    tmp: Path
    root: Path
    world: ScenarioWorld = field(default_factory=lambda: ScenarioWorld(attempts=QUIET))
    classes: dict[str, Any] = field(default_factory=dict[str, Any])
    more: dict[str, Any] = field(default_factory=dict[str, Any])
    # B159.46: each store's tasks' partitions, as the test gives them to the executor.
    partitions: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    # B159.48: the record's other runs, newest first.
    record: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    # B159.47: the submission's deadline, the loops submitted, and the logs before the last
    # submission.
    until: str | None = None
    seeds: int = 1
    before: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    calls: dict[str, list[Any]] = field(default_factory=dict[str, list[Any]])
    order: list[tuple[str, str, Any]] = field(default_factory=list[tuple[str, str, Any]])

    def loaded(self, seeds: list[int], classes: dict[str, Any], more: dict[str, Any]) -> LoadedLab:
        data = yaml.safe_load(
            spec_file(self.root, "constitution", BASE).read_text(encoding="utf-8")
        )
        data["seeds"] = seeds
        data["baseline"] = None
        del data["layers"]["model"]
        data["classes"] = classes
        data.update(more)
        path = spec_file(self.root, "constitution", NAME)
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

    def after_resume[T](self, number: int, kind: type[T]) -> list[T]:
        log = self.loop(number)
        at = max(i for i, e in enumerate(log) if isinstance(e.payload, ChainResumed))
        return [e.payload for e in log[at + 1 :] if isinstance(e.payload, kind)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _play(
    ctx: Ctx,
    loaded: LoadedLab,
    data: Path,
    names: dict[int, str],
) -> list[tuple[str, Log]]:
    """The spec's seeds played in turn on the store at `data`, each run started (or started
    again) under the submission's deadline; their logs, first loop first."""
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds:
        run_id = names[seed]
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
            earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
            record_logs=tuple(ctx.record),
        )  # fmt: skip
        store = Store(ctx.root, data, run_id, seed)
        runner = LabRunner(
            store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
            executor=Seen(inner, run_id, ctx.calls, ctx.order),  # type: ignore[arg-type]
            synthetic=True, until=ctx.until,
            clock=(lambda: NOW) if ctx.until is not None else time.time,
        )  # fmt: skip
        try:
            runner.run()
        finally:
            logs.append((run_id, store.read()))
    return logs


def _submit(ctx: Ctx) -> None:
    """The experiment submitted: every seed's run started on the one store, so a second
    submission starts the same runs again."""
    loaded = ctx.loaded(list(range(ctx.seeds)), ctx.classes, ctx.more)
    names = {seed: lab_run_name(NAME, seed, simulated=True) for seed in loaded.spec.seeds}
    ctx.before = list(ctx.logs)
    ctx.logs = _play(ctx, loaded, ctx.tmp / "submitted", names)


def _agents(text: str) -> list[str]:
    return [a.strip() for a in text.replace(" and ", ", ").split(",") if a.strip()]


# --- The worlds and specs ------------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET)


@given("a synthetic world where no agent fails a survey task")
def world_passing(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        attempts=QUIET,
        survey={a: tuple((t, None) for t, _ in tasks) for a, tasks in SURVEY_TASKS.items()},
    )


@given("a context change for Dev that fixes its class on every task")
def fixes_class(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts={**QUIET, ("dev", "prompt"): (12.0, 0.0)})


@given(
    parsers.parse(
        'a planner that names Dev\'s class "{statement}" over tasks {tasks} at the {layer}'
    )
)
def planner_class(ctx: Ctx, statement: str, tasks: str, layer: str) -> None:
    ctx.world = ScenarioWorld(
        attempts=QUIET,
        planner_class={"dev": (statement, tuple(_agents(tasks)), layer)},
    )


@given(
    parsers.parse(
        "the {store}'s tasks {learning} in the learning partition and {held} in the held-out "
        "partition"
    )
)
def partitions(ctx: Ctx, store: str, learning: str, held: str) -> None:
    ctx.partitions[store] = {
        **dict.fromkeys(_agents(learning), "learning"),
        **dict.fromkeys(_agents(held), "held_out"),
    }


@given(
    parsers.parse(
        "a class spec for {agents} with a pinned set of {plays:d} plays, three plays and ten "
        "reference plays"
    )
)
def pinned_spec_plays(ctx: Ctx, agents: str, plays: int) -> None:
    ctx.classes = {"agents": _agents(agents), "pinned": {"plays": plays}}
    ctx.more = dict(MEASURED)


@given(
    parsers.parse(
        "a class spec for {agents} with a pinned set, three plays and ten reference plays"
    )
)
def pinned_spec(ctx: Ctx, agents: str) -> None:
    ctx.classes = {"agents": _agents(agents), "pinned": {}}
    ctx.more = dict(MEASURED)


@given(parsers.parse("a class spec for {agents}"))
def class_spec(ctx: Ctx, agents: str) -> None:
    ctx.classes = {"agents": _agents(agents)}


# --- The record's other runs (B159.48) -----------------------------------------------------------


def _recorded(ctx: Ctx, name: str, seed: int, classes: dict[str, Any]) -> None:
    """A first loop of another experiment, played into the record as the run `name`; the
    newest first."""
    loaded = ctx.loaded([seed], classes, dict(MEASURED))
    mine, ctx.record = ctx.record, []
    try:
        ((_, log),) = _play(ctx, loaded, ctx.tmp / "record", {seed: name})
    finally:
        ctx.record = mine
    assert [e for e in log if isinstance(e.payload, ReferenceRecorded)]
    ctx.record.insert(0, (name, log))
    ctx.calls.clear()
    ctx.order.clear()


BOTH: dict[str, Any] = {"agents": ["dev", "kai"], "pinned": {}}


@given(
    parsers.parse(
        'the record holds a run "{name}" of another baseline condition version, with its '
        "reference, surveys and pinned sets"
    )
)
def record_other_version(ctx: Ctx, name: str) -> None:
    # The synthetic world's baseline condition is its first seed's: another seed, another run.
    _recorded(ctx, name, 5, BOTH)


@given(
    parsers.parse(
        'the record holds a run "{name}" of this start, with its reference, surveys and pinned sets'
    )
)
@given(
    parsers.parse(
        'the record holds a newer run "{name}" of this start, with its reference, surveys and '
        "pinned sets"
    )
)
def record_same(ctx: Ctx, name: str) -> None:
    _recorded(ctx, name, 0, BOTH)


@given(
    parsers.parse('the record holds a run "{name}" of this start that surveyed four tasks an agent')
)
def record_small_survey(ctx: Ctx, name: str) -> None:
    _recorded(ctx, name, 0, {**BOTH, "survey": 4})


@given(parsers.parse('the record holds a run "{name}" of this start that surveyed dev only'))
def record_dev_only(ctx: Ctx, name: str) -> None:
    _recorded(ctx, name, 0, {"agents": ["dev"], "pinned": {}})


@given("its surveys do not say the configuration they were played on")
def surveys_without_config(ctx: Ctx) -> None:
    """The record's newest run as a run from before 11 Dec 2026 recorded it."""
    name, log = ctx.record[0]
    store = Store(ctx.root, ctx.tmp / "record-before", name, 0)
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, RunStarted):
            continue
        if isinstance(payload, SurveyRecorded):
            payload = payload.model_copy(update={"config": None})
        store.append(payload, envelope.actor, envelope.at)
    ctx.record[0] = (name, store.read())
    assert all(
        e.payload.config is None for e in ctx.record[0][1] if isinstance(e.payload, SurveyRecorded)
    )


# --- Running -------------------------------------------------------------------------------------


@when(parsers.parse("it runs {count:d} class loop"))
@when(parsers.parse("it runs {count:d} class loops"))
def runs(ctx: Ctx, count: int) -> None:
    ctx.seeds = count
    _submit(ctx)


@when(
    parsers.parse("it is submitted for {count:d} loop with {minutes:d} minutes before the deadline")
)
@when(
    parsers.parse(
        "it is submitted for {count:d} loops with {minutes:d} minutes before the deadline"
    )
)
def submitted(ctx: Ctx, count: int, minutes: int) -> None:
    ctx.seeds = count
    ctx.until = datetime.fromtimestamp(NOW + minutes * 60, UTC).isoformat()
    _submit(ctx)


@when(parsers.parse("it is submitted again with {minutes:d} minutes before the deadline"))
def submitted_again(ctx: Ctx, minutes: int) -> None:
    ctx.until = datetime.fromtimestamp(NOW + minutes * 60, UTC).isoformat()
    _submit(ctx)


@when("it is submitted again with no deadline")
def submitted_without(ctx: Ctx) -> None:
    ctx.until = None
    _submit(ctx)


# --- B159.46: one kind of held-out ---------------------------------------------------------------


def _class(ctx: Ctx, number: int) -> Any:
    (found,) = ctx.payloads(number, ClassNamed)
    return found.failure_class


@then("loop 1's ranking sets Dev aside and the loop is Kai's")
def dev_aside(ctx: Ctx) -> None:
    ranked = ctx.payloads(1, AgentsRanked)[-1]
    by_agent = {r.agent: r for r in ranked.ranks}
    assert by_agent["dev"].set_aside
    assert not by_agent["kai"].set_aside
    assert ranked.chosen == "kai"
    assert _class(ctx, 1).agent == "kai"


@then(parsers.parse("loop 1's class has its learning tasks among {learning} and holds out {held}"))
def split_by_partition(ctx: Ctx, learning: str, held: str) -> None:
    found = _class(ctx, 1)
    among = _agents(learning)
    assert found.learning, found
    assert len(found.learning) == min(3, len(among)), found.learning
    assert set(found.learning) <= set(among), found.learning
    assert found.held_out == tuple(_agents(held)), found.held_out


@then(parsers.parse('loop 1 named the fixed class, discarding the planner\'s because "{why}"'))
def planner_discarded(ctx: Ctx, why: str) -> None:
    found = _class(ctx, 1)
    assert found.source == "fixed"
    assert found.discarded == f"the planner's class was discarded: {why}", found.discarded


@then(
    parsers.parse(
        "the step's learners read the visits of tasks {learning} only, and its replays played "
        "tasks {held}"
    )
)
def read_and_replayed(ctx: Ctx, learning: str, held: str) -> None:
    ask = ctx.calls["asks"][0]
    assert ask.diagnosed is not None
    assert sorted(r.task_id for r in ask.diagnosed.runs) == sorted(_agents(learning))
    replayed = next(r for r in ctx.payloads(1, VisitsReplayed) if r.purpose == "held_out")
    assert [t.task for t in replayed.targets] == _agents(held)


@then(
    "the airline's and the telecom's partitions were assigned with the experiment's first seed "
    "before any survey was played"
)
def assigned_first(ctx: Ctx) -> None:
    kinds = [kind for kind, _, _ in ctx.order]
    assert "assign" in kinds
    assert "survey" in kinds
    assert kinds.index("assign") < kinds.index("survey")
    assigned = [what for kind, _, what in ctx.order if kind == "assign"]
    assert assigned == [(("airline", "telecom"), 0)], assigned


@then("loop 2 assigned none")
def second_assigns_none(ctx: Ctx) -> None:
    second = ctx.logs[1][0]
    assert not [1 for kind, run, _ in ctx.order if kind == "assign" and run == second]
    assert ctx.payloads(2, ClassNamed)


@then("loop 1's class has 2 learning tasks and 3 held out, drawn from all its tasks")
def split_as_158(ctx: Ctx) -> None:
    found = _class(ctx, 1)
    assert (len(found.learning), len(found.held_out)) == (2, 3)
    assert set(found.learning) | set(found.held_out) == set(found.tasks)


# --- B159.47: a later deadline continues a chain -------------------------------------------------


def _checkpoints(log: Log) -> list[int]:
    return [
        i for i, e in enumerate(log)
        if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "checkpoint"
    ]  # fmt: skip


def _resumes(log: Log) -> list[int]:
    return [i for i, e in enumerate(log) if isinstance(e.payload, ChainResumed)]


@then("loop 1 records that the chain stops because no agent has a failure class left")
def stops_for_agents(ctx: Ctx) -> None:
    (stopped,) = ctx.payloads(1, ChainStopped)
    assert stopped.reason == "no_open_agent"
    assert "no agent has a failure class left" in stopped.text


@then("loop 1 records that the chain stops for the deadline, and plays the final checkpoint")
def stops_for_deadline(ctx: Ctx) -> None:
    (stopped,) = ctx.payloads(1, ChainStopped)
    assert stopped.reason == "deadline"
    assert not ctx.payloads(1, AgentsRanked)
    assert len(_checkpoints(ctx.loop(1))) == 1
    assert lab_state(ctx.loop(1)).finished is not None


@then(
    parsers.parse(
        "loops 2 and 3 end at once, saying the chain stopped before learning loop {number:d}"
    )
)
def end_at_once(ctx: Ctx, number: int) -> None:
    for loop in (2, 3):
        (ended,) = ctx.payloads(loop, LabStopped)
        assert ended.text.startswith(f"{STOPPED_BEFORE} {number}:"), ended.text
        assert not ctx.payloads(loop, ScenariosRan)


@then("no run records that the chain is resumed, and no run records anything more")
def nothing_more(ctx: Ctx) -> None:
    assert ctx.before
    assert ctx.logs == ctx.before
    assert not any(_resumes(log) for _, log in ctx.logs)


@then(
    "loop 1 records that the chain is resumed with the new deadline, ranks after it and runs "
    "its loop"
)
def resumed_first(ctx: Ctx) -> None:
    (resumed,) = ctx.payloads(1, ChainResumed)
    assert resumed.until == ctx.until
    assert resumed.loop == 1
    # The plan keeps the deadline the run was first submitted with.
    planned = lab_state(ctx.loop(1)).planned
    assert planned is not None
    assert planned.until != ctx.until
    (ranked,) = ctx.after_resume(1, AgentsRanked)
    assert ranked.chosen == "dev"
    assert len(ctx.after_resume(1, AgentLoopFinished)) == 1
    assert not ctx.after_resume(1, ChainStopped)


@then("loops 2 and 3 record that the chain is resumed, and loop 2 runs its loop")
def resumed_later(ctx: Ctx) -> None:
    for loop in (2, 3):
        (resumed,) = ctx.payloads(loop, ChainResumed)
        assert resumed.until == ctx.until
        assert resumed.loop == loop
        assert ctx.after_resume(loop, ScenariosRan)
    (finished,) = ctx.after_resume(2, AgentLoopFinished)
    assert finished.agent == "kai"


@then("every run is finished, and no earlier run's stop stands")
def all_finished(ctx: Ctx) -> None:
    for _, log in ctx.logs:
        assert lab_state(log).finished is not None
    assert earlier_stop(tuple(reversed(ctx.logs[:2]))) is None


@then("loop 1 keeps the final checkpoint its stop played and plays no other")
def keeps_checkpoint(ctx: Ctx) -> None:
    log = ctx.loop(1)
    (checkpoint,) = _checkpoints(log)
    (resume,) = _resumes(log)
    assert checkpoint < resume
    assert ctx.before[0][1] == log[: len(ctx.before[0][1])]


@then("loop 3, the chain's end, plays the final checkpoint")
def end_checkpoint(ctx: Ctx) -> None:
    log = ctx.loop(3)
    (checkpoint,) = _checkpoints(log)
    (resume,) = _resumes(log)
    assert checkpoint > resume
    assert not _checkpoints(ctx.loop(2))


@then(
    "loop 1 holds two final checkpoints, the stop's and its own after the resume, played as two "
    "works"
)
def two_checkpoints(ctx: Ctx) -> None:
    log = ctx.loop(1)
    first, second = _checkpoints(log)
    (resume,) = _resumes(log)
    assert first < resume < second
    finals = [w for w in ctx.calls["processes"] if w.startswith("processes-final-")]
    assert finals == ["processes-final-1", "processes-final-1-resumed1"], finals
    (finished,) = [i for i, e in enumerate(log) if isinstance(e.payload, AgentLoopFinished)]
    assert resume < finished < second


@then("loop 1 ends once more, after its own final checkpoint")
def ends_again(ctx: Ctx) -> None:
    log = ctx.loop(1)
    ends = [i for i, e in enumerate(log) if isinstance(e.payload, LabStopped)]
    assert len(ends) == 2
    assert ends[-1] > _checkpoints(log)[-1]
    assert lab_state(log).finished is not None


@then("loop 1 records one resume, and its third start records nothing")
def one_resume(ctx: Ctx) -> None:
    assert len(_resumes(ctx.loop(1))) == 1
    assert ctx.logs == ctx.before


# --- B159.48: a measurement is read from the record ----------------------------------------------


def _surveys(ctx: Ctx) -> dict[str, SurveyRecorded]:
    return {s.agent: s for s in ctx.payloads(1, SurveyRecorded)}


def _pinned(ctx: Ctx) -> dict[str, PinnedSetRecorded]:
    return {p.agent: p for p in ctx.payloads(1, PinnedSetRecorded)}


def _pinned_played(ctx: Ctx) -> list[str]:
    return [a[3] for a in ctx.calls.get("replays", []) if a[3].startswith("pinned-")]


def _reference_played(ctx: Ctx) -> list[str]:
    return [w for w in ctx.calls.get("processes", []) if w.startswith("processes-baseline-play")]


@then("loop 1 played its reference, both surveys and both pinned sets, and copied none")
def all_played(ctx: Ctx) -> None:
    (reference,) = ctx.payloads(1, ReferenceRecorded)
    assert reference.source is None
    assert len(reference.plays) == 10
    assert len(_reference_played(ctx)) == 9
    surveys = _surveys(ctx)
    assert set(surveys) == {"dev", "kai"}
    assert all(s.source is None for s in surveys.values())
    # From 11 Dec 2026 a played survey says the configuration it was played on.
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert all(s.config == start.config for s in surveys.values())
    assert len(ctx.calls["survey"]) == 2
    pinned = _pinned(ctx)
    assert set(pinned) == {"dev", "kai"}
    assert all(p.source is None for p in pinned.values())
    assert sorted(_pinned_played(ctx)) == ["pinned-dev", "pinned-kai"]


@then("loop 1 played both surveys")
def surveys_played(ctx: Ctx) -> None:
    surveys = _surveys(ctx)
    assert set(surveys) == {"dev", "kai"}
    assert all(s.source is None for s in surveys.values())
    assert len(ctx.calls["survey"]) == 2


@then(
    parsers.parse(
        'loop 1 copied both surveys from "{name}" and played both pinned sets, {plays:d} plays a '
        "task"
    )
)
def surveys_copied_pinned_played(ctx: Ctx, name: str, plays: int) -> None:
    surveys = _surveys(ctx)
    assert {a: s.source for a, s in surveys.items()} == {"dev": name, "kai": name}
    assert not ctx.calls.get("survey")
    pinned = _pinned(ctx)
    assert set(pinned) == {"dev", "kai"}
    for record in pinned.values():
        assert record.source is None
        assert all(len(row) == plays for row in record.plays)
    assert sorted(_pinned_played(ctx)) == ["pinned-dev", "pinned-kai"]


@then(
    parsers.parse(
        'loop 1 recorded the reference, both surveys and both pinned sets of "{name}", its source '
        "named, and played none of them"
    )
)
def all_copied(ctx: Ctx, name: str) -> None:
    theirs = dict(ctx.record)[name]
    (reference,) = ctx.payloads(1, ReferenceRecorded)
    assert reference.source == name
    (recorded,) = [e.payload for e in theirs if isinstance(e.payload, ReferenceRecorded)]
    # As a named reference is copied (B158.11): this run's start is the first play, the
    # recorded run's other plays the rest.
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    assert reference.plays == (start.journeys, *recorded.plays[1:])
    assert len(reference.plays) == 10
    (plays,) = [p for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "start"]
    assert plays.source == name
    assert not _reference_played(ctx)
    their_surveys = {
        e.payload.agent: e.payload for e in theirs if isinstance(e.payload, SurveyRecorded)
    }
    for agent, survey in _surveys(ctx).items():
        assert survey.source == name
        assert survey.visits == their_surveys[agent].visits
    assert set(_surveys(ctx)) == {"dev", "kai"}
    assert not ctx.calls.get("survey")
    their_pinned = {
        e.payload.agent: e.payload for e in theirs if isinstance(e.payload, PinnedSetRecorded)
    }
    for agent, pinned in _pinned(ctx).items():
        assert pinned.source == name
        assert pinned.pinned == their_pinned[agent].pinned
    assert set(_pinned(ctx)) == {"dev", "kai"}
    assert not _pinned_played(ctx)


@then("loop 1 ranked its agents and ran its loop on them")
def ran_on_them(ctx: Ctx) -> None:
    assert ctx.payloads(1, AgentsRanked)[-1].chosen == "dev"
    assert len(ctx.payloads(1, AgentLoopFinished)) == 1


@then(parsers.parse("loop 1 copied Dev's survey and pinned set from \"{name}\" and played Kai's"))
def dev_copied_kai_played(ctx: Ctx, name: str) -> None:
    surveys = _surveys(ctx)
    assert surveys["dev"].source == name
    assert surveys["kai"].source is None
    assert [args[1] for args in ctx.calls["survey"]] == ["kai"]
    pinned = _pinned(ctx)
    assert pinned["dev"].source == name
    assert pinned["kai"].source is None
    assert _pinned_played(ctx) == ["pinned-kai"]
