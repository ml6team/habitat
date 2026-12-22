"""Step definitions for features/harness_loop.feature (design note 159, step 3: B159.51 to
B159.72). Offline: the synthetic world's loops of the harness through the runner, its agents
scripted, with what the executor was asked for recorded and a run stopped before a named call
and run again on the same store."""

import dataclasses
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    AgentLoopFinished,
    AttemptProposed,
    ChainStopped,
    ChangeSetRecorded,
    ClassNamed,
    DiagnosisRecorded,
    LabStepped,
    LabStopped,
    Log,
    LoopChecked,
    MemoryWritten,
    MoveMade,
    PinnedSetRecorded,
    PlanRecorded,
    ReferenceRecorded,
    ResultRecorded,
    ScenariosRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.harness_records import MOVES, Move
from habitat_core.lab import PROMOTED
from habitat_core.lab_types import LabLayer
from habitat_core.scenarios_report import render_scenarios, scenarios_report
from pydantic import BaseModel
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    LabRunner,
    LoadedLab,
    StepFailedError,
    lab_run_name,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_harness import ONE_AGENT
from habitat_control.shell.lab_scenarios import STOPPED_BEFORE
from habitat_control.shell.lab_scenarios_synthetic import (
    ScenarioWorld,
    SyntheticDiagnosis,
    SyntheticScenariosExecutor,
)

from .fake_services import copy_reference, settings_for
from .test_closed_open_items_feature import Store

scenarios("harness_loop.feature")

NAME = "harness-commerce-loop-test"
BASE = "layers-commerce-memory-workstation"
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip
AGENT_CALLS = ("index_loop", "diagnose_loop", "plan_change", "implement_change", "track_loop")
# What a run is stopped before, as the executor's call that raises: a port method, a replay by
# its work's prefix, or a run of the processes by its work's prefix.
STOPS: dict[str, tuple[str, str]] = {
    "index": ("index_loop", ""), "diagnose": ("diagnose_loop", ""), "plan": ("plan_change", ""),
    "implement": ("implement_change", ""), "trial": ("replay_visits", "trial-"),
    "pinned": ("replay_visits", "pinned-kai"), "held_out": ("replay_visits", "held-out-"),
    "after": ("processes", "processes-after-"), "track": ("track_loop", ""),
}  # fmt: skip
HELD_OUT = {"t2", "t4", "t6", "t8", "1", "4", "9", "12"}


class StoppedError(Exception):
    """The run stopped where the test asked it to."""


@dataclass
class Seen:
    """The synthetic executor with what it was asked for recorded, in order; a call named in
    `stop` raises once, before it is made."""

    inner: Any
    run: str
    calls: list[tuple[str, str, Any]]
    stop: list[tuple[str, str]]

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def _call(self, name: str, work: str, ask: Any) -> None:
        for at in list(self.stop):
            if at[0] == name and work.startswith(at[1]):
                self.stop.remove(at)
                raise StoppedError(name)
        self.calls.append((name, self.run, ask))

    def for_agent(self, agent: str, store: str) -> "Seen":
        return Seen(self.inner.for_agent(agent, store), self.run, self.calls, self.stop)

    def assign_partitions(self, stores: Any, seed: int) -> None:
        self._call("assign", "", tuple(stores))
        self.inner.assign_partitions(stores, seed)

    def survey_visits(self, *args: Any) -> Any:
        self._call("survey", "", args[1])
        return self.inner.survey_visits(*args)

    def processes(self, config: Any, layout: str, work: str, *only: Any) -> Any:
        self._call("processes", work, work)
        return self.inner.processes(config, layout, work, *only)

    def replay_visits(self, *args: Any) -> Any:
        self._call("replay_visits", args[3], args)
        return self.inner.replay_visits(*args)

    def index_loop(self, loop: int) -> Any:
        self._call("index_loop", "", loop)
        return self.inner.index_loop(loop)

    def diagnose_loop(self, ask: Any) -> Any:
        self._call("diagnose_loop", "", ask)
        return self.inner.diagnose_loop(ask)

    def plan_change(self, ask: Any) -> Any:
        self._call("plan_change", "", ask)
        return self.inner.plan_change(ask)

    def implement_change(self, ask: Any) -> Any:
        self._call("implement_change", "", ask)
        return self.inner.implement_change(ask)

    def track_loop(self, ask: Any) -> Any:
        self._call("track_loop", "", ask)
        return self.inner.track_loop(ask)


