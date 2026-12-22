"""Step definitions for features/class_loops.feature (design note 158). Offline: the synthetic
world's survey and class loops through the runner."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    Actor,
    AgentsRanked,
    AttemptProposed,
    ClassNamed,
    LabStepped,
    LabStopped,
    Log,
    LoopChecked,
    ReferenceRecorded,
    ScenariosRan,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.lab_types import LabConfig, LabLayer
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    LabRunner,
    LoadedLab,
    StepFailedError,
    lab_run_name,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_scenarios import HELD_OUT_WORDS
from habitat_control.shell.lab_scenarios_synthetic import (
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("class_loops.feature")

NAME = "layers-commerce-classes-test"
BASE = "layers-commerce-memory-workstation"
LAB = Actor(kind="system", id="lab")
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}  # fmt: skip


class Store:
    def __init__(self, root: Path, data: Path, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Any, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


@dataclass
class Seen:
    """The synthetic executor with every survey, play, plan and attempt it was asked for
    recorded, and learners that may write a change carrying a given word."""

    inner: Any
    calls: dict[str, list[Any]]
    leaky: list[str | None]
    agent: str | None = None

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def for_agent(self, agent: str, store: str) -> "Seen":
        return Seen(self.inner.for_agent(agent, store), self.calls, self.leaky, agent)

    def survey_visits(self, *args: Any) -> Any:
        self.calls.setdefault("survey", []).append(args)
        return self.inner.survey_visits(*args)

    def processes(self, config: Any, layout: str, work: str) -> Any:
        self.calls.setdefault("processes", []).append(work)
        return self.inner.processes(config, layout, work)

    def replay_visits(self, *args: Any) -> Any:
        self.calls.setdefault("replays", []).append(args)
        return self.inner.replay_visits(*args)

    def plan_loop(self, ask: Any) -> Any:
        self.calls.setdefault("plans", []).append(ask)
        return self.inner.plan_loop(ask)

    def attempt(self, ask: AttemptAsk) -> Attempted:
        self.calls.setdefault("asks", []).append(ask)
        found = self.inner.attempt(ask)
        if self.leaky:
            word = self.leaky.pop(0) if len(self.leaky) > 1 else self.leaky[0]
            if word is not None:
                return Attempted(
                    surface=found.surface, analysis=found.analysis, candidate=found.candidate,
                    lines=(*found.lines, f"+ p1: keep the trip from {word}"),
                )  # fmt: skip
        return found


@dataclass
class Ctx:
    tmp: Path
    root: Path
    world: ScenarioWorld = field(default_factory=lambda: ScenarioWorld(attempts=QUIET))
    classes: dict[str, Any] = field(default_factory=dict[str, Any])
    more: dict[str, Any] = field(default_factory=dict[str, Any])
    named_logs: dict[str, Log] = field(default_factory=dict[str, Log])
    logs: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])
    calls: dict[str, list[Any]] = field(default_factory=dict[str, list[Any]])
    leaky: list[str | None] = field(default_factory=list[str | None])
    failed: str = ""
    batch: int = 0

    def loaded(self, seeds: int) -> LoadedLab:
        data = yaml.safe_load(
            spec_file(self.root, "constitution", BASE).read_text(encoding="utf-8")
        )
        data["seeds"] = list(range(seeds))
        data["baseline"] = None
        del data["layers"]["model"]
        data["classes"] = self.classes
        data.update(self.more)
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


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _run(ctx: Ctx, seeds: int) -> None:
    ctx.batch += 1
    ctx.logs = []
    loaded = ctx.loaded(seeds)
    data = ctx.tmp / f"runs-{ctx.batch}"
    for seed in loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
            earlier_logs=tuple(reversed(ctx.logs)), named_logs=ctx.named_logs,
        )  # fmt: skip
        store = Store(ctx.root, data, run_id, seed)
        runner = LabRunner(
            store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
            executor=Seen(inner, ctx.calls, ctx.leaky),  # type: ignore[arg-type]
            synthetic=True,
        )  # fmt: skip
        try:
            runner.run()
        finally:
            ctx.logs.append((run_id, store.read()))


def _agents(text: str) -> list[str]:
    return [a.strip() for a in text.split(",")]


# --- The worlds and specs ------------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET)


@given(parsers.parse("a class spec for {agents} that only plays the survey"))
def survey_only(ctx: Ctx, agents: str) -> None:
    ctx.classes = {"agents": _agents(agents), "survey_only": True}


@given(parsers.parse('a class spec for {agents} whose survey is "{name}"'))
def survey_from(ctx: Ctx, agents: str, name: str) -> None:
    ctx.classes = {"agents": _agents(agents), "survey_from": name}


@given(
    parsers.parse(
        'a class spec for {agents} with three plays and ten reference plays from "{name}"'
    )
)
def reference_from(ctx: Ctx, agents: str, name: str) -> None:
    ctx.classes = {"agents": _agents(agents)}
    ctx.more = {"plays": 3, "reference_plays": 10, "reference_from": name}


@given(parsers.parse("a class spec for {agents}"))
def class_spec(ctx: Ctx, agents: str) -> None:
    ctx.classes = {"agents": _agents(agents)}


def _survey_log(ctx: Ctx, agents: list[str]) -> Log:
    ctx.classes = ctx.classes or {"agents": ["dev", "kai"]}
    loaded = ctx.loaded(1)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id="sim-survey", world=ctx.world
    )
    config = inner.start_record(inner.plan()).config
    store = Store(ctx.root, ctx.tmp / "named", "sim-survey", 0)
    stores = {"dev": "airline", "kai": "telecom"}
    for agent in agents:
        tasks = tuple(t for t, _ in ctx.world.survey[agent])
        store.append(
            SurveyRecorded(
                agent=agent, store=stores[agent], tasks=tasks,
                visits=inner.survey_visits(config, agent, stores[agent], tasks, "named"),
            ),
            LAB, datetime.now(UTC),
        )  # fmt: skip
    return store.read()


@given(parsers.parse('a run that surveyed dev and kai, named "{name}"'))
def named_survey(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _survey_log(ctx, ["dev", "kai"])


@given(parsers.parse('a run that surveyed dev only, named "{name}"'))
def named_survey_dev(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _survey_log(ctx, ["dev"])


def _reference_log(ctx: Ctx, other: bool) -> Log:
    ctx.classes = ctx.classes or {"agents": ["dev", "kai"]}
    loaded = ctx.loaded(1)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id="sim-reference", world=ctx.world
    )
    config = inner.start_record(inner.plan()).config
    if other:
        config = LabConfig(agents={})
    played = [inner.processes(config, "scenarios", f"ref-{n}").journeys for n in range(10)]
    store = Store(ctx.root, ctx.tmp / "reference", "sim-reference", 0)
    store.append(
        ScenariosRan(purpose="start", layout="scenarios", config=config, journeys=played[0]),
        LAB, datetime.now(UTC),
    )  # fmt: skip
    store.append(ReferenceRecorded(layout="scenarios", plays=tuple(played)), LAB, datetime.now(UTC))
    return store.read()


@given(
    parsers.parse(
        'a run that played the start\'s configuration ten times as its reference, named "{name}"'
    )
)
def named_reference(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _reference_log(ctx, other=False)


@given(
    parsers.parse(
        'a run that played another configuration ten times as its reference, named "{name}"'
    )
)
def named_other_reference(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _reference_log(ctx, other=True)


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


@given("a context change for Dev that fixes its class on every task")
def fixes_class(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts={**QUIET, ("dev", "prompt"): (12.0, 0.0)})


@given("a context change for Dev that fixes its class and breaks the tasks it passed")
def breaks_canaries(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts={**QUIET, ("dev", "prompt"): (12.0, -12.0)})


@given(
    parsers.parse('learners for Dev whose first change carries "{word}" and whose second does not')
)
def leaky_once(ctx: Ctx, word: str) -> None:
    ctx.leaky = [word, None]


@given(parsers.parse('learners for Dev whose changes always carry "{word}"'))
def leaky_always(ctx: Ctx, word: str) -> None:
    ctx.leaky = [word]


# --- Running -------------------------------------------------------------------------------------


@when(parsers.parse("it runs {count:d} class loop"))
@when(parsers.parse("it runs {count:d} class loops"))
def runs(ctx: Ctx, count: int) -> None:
    _run(ctx, count)


@when("it runs 1 class loop, expecting it to fail")
def runs_failing(ctx: Ctx) -> None:
    with pytest.raises(StepFailedError) as raised:
        _run(ctx, 1)
    ctx.failed = raised.value.text


# --- The survey ----------------------------------------------------------------------------------


@then(
    parsers.parse(
        'it failed saying "{agent}" is not an agent seated alone at a store, and no survey was '
        "played"
    )
)
def not_alone(ctx: Ctx, agent: str) -> None:
    assert f'"{agent}" is not an agent seated alone at a store' in ctx.failed, ctx.failed
    assert not ctx.calls.get("survey")
    assert not ctx.payloads(1, SurveyRecorded)


@then(
    "loop 1 recorded a survey of dev without tasks 14 and 33 and a survey of kai, before its "
    "ranking"
)
def surveyed(ctx: Ctx) -> None:
    found = {s.agent: s for s in ctx.payloads(1, SurveyRecorded)}
    assert set(found) == {"dev", "kai"}
    assert "14" not in found["dev"].tasks
    assert "33" not in found["dev"].tasks
    assert found["dev"].tasks == ("0", "1", "3", "4", "5", "7", "9", "10", "11", "12")
    assert [v.task for v in found["dev"].visits] == list(found["dev"].tasks)
    log = ctx.loop(1)
    last_survey = max(e.seq for e in log if isinstance(e.payload, SurveyRecorded))
    ranked = min(e.seq for e in log if isinstance(e.payload, AgentsRanked))
    assert last_survey < ranked


@then("each agent's drawn tasks were played once each, both agents' surveys asked together")
def played_once(ctx: Ctx) -> None:
    calls = ctx.calls["survey"]
    assert sorted(c[1] for c in calls) == ["dev", "kai"]
    for config, agent, store, tasks, work in calls:
        assert len(tasks) == len(set(tasks))
        assert work == f"survey-{agent}"
        del config, store


@then("loop 2 recorded loop 1's surveys, copied from loop 1's run, and played no survey")
def copied_survey(ctx: Ctx) -> None:
    first = {s.agent: s for s in ctx.payloads(1, SurveyRecorded)}
    second = {s.agent: s for s in ctx.payloads(2, SurveyRecorded)}
    assert set(second) == {"dev", "kai"}
    for agent, record in second.items():
        assert record.visits == first[agent].visits
        assert record.source == ctx.logs[0][0]
    assert len(ctx.calls["survey"]) == 2


@then("loop 1 recorded both surveys and ended saying the survey only, with no ranking")
def survey_only_ended(ctx: Ctx) -> None:
    assert {s.agent for s in ctx.payloads(1, SurveyRecorded)} == {"dev", "kai"}
    stopped = ctx.payloads(1, LabStopped)
    assert stopped
    assert stopped[-1].text.startswith("the survey only")
    assert not ctx.payloads(1, AgentsRanked)


@then(parsers.parse('loop 1\'s surveys are those of "{name}", and no survey was played'))
def named_survey_copied(ctx: Ctx, name: str) -> None:
    theirs = {e.payload.agent: e.payload for e in ctx.named_logs[name]
              if isinstance(e.payload, SurveyRecorded)}  # fmt: skip
    mine = {s.agent: s for s in ctx.payloads(1, SurveyRecorded)}
    assert set(mine) == set(theirs)
    for agent, record in mine.items():
        assert record.visits == theirs[agent].visits
        assert record.source == name
    assert not ctx.calls.get("survey")


@then(
    parsers.parse('it failed saying "{name}" recorded no survey of kai, and no survey was played')
)
def named_survey_missing(ctx: Ctx, name: str) -> None:
    assert f'"{name}" recorded no survey of kai' in ctx.failed, ctx.failed
    assert not ctx.calls.get("survey")


@then(
    parsers.parse(
        'loop 1 recorded the reference of "{name}" with its ten plays, and played no reference'
    )
)
def reference_copied(ctx: Ctx, name: str) -> None:
    (found,) = ctx.payloads(1, ReferenceRecorded)
    assert found.source == name
    assert len(found.plays) == 10
    assert not [w for w in ctx.calls.get("processes", []) if "baseline-play" in w]


@then(
    parsers.parse(
        'it failed saying "{name}" was played with another configuration than the start\'s, and '
        "no survey was played"
    )
)
def reference_other(ctx: Ctx, name: str) -> None:
    assert f'"{name}" was played with another configuration than the start\'s' in ctx.failed
    assert not ctx.calls.get("survey")


# --- The class and its one step ------------------------------------------------------------------


def _class(ctx: Ctx, number: int) -> Any:
    (found,) = ctx.payloads(number, ClassNamed)
    return found.failure_class


@then(
    "loop 1 is Dev's and named the fixed class wrong_write over five tasks, two learning and "
    "three held out, with two canaries"
)
def fixed(ctx: Ctx) -> None:
    found = _class(ctx, 1)
    assert (found.agent, found.source, found.kind) == ("dev", "fixed", "wrong_write")
    assert found.tasks == ("0", "1", "3", "4", "5")
    assert (len(found.learning), len(found.held_out), len(found.canaries)) == (2, 3, 2)
    assert set(found.canaries) <= {"10", "11", "12"}
    assert found.replays == 6


@then(parsers.parse("loop 1 ran one step, the {word} step, and no other"))
def one_step(ctx: Ctx, word: str) -> None:
    layer = {"context": "prompt", "harness": "harness", "environment": "environment"}[word]
    stepped = {s.layer for s in ctx.payloads(1, LabStepped) if s.agent == "dev"}
    assert stepped == {layer}, stepped


@then(parsers.parse('loop 1 named the planner\'s class "{statement}" at the {layer}'))
def planner_named(ctx: Ctx, statement: str, layer: str) -> None:
    found = _class(ctx, 1)
    assert (found.source, found.statement, found.layer) == ("planner", statement, layer)
    assert ctx.calls["plans"][0].classes == 5


@then(parsers.parse('loop 1 named the fixed class, discarding the planner\'s because "{why}"'))
def planner_discarded(ctx: Ctx, why: str) -> None:
    found = _class(ctx, 1)
    assert found.source == "fixed"
    assert found.discarded == f"the planner's class was discarded: {why}", found.discarded


@then("loop 1 is Dev's and loop 2 is Kai's")
def turns(ctx: Ctx) -> None:
    assert ctx.payloads(1, AgentsRanked)[-1].chosen == "dev"
    assert ctx.payloads(2, AgentsRanked)[-1].chosen == "kai"


@then(
    "the step's learners read the visits of its two learning tasks only, its focus the class's "
    "statement, and were told the change is measured on tasks they have not seen"
)
def learners_read(ctx: Ctx) -> None:
    found = _class(ctx, 1)
    ask = ctx.calls["asks"][0]
    assert ask.diagnosed is not None
    assert sorted(r.task_id for r in ask.diagnosed.runs) == sorted(found.learning)
    assert ask.focus == found.statement
    assert HELD_OUT_WORDS in ask.earlier
    assert ask.screened_at == (HELD_OUT_WORDS,)


@then(
    "the step's screen asked at the failure points of its three held-out tasks and at its "
    "canaries' decisions, and at no learning task"
)
def screened_at(ctx: Ctx) -> None:
    found = _class(ctx, 1)
    ran = ctx.payloads(1, ScreenRan)
    assert ran
    points = ran[0].points
    assert sorted(p.task_id for p in points if p.failure) == sorted(found.held_out)
    canaries = {p.task_id for p in points if not p.failure}
    assert canaries
    assert canaries <= set(found.canaries)
    assert not {p.task_id for p in points} & set(found.learning)


@then(
    "loop 1 replayed its three held-out tasks 6 times a side and its two canaries 4 times a "
    "side, in one round"
)
def replayed(ctx: Ctx) -> None:
    found = {r.purpose: r for r in ctx.payloads(1, VisitsReplayed)}
    held, canaries = found["held_out"], found["canaries"]
    assert len(held.targets) == 3
    assert all(len(t) == 6 for t in held.changed)
    assert len(canaries.targets) == 2
    assert all(len(t) == 4 for t in canaries.changed)
    assert held.step == canaries.step


@then(
    "the context step was adopted on its held-out replays, and the run after it was checked "
    "against the reference"
)
def adopted(ctx: Ctx) -> None:
    stepped = [s for s in ctx.payloads(1, LabStepped) if s.layer == "prompt"]
    assert stepped[-1].outcome == "promoted", stepped[-1].reasons
    assert any("on its held-out tasks:" in r for r in stepped[-1].reasons)
    assert ctx.payloads(1, LoopChecked)


@then(
    "the context step was not adopted, its reasons saying its "
    "canaries lost more pairs than they won"
)
def canaries_refused(ctx: Ctx) -> None:
    stepped = [s for s in ctx.payloads(1, LabStepped) if s.layer == "prompt"]
    assert stepped[-1].outcome == "not_confirmed", stepped[-1].outcome
    said = " ".join(stepped[-1].reasons)
    assert "on its canaries:" in said, said
    assert said.rstrip().endswith("not adopted"), said
    assert not ctx.payloads(1, LoopChecked)


@then(
    parsers.parse(
        'the context step\'s first ask was refused as carrying "{word}", and its second ask was '
        "told why and screened"
    )
)
def leak_once(ctx: Ctx, word: str) -> None:
    proposed = [p for p in ctx.payloads(1, AttemptProposed) if p.layer == "prompt"]
    assert proposed[0].candidate is None
    assert proposed[0].refused == f"carries its learning tasks' specifics: {word}"
    second = [a for a in ctx.calls["asks"] if a.layer == "prompt"][1]
    assert any(f"specifics: {word}" in line for line in second.earlier)
    assert any(r.attempt == 2 for r in ctx.payloads(1, ScreenRan))


@then(
    parsers.parse(
        'the context step proposed nothing after {n:d} asks, each refused as carrying "{word}"'
    )
)
def leak_twice(ctx: Ctx, n: int, word: str) -> None:
    proposed = [p for p in ctx.payloads(1, AttemptProposed) if p.layer == "prompt"]
    assert [p.refused for p in proposed] == [f"carries its learning tasks' specifics: {word}"] * n
    stepped = [s for s in ctx.payloads(1, LabStepped) if s.layer == "prompt"]
    assert stepped[-1].outcome == "nothing_proposed"
    assert not ctx.payloads(1, ScreenRan)