@dataclass
class Ctx:
    tmp: Path
    root: Path
    world: ScenarioWorld = field(default_factory=lambda: ScenarioWorld(attempts=QUIET))
    harness: dict[str, Any] = field(default_factory=dict[str, Any])
    partitions: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    calls: list[tuple[str, str, Any]] = field(default_factory=list[tuple[str, str, Any]])
    stop: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])
    failed: str = ""
    demo: dict[str, LoadedLab] = field(default_factory=dict[str, LoadedLab])

    def script(self, **changes: Any) -> None:
        self.world = replace(self.world, harness=replace(self.world.harness, **changes))

    def loaded(self, seeds: list[int]) -> LoadedLab:
        data = yaml.safe_load(
            spec_file(self.root, "constitution", BASE).read_text(encoding="utf-8")
        )
        data["seeds"] = seeds
        data["baseline"] = None
        del data["layers"]["model"]
        data["harness"] = self.harness
        data.update({"plays": 3, "reference_plays": 3})
        path = spec_file(self.root, "constitution", NAME)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.tmp / "runs")
        found = load_layers(
            path, NAME, models=settings.workspace.models, profile="workstation_fast"
        )
        assert isinstance(found, LoadedLab), found
        return found

    def payloads[T](self, number: int, kind: type[T]) -> list[T]:
        return [e.payload for e in self.logs[number - 1][1] if isinstance(e.payload, kind)]

    def moves(self, number: int) -> dict[str, Move]:
        return {m.move.tool: m.move for m in self.payloads(number, MoveMade)}

    def asked(self, name: str, number: int | None = None) -> list[Any]:
        run = self.logs[number - 1][0] if number else None
        return [ask for n, r, ask in self.calls if n == name and run in (None, r)]

    def replays(self, prefix: str, number: int | None = None) -> list[Any]:
        return [a for a in self.asked("replay_visits", number) if a[3].startswith(prefix)]

    def result(self, number: int) -> ResultRecorded:
        (found,) = self.payloads(number, ResultRecorded)
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _play(ctx: Ctx, seeds: int, again: bool = False) -> None:
    loaded = ctx.loaded(list(range(seeds)))
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        store = Store(ctx.root, ctx.tmp / "submitted", run_id, seed)
        for _ in range(2 if again else 1):
            inner = SyntheticScenariosExecutor(
                spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
                earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
            )  # fmt: skip
            runner = LabRunner(
                store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
                executor=Seen(inner, run_id, ctx.calls, ctx.stop),  # type: ignore[arg-type]
                synthetic=True, clock=time.time,
            )  # fmt: skip
            try:
                runner.run()
            except StoppedError:
                assert again, "a run stopped that was not asked to"
        logs.append((run_id, store.read()))
    ctx.logs = logs


def _names(text: str) -> list[str]:
    return [a.strip() for a in text.replace(" and ", ", ").split(",") if a.strip()]


# --- The world, the spec, the agents' scripts ----------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET)


@given(
    parsers.parse(
        "the {store}'s tasks {learning} in the learning partition and {held} in the held-out "
        "partition"
    )
)
def partitions(ctx: Ctx, store: str, learning: str, held: str) -> None:
    ctx.partitions[store] = {
        **dict.fromkeys(_names(learning), "learning"),
        **dict.fromkeys(_names(held), "held_out"),
    }


@given(parsers.parse("a harness spec for {agents} with {tasks:d} held-out tasks"))
def spec_held(ctx: Ctx, agents: str, tasks: int) -> None:
    ctx.harness = {"agents": _names(agents), "held_out": {"tasks": tasks}}


@given(
    parsers.parse("a harness spec for {agents} with a trial of {tasks:d} tasks and {plays:d} plays")
)
def spec_trial(ctx: Ctx, agents: str, tasks: int, plays: int) -> None:
    ctx.harness = {"agents": _names(agents), "trial": {"tasks": tasks, "plays": plays}}


@given(parsers.parse("a harness spec for {agents}"))
def spec(ctx: Ctx, agents: str) -> None:
    ctx.harness = {"agents": _names(agents)}


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    ctx.world = replace(
        ctx.world,
        attempts={**QUIET, ("kai", "prompt"): (12.0, 0.0), ("kai", "harness"): (12.0, 0.0)},
    )


@given(
    "a diagnostic agent that returns a class of Kai's over tasks t1, t2, a class of Lena's and "
    "a process class of Dev's"
)
def no_candidates(ctx: Ctx) -> None:
    ctx.script(
        diagnoses=(
            SyntheticDiagnosis(agent="kai", tasks=("t1", "t2"), statement="a small class"),
            SyntheticDiagnosis(agent="lena", tasks=("0", "1"), statement="another agent's"),
            SyntheticDiagnosis(
                agent="dev", tasks=("0", "1", "3", "4", "5"), statement="the hand-over is late",
                lever="process",
            ),
        )
    )  # fmt: skip


@given(parsers.parse("the diagnostic agent returns an error in loop {loops}"))
@given(parsers.parse("the diagnostic agent returns an error in loops {loops}"))
def diagnostic_error(ctx: Ctx, loops: str) -> None:
    ctx.script(
        errors={("diagnose", int(n)): "the model's answer held no diagnosis" for n in _names(loops)}
    )


@given('a performance agent whose plan for Kai is "not supported"')
def not_supported(ctx: Ctx) -> None:
    ctx.script(not_supported=frozenset({"kai"}))


FAULTS = {
    "changes another agent": "other_agent",
    "names a surface that does not exist": "surface",
    "holds no change": "empty",
    "sets a harness setting outside the envelope": "envelope",
    "carries a specific of a learning case": "leak",
}


@given(parsers.parse("a performance agent whose first change set {fault}"))
def first_refused(ctx: Ctx, fault: str) -> None:
    ctx.script(change_sets=(FAULTS[fault], "ok"))


@given("a performance agent whose change sets all hold no change")
def all_refused(ctx: Ctx) -> None:
    ctx.script(change_sets=("empty",))


@given(parsers.parse("the tracker agent returns an error in loop {loop:d}"))
def tracker_error(ctx: Ctx, loop: int) -> None:
    ctx.script(errors={("track", loop): "the memory server did not answer"})


@given(parsers.parse("the {agent} agent is not admitted at {move} in loop {loop:d}"))
def refused_by_meter(ctx: Ctx, agent: str, move: str, loop: int) -> None:
    ctx.script(errors={(move, loop): "not admitted: the run's budget is spent"})


# --- Runs ----------------------------------------------------------------------------------------


@when(parsers.parse("it runs {count:d} harness loop"))
@when(parsers.parse("it runs {count:d} harness loops"))
def runs(ctx: Ctx, count: int) -> None:
    _play(ctx, count)


@when("it runs 1 harness loop that fails")
def runs_failing(ctx: Ctx) -> None:
    with pytest.raises(StepFailedError) as raised:
        _play(ctx, 1)
    ctx.failed = str(raised.value)


@then(
    parsers.parse(
        'it failed saying "{agent}" is not an agent seated alone at a store, and nothing was played'
    )
)
def not_alone(ctx: Ctx, agent: str) -> None:
    assert f'"{agent}" is not an agent seated alone at a store' in ctx.failed, ctx.failed
    assert "design note 159" in ctx.failed
    assert not [n for n, _, _ in ctx.calls if n in ("survey", "processes", "replay_visits")]


@when(parsers.parse("it runs 1 harness loop that is stopped before {at} and run again"))
def runs_twice(ctx: Ctx, at: str) -> None:
    ctx.stop.append(STOPS[at])
    _play(ctx, 1, again=True)
    assert not ctx.stop, "the run was never stopped"


# --- Assertions ----------------------------------------------------------------------------------


@then(parsers.parse("loop {n:d} asked for no plan and adopted nothing"))
def no_plan(ctx: Ctx, n: int) -> None:
    assert not ctx.asked("plan_change", n)
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.nothing_adopted
    assert not ended.adopted


@then(parsers.parse("loop {n:d}'s finding says {quotes}"))
@then(parsers.parse("loop {n:d}'s finding holds {quotes}"))
def finding_says(ctx: Ctx, n: int, quotes: str) -> None:
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    for said in quotes.split('"')[1::2]:
        assert said in ended.finding, (said, ended.finding)


@then(parsers.parse('loop {n:d} records that the chain stops because "{why}"'))
def chain_stops(ctx: Ctx, n: int, why: str) -> None:
    (stopped,) = ctx.payloads(n, ChainStopped)
    assert why in stopped.text, stopped.text
    assert stopped.loop == n + 1


@then(parsers.parse("loop {n:d} ends at once because the chain stopped"))
def ends_at_once(ctx: Ctx, n: int) -> None:
    (ended,) = ctx.payloads(n, LabStopped)
    assert STOPPED_BEFORE in str(ended.model_dump()), ended
    assert not ctx.payloads(n, MoveMade)


@then(parsers.parse("loop {n:d}'s {tool} move records the error, and the loop adopted nothing"))
def move_error(ctx: Ctx, n: int, tool: str) -> None:
    assert ctx.moves(n)[tool].error == "the model's answer held no diagnosis"
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.nothing_adopted
    assert not ctx.payloads(n, ChainStopped)


@then(parsers.parse("loop {n:d} skipped {tools}"))
def skipped(ctx: Ctx, n: int, tools: str) -> None:
    moves = ctx.moves(n)
    for tool in _names(tools):
        assert moves[tool].skipped, moves[tool]
        assert moves[tool].reason.startswith("not made"), moves[tool]


@then(parsers.parse("loop {n:d} made all eight moves"))
def all_moves(ctx: Ctx, n: int) -> None:
    made = [m.move for m in ctx.payloads(n, MoveMade)]
    assert tuple(m.tool for m in made) == MOVES
    assert [m.number for m in made] == list(range(1, 9))
    assert not any(m.skipped for m in made[1:])


@then(parsers.parse("loop {n:d} recorded a plan that is not supported, with its evidence"))
def plan_not_supported(ctx: Ctx, n: int) -> None:
    (plan,) = ctx.payloads(n, PlanRecorded)
    assert not plan.plan.supported
    assert plan.plan.evidence
    assert ctx.result(n).result.plan == plan.record


@then(parsers.parse("loop {n:d} asked for no change set and played no replay"))
def no_change_set(ctx: Ctx, n: int) -> None:
    assert not ctx.asked("implement_change", n)
    assert not ctx.asked("replay_visits", n)


@then(parsers.parse("loop {n:d} played no replay"))
def no_replay(ctx: Ctx, n: int) -> None:
    assert not ctx.asked("replay_visits", n)
    assert not ctx.payloads(n, VisitsReplayed)


@then(parsers.parse('loop {n:d}\'s result is "{verdict}" and says "{text}"'))
def result_says(ctx: Ctx, n: int, verdict: str, text: str) -> None:
    found = ctx.result(n).result
    assert (found.verdict, found.text) == (verdict, text)


@then(parsers.parse('loop {n:d}\'s result is "{verdict}"'))
def result_is(ctx: Ctx, n: int, verdict: str) -> None:
    assert ctx.result(n).result.verdict == verdict, ctx.result(n).result


@then(
    parsers.parse(
        'loop {n:d} asked for a change set 2 times, the second with a reason that says "{why}"'
    )
)
def asked_again(ctx: Ctx, n: int, why: str) -> None:
    first, second = ctx.asked("implement_change", n)
    assert (first.attempt, first.refused) == (1, "")
    assert second.attempt == 2
    assert why in second.refused, second.refused
    refused = [p for p in ctx.payloads(n, AttemptProposed) if p.candidate is None]
    assert len(refused) >= 1
    assert why in refused[0].refused


@then(parsers.parse("loop {n:d} recorded the second change set and went on to its trial"))
def second_recorded(ctx: Ctx, n: int) -> None:
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    proposals = [p for p in ctx.payloads(n, AttemptProposed) if p.candidate is not None]
    assert [p.attempt for p in proposals] == [2]
    assert proposals[0].candidate == changed.candidate
    assert len(ctx.replays("trial-", n)) == 1


@then(parsers.parse("loop {n:d} played its trial and no held-out or pinned replay"))
def trial_only(ctx: Ctx, n: int) -> None:
    assert [r.purpose for r in ctx.payloads(n, VisitsReplayed)] == ["trial"]
    assert [a[3][:6] for a in ctx.asked("replay_visits", n)] == ["trial-"]
    assert not ctx.payloads(n, PinnedSetRecorded)


def _strings(value: Any, path: str = "") -> list[tuple[str, str]]:
    """Every string an ask holds, with where it is."""
    if isinstance(value, str):
        return [(path, value)]
    if isinstance(value, BaseModel):
        return _strings(value.model_dump(mode="json"), path)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return [
            found
            for f in dataclasses.fields(value)
            for found in _strings(getattr(value, f.name), f"{path}.{f.name}")
        ]
    if isinstance(value, dict):
        return [
            found
            for key, item in value.items()  # pyright: ignore[reportUnknownVariableType]
            for found in _strings(item, f"{path}.{key}")
        ]
    if isinstance(value, list | tuple):
        return [found for item in value for found in _strings(item, path)]  # pyright: ignore[reportUnknownVariableType]
    return []


@then(
    "no ask of the diagnostic, the performance or the tracker agent names a held-out task or a "
    "visit of one"
)
def no_held_out(ctx: Ctx) -> None:
    asks = [
        (name, ask)
        for name, _, ask in ctx.calls
        if name in ("diagnose_loop", "plan_change", "implement_change", "track_loop")
    ]
    assert {name for name, _ in asks} == {
        "diagnose_loop", "plan_change", "implement_change", "track_loop"
    }  # fmt: skip
    for name, ask in asks:
        for path, text in _strings(ask):
            assert text not in HELD_OUT, (name, path, text)
            assert not any(f"SYN{task}X" in text for task in HELD_OUT), (name, path, text)
            if path.endswith(".task"):
                assert text not in HELD_OUT
    # What the loop measured them on did hold them: the test would see one.
    held = {t.task for r in ctx.payloads(1, VisitsReplayed) if r.purpose == "held_out"
            for t in r.targets}  # fmt: skip
    assert held
    assert held <= HELD_OUT


@then(parsers.parse('loop {n:d}\'s track move records the error and "nothing remembered"'))
def track_error(ctx: Ctx, n: int) -> None:
    move = ctx.moves(n)["track"]
    assert move.error == "the memory server did not answer"
    assert move.text == "nothing remembered"


@then(parsers.parse("loop {n:d} recorded no memory entry and finished"))
def no_entry(ctx: Ctx, n: int) -> None:
    assert not ctx.payloads(n, MemoryWritten)
    assert ctx.payloads(n, AgentLoopFinished)
    assert ctx.payloads(n, LabStopped)
    assert not ctx.payloads(n, ChainStopped)


@then(parsers.parse('loop {n:d}\'s {tool} move records "not admitted"'))
def move_not_admitted(ctx: Ctx, n: int, tool: str) -> None:
    assert (ctx.moves(n)[tool].error or "").startswith("not admitted")


@then(parsers.parse("loop {n:d} made no move after {tool}, each recorded as skipped"))
def none_after(ctx: Ctx, n: int, tool: str) -> None:
    moves = ctx.moves(n)
    later = MOVES[MOVES.index(tool) + 1 :]  # type: ignore[arg-type]
    assert later
    assert all(moves[t].skipped for t in later)
    for name in ("plan_change", "implement_change", "track_loop")[
        ("plan", "implement", "track").index(later[0]) if later[0] in ("plan", "implement") else 2 :
    ]:
        assert not ctx.asked(name, n), name
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.nothing_adopted


@then(
    parsers.parse(
        "each move of loop {n:d} has its number, its reason and its seconds, and the agents' "
        "moves their tokens"
    )
)
def moves_whole(ctx: Ctx, n: int) -> None:
    moves = ctx.moves(n)
    for move in moves.values():
        assert move.reason
        assert move.seconds >= 0
    for tool in ("diagnose", "plan", "implement", "track"):
        assert moves[tool].tokens == 10_000, (tool, moves[tool])
    for tool in ("observe", "trial", "run_loop"):
        assert moves[tool].episodes > 0, tool


@then("the plan, implement and run_loop moves name the records they returned")
def moves_records(ctx: Ctx) -> None:
    moves = ctx.moves(1)
    assert moves["plan"].record == ctx.payloads(1, PlanRecorded)[0].record
    assert moves["implement"].record == ctx.payloads(1, ChangeSetRecorded)[0].record
    assert moves["run_loop"].record == ctx.result(1).record


@then("no agent was asked twice and no survey, trial or held-out replay was played twice")
def nothing_twice(ctx: Ctx) -> None:
    for name in AGENT_CALLS:
        assert len(ctx.asked(name)) == 1, (name, len(ctx.asked(name)))
    assert sorted(ctx.asked("survey")) == ["dev", "kai"]
    assert len(ctx.replays("trial-")) == 1
    assert len(ctx.replays("held-out-")) == 1
    assert len(ctx.replays("pinned-kai")) == 1
    for kind in (PlanRecorded, ChangeSetRecorded, ResultRecorded, AgentLoopFinished, ClassNamed):
        assert len(ctx.payloads(1, kind)) == 1, kind


@then("the airline's and the telecom's partitions were assigned before any survey was played")
def assigned_first(ctx: Ctx) -> None:
    names = [n for n, _, _ in ctx.calls]
    assert names.count("assign") == 1
    assert names.index("assign") < names.index("survey")
    assert set(ctx.asked("assign")[0]) == {"airline", "telecom"}


@then(
    parsers.parse(
        "loop {n:d}'s observe move played both surveys and loop {n:d}'s index move followed it"
    )
)
def observe_played(ctx: Ctx, n: int) -> None:
    moves = ctx.moves(n)
    surveys = ctx.payloads(n, SurveyRecorded)
    assert len(surveys) == 2
    assert not moves["observe"].skipped
    assert moves["observe"].episodes == sum(len(s.visits) for s in surveys)
    assert not moves["index"].skipped
    assert "interactions added" in moves["index"].text
    names = [x for x, _, _ in ctx.calls]
    assert names.index("survey") < names.index("index_loop") < names.index("diagnose_loop")


@then(
    parsers.parse("loop {n:d}'s observe move is skipped, its reason naming the run it copied from")
)
def observe_copied(ctx: Ctx, n: int) -> None:
    move = ctx.moves(n)["observe"]
    assert move.skipped, move
    assert ctx.logs[0][0] in move.reason, move
    assert not ctx.asked("survey", n)


@then(parsers.parse("loop {n:d} played no reference and no pinned set"))
def nothing_up_front(ctx: Ctx, n: int) -> None:
    assert not ctx.payloads(n, ReferenceRecorded)
    assert not ctx.payloads(n, PinnedSetRecorded)
    assert not [w for w in ctx.asked("processes", n) if w.startswith("processes-baseline")]


@then(
    "the diagnostic agent was told that this experiment's start is in effect and no other "
    "experiment's adoption is"
)
def told_in_effect(ctx: Ctx) -> None:
    (ask,) = ctx.asked("diagnose_loop")
    assert f"The configuration in effect is the start of this experiment ({NAME})" in ask.question
    assert "No adoption of another experiment is in effect" in ask.question


@then(
    "it was told that the surveys' cases were played on it, and that other experiments' cases "
    "were not"
)
def told_cases(ctx: Ctx) -> None:
    (ask,) = ctx.asked("diagnose_loop")
    assert 'case ids that begin "survey-"' in ask.question
    assert "cases of other experiments were played on other configurations" in ask.question


@then("it was told that a class's query names no run, loop, experiment or case")
def told_query(ctx: Ctx) -> None:
    (ask,) = ctx.asked("diagnose_loop")
    assert "names no run, loop, experiment or case id" in ask.question


@then(
    "the diagnostic agent was asked for the organisation's failure classes, naming Dev and Kai "
    "and no earlier result"
)
def diagnostic_asked(ctx: Ctx) -> None:
    (ask,) = ctx.asked("diagnose_loop")
    assert ask.scope == "the organisation"
    assert ask.loop == 1
    assert "Dev at the" in ask.question
    assert "Kai at the" in ask.question
    assert "no earlier result" in ask.question


@then(
    'the diagnostic agent\'s question says a diagnosis names one of the agents in "agent" and '
    "its department, and that a class two agents share is two diagnoses"
)
def one_agent_a_diagnosis(ctx: Ctx) -> None:
    (ask,) = ctx.asked("diagnose_loop")
    assert ONE_AGENT in ask.question
    assert "`agent`" in ONE_AGENT
    assert "`department`" in ONE_AGENT
    assert "two diagnoses" in ONE_AGENT


@then(
    parsers.parse(
        "loop {n:d} recorded {count:d} diagnoses, each with its counts on both partitions, its "
        "experiment run 1 and its loop"
    )
)
def diagnoses_recorded(ctx: Ctx, n: int, count: int) -> None:
    found = ctx.payloads(n, DiagnosisRecorded)
    assert len(found) == count
    for d in found:
        assert d.counts is not None
        assert d.counts.learning
        assert d.counts.held_out
        assert (d.experiment, d.experiment_run, d.loop) == (NAME, 1, n)


@then(parsers.parse("the diagnostic agent was asked {count:d} time"))
def diagnostic_count(ctx: Ctx, count: int) -> None:
    assert len(ctx.asked("diagnose_loop")) == count


@then(
    parsers.parse(
        "loop {n:d}'s diagnose move is skipped, its reason naming the diagnosis of loop {m:d} "
        "it took"
    )
)
def diagnose_reused(ctx: Ctx, n: int, m: int) -> None:
    move = ctx.moves(n)["diagnose"]
    assert move.skipped
    assert f"in learning loop {m}" in move.reason
    assert move.record in {d.record for d in ctx.payloads(m, DiagnosisRecorded)}
    assert not ctx.payloads(n, DiagnosisRecorded)
    (named,) = ctx.payloads(n, ClassNamed)
    assert named.diagnosis == move.record


@then(parsers.parse("loop {n:d}'s class is Dev's"))
def class_dev(ctx: Ctx, n: int) -> None:
    (named,) = ctx.payloads(n, ClassNamed)
    assert named.failure_class.agent == "dev"


@then(
    parsers.parse(
        "the diagnostic agent was asked {count:d} times, the second naming loop 1's result"
    )
)
def diagnostic_earlier(ctx: Ctx, count: int) -> None:
    asks = ctx.asked("diagnose_loop")
    assert len(asks) == count
    assert "learning loop 1: Kai" in asks[1].question
    assert "adopted" in asks[1].question
    # B159.64: so is the performance agent.
    assert any("learning loop 1: Kai" in e for e in ctx.asked("plan_change", 2)[0].earlier)


@then(
    parsers.parse(
        "loop {n:d}'s class is Kai's, its source the diagnosis, naming the diagnosis's record"
    )
)
def class_kai(ctx: Ctx, n: int) -> None:
    (named,) = ctx.payloads(n, ClassNamed)
    found = named.failure_class
    assert (found.agent, found.source, found.kind) == ("kai", "diagnosis", "diagnosis")
    by_record = {d.record: d for d in ctx.payloads(n, DiagnosisRecorded)}
    assert named.diagnosis in by_record
    assert found.statement == by_record[named.diagnosis].diagnosis.failure_class
    # The most failed held-out cases: Kai's 9 against Dev's 6.
    failed = {
        d.diagnosis.agent: d.counts.held_out - d.counts.held_out_passed
        for d in by_record.values() if d.counts is not None
    }  # fmt: skip
    assert failed == {"kai": 9, "dev": 6}


@then(
    parsers.parse(
        "loop {n:d}'s class has learning tasks {learning} and holds out {held} with {replays:d} "
        "replays a side"
    )
)
def class_tasks(ctx: Ctx, n: int, learning: str, held: str, replays: int) -> None:
    found = ctx.payloads(n, ClassNamed)[0].failure_class
    assert sorted(found.learning) == sorted(_names(learning))
    assert sorted(found.held_out) == sorted(_names(held))
    assert found.replays == replays


@then(
    parsers.parse(
        "loop {n:d}'s class holds out {count:d} of {held} with {replays:d} replays a side"
    )
)
def class_held(ctx: Ctx, n: int, count: int, held: str, replays: int) -> None:
    found = ctx.payloads(n, ClassNamed)[0].failure_class
    assert len(found.held_out) == count
    assert set(found.held_out) < set(_names(held))
    assert found.replays == replays


@then(
    "the performance agent was asked for a plan with the diagnosis, its counts, Kai's "
    "configuration and the learning visits"
)
def plan_asked(ctx: Ctx) -> None:
    (ask,) = ctx.asked("plan_change")
    (named,) = ctx.payloads(1, ClassNamed)
    assert (ask.agent, ask.store, ask.record) == ("kai", "telecom", named.diagnosis)
    assert ask.counts.held_out == 9
    assert ask.diagnosis.failure_class
    assert ask.config.of_agent("kai") is not None
    assert sorted(v.task for v in ask.learning) == ["t1", "t3", "t5"]
    (change,) = ctx.asked("implement_change")
    assert change.plan == ctx.payloads(1, PlanRecorded)[0].plan


@then(
    parsers.parse(
        "loop {n:d} recorded the plan answering the diagnosis and the change set answering the plan"
    )
)
def records_answer(ctx: Ctx, n: int) -> None:
    (named,) = ctx.payloads(n, ClassNamed)
    (plan,) = ctx.payloads(n, PlanRecorded)
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    assert plan.answers == (named.diagnosis,)
    assert plan.plan.diagnoses == (named.diagnosis,)
    assert changed.answers == (plan.record,)
    assert changed.change_set.plan == plan.record
    assert changed.change_set.agent == "kai"
    assert changed.change_set.changes
    assert (plan.experiment_run, changed.experiment_run) == (1, 1)


@then(parsers.parse("loop {n:d} recorded the change set's candidate as a proposal of its step"))
def candidate_proposed(ctx: Ctx, n: int) -> None:
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    (proposal,) = ctx.payloads(n, AttemptProposed)
    assert proposal.candidate == changed.candidate
    assert proposal.lines


@then(
    parsers.parse(
        "loop {n:d}'s trial played {tasks:d} failed learning tasks {plays:d} times a side, "
        "recorded with the purpose trial"
    )
)
def trial_played(ctx: Ctx, n: int, tasks: int, plays: int) -> None:
    (trial,) = [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "trial"]
    assert len(trial.targets) == tasks
    assert {t.task for t in trial.targets} < {"t1", "t3", "t5"}
    assert [len(arm) for arm in trial.changed] == [plays] * tasks
    assert [len(arm) for arm in trial.unchanged] == [plays] * tasks
    assert not trial.verdict.adopted


@then(parsers.parse("loop {n:d} played Kai's pinned set after its trial, and no pinned set of Dev"))
def pinned_lazily(ctx: Ctx, n: int) -> None:
    (pinned,) = ctx.payloads(n, PinnedSetRecorded)
    assert pinned.agent == "kai"
    works = [a[3] for a in ctx.asked("replay_visits", n)]
    assert works.index("pinned-kai") > next(i for i, w in enumerate(works) if w[:6] == "trial-")


@then(
    parsers.parse(
        "loop {n:d} replayed its held-out and its pinned tasks, and adopted the change set"
    )
)
def adopted(ctx: Ctx, n: int) -> None:
    purposes = [r.purpose for r in ctx.payloads(n, VisitsReplayed)]
    assert sorted(str(p) for p in purposes) == ["held_out", "pinned", "trial"]
    (step,) = ctx.payloads(n, LabStepped)
    assert step.outcome in PROMOTED
    assert step.agent == "kai"
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.adopted == (step.step,)
    assert ended.agent == "kai"


@then(
    parsers.parse(
        "loop {n:d} played the reference's missing plays with the run after the adoption, and "
        "was checked against it"
    )
)
def reference_lazily(ctx: Ctx, n: int) -> None:
    kinds = [type(e.payload).__name__ for e in ctx.logs[n - 1][1]]
    assert kinds.index("ReferenceRecorded") > kinds.index("LabStepped")
    (reference,) = ctx.payloads(n, ReferenceRecorded)
    assert len(reference.plays) == 3
    assert [r.purpose for r in ctx.payloads(n, ScenariosRan)].count("after") == 1
    (checked,) = ctx.payloads(n, LoopChecked)
    assert not checked.reverted


@then(
    parsers.parse(
        "loop {n:d}'s result is \"adopted\" with both arms' counts on the trial and the held-out "
        "tasks, the pinned set's and a gain of 100 points"
    )
)
def result_whole(ctx: Ctx, n: int) -> None:
    found = ctx.result(n).result
    assert found.verdict == "adopted"
    assert found.gain_points == 100
    assert found.trial_with
    assert found.trial_without
    assert found.trial_with.played == 6
    assert found.held_with
    assert found.held_without
    assert (found.held_with.passed, found.held_with.played) == (18, 18)
    assert (found.held_without.passed, found.won, found.lost) == (0, 18, 0)
    assert found.pinned_with
    assert found.pinned_without
    assert found.p is not None
    assert found.plan
    assert found.change_set
    assert found.tokens > 0


@then("the chain's end played the final checkpoint")
def final_played(ctx: Ctx) -> None:
    assert any(w.startswith("processes-final") for w in ctx.asked("processes"))


@then("no loop played a reference, a pinned set or a final checkpoint")
def nothing_lazy(ctx: Ctx) -> None:
    for n in range(1, len(ctx.logs) + 1):
        assert not ctx.payloads(n, PinnedSetRecorded)
        assert not ctx.asked("replay_visits", n) or not ctx.replays("pinned-", n)
    works = ctx.asked("processes")
    assert not [w for w in works if w.startswith(("processes-baseline", "processes-final"))]


@then(parsers.parse('the last run\'s end says "{text}"'))
def end_says(ctx: Ctx, text: str) -> None:
    (ended,) = ctx.payloads(len(ctx.logs), LabStopped)
    assert text in str(ended.model_dump()), ended


@then(
    "the tracker agent was asked 1 time with the loop's diagnosis, plan, change set, result and "
    "figures"
)
def tracker_asked(ctx: Ctx) -> None:
    (ask,) = ctx.asked("track_loop")
    assert ask.result == ctx.result(1).result
    assert ask.plan is not None
    assert ask.change_lines
    assert ask.record == ctx.payloads(1, ClassNamed)[0].diagnosis
    assert {"verdict", "gain_points", "minutes_by_stage", "class_counts", "rate"} <= set(
        ask.figures
    )


@then(
    parsers.parse(
        "loop {n:d} recorded {count:d} memory entries, to the agent's bank and the precedents"
    )
)
def entries(ctx: Ctx, n: int, count: int) -> None:
    found = ctx.payloads(n, MemoryWritten)
    assert [m.entry.bank for m in found] == ["agent", "precedents"][:count]
    assert all(m.loop == n and m.entry.version == 1 for m in found)
    assert ctx.moves(n)["track"].text.startswith(f"{count} entries written")


@then(parsers.parse("loop {n:d}'s result has a gain of {points:d} points"))
def gain(ctx: Ctx, n: int, points: int) -> None:
    assert ctx.result(n).result.gain_points == points


# --- The demo's experiment (B159.50) -------------------------------------------------------------

CLASSES = "layers-commerce-classes-workstation-1"


@when(parsers.parse('the experiment "{name}" of the demo is loaded'))
def demo_loaded(ctx: Ctx, name: str) -> None:
    settings = settings_for(ctx.root, ctx.tmp / "runs")
    for spec_name in (name, CLASSES):
        found = load_layers(
            spec_file(ctx.root, "constitution", spec_name), spec_name,
            models=settings.workspace.models, profile="workstation_fast",
        )  # fmt: skip
        assert isinstance(found, LoadedLab), found
        ctx.demo[spec_name] = found


@then(
    "it names the harness's agents kai and dev, three loops, the lab runner and a pinned "
    "margin of 0.3"
)
def demo_harness(ctx: Ctx) -> None:
    found = ctx.demo["harness-commerce-workstation-1"].spec
    assert found.harness is not None
    assert found.classes is None
    assert found.harness.agents == ("kai", "dev")
    assert (found.seeds, found.chain, found.subject) == ((0, 1, 2), True, "scenarios")
    assert found.lab_runner == "claude-code"
    assert found.harness.pinned.margin == 0.3


@then(
    "it starts from the checkpoint of the class loop's experiment, with the same layers and budget"
)
def demo_same(ctx: Ctx) -> None:
    mine = ctx.demo["harness-commerce-workstation-1"].spec
    theirs = ctx.demo[CLASSES].spec
    for name in (
        "profile", "lab_runner", "layers", "budget", "out_of_reach", "baseline",
        "starting_checkpoint", "plays", "reference_plays", "policy", "screen",
    ):  # fmt: skip
        assert getattr(mine, name) == getattr(theirs, name), name


# --- The report (B159.72) ------------------------------------------------------------------------


def _report(ctx: Ctx, n: int) -> str:
    return render_scenarios(scenarios_report(ctx.logs[n - 1][1]))


def _last_line(ctx: Ctx, n: int) -> str:
    return ctx.payloads(n, LabStopped)[-1].text


@then(parsers.parse('each loop\'s report leads with "{report}" and its last line with "{line}"'))
def leads(ctx: Ctx, report: str, line: str) -> None:
    for n in range(1, len(ctx.logs) + 1):
        assert _report(ctx, n).startswith(report), _report(ctx, n)[:200]
        assert _last_line(ctx, n).startswith(line), _last_line(ctx, n)


@then(parsers.parse('loop 1\'s last line says "{first}" and loop 2\'s "{second}"'))
def last_lines(ctx: Ctx, first: str, second: str) -> None:
    assert first in _last_line(ctx, 1)
    assert second in _last_line(ctx, 2)


@then(parsers.parse('loop 1\'s report says "{first}" and loop 2\'s "{second}"'))
def report_says(ctx: Ctx, first: str, second: str) -> None:
    assert first in _report(ctx, 1).splitlines()[0]
    assert second in _report(ctx, 2).splitlines()[0]
