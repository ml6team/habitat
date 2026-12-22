"""Step definitions for features/workbench_recorded_from_now.feature (design note 150 §9)."""

import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.events import (
    Actor,
    Adopter,
    AgentLoopFinished,
    EpisodeGraded,
    ExperimentStarted,
    JourneyCompleted,
    JourneyStarted,
    LocatedFailure,
    Log,
    Payload,
    ScenariosRan,
)
from habitat_core.lab_types import JourneyRecord, LabConfig, LabLayer, VisitRecord
from habitat_core.verification import VERIFICATION_FILE
from habitat_core.verification_types import VerificationMap
from pytest_bdd import given, scenarios, then, when

from habitat_control.api import create_app
from habitat_control.core.workbench import types as t
from habitat_control.core.workbench.cases import case_row, played_of
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, loop_rows
from habitat_control.core.workbench.reading import read_run
from habitat_control.shell.export import EVENTS, RUNS
from habitat_control.shell.files import FileReports
from habitat_control.shell.lab import LabRunner, LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_scenarios import SCREEN_RULE
from habitat_control.shell.lab_scenarios_synthetic import (
    DEFAULT_SCENARIO_WORLD,
    ScenarioWorld,
    SyntheticScenariosExecutor,
)
from habitat_control.shell.lab_stack_scenarios import ScenariosStackExecutor
from habitat_control.shell.memory import MemoryReports, memory_stores
from habitat_control.shell.runner import ensure_run
from habitat_control.shell.verification import (
    VerificationError,
    load_policy,
    log_map,
    map_json,
    read_map,
    record_map,
    run_map,
)

from .fake_services import copy_reference, settings_for
from .workbench_world import CONSTITUTION, EXPERIMENT, EXPORT, LOOPS, World, episode, started, world

scenarios("workbench_recorded_from_now.feature")

# The fixture is the frontend's recorded export, which an app's image does not hold.
pytestmark = pytest.mark.checkout

NAME = "layers-commerce-memory-workstation"
LOOP = LOOPS[2]
QUIET: dict[tuple[str, LabLayer], tuple[float, float]] = {
    (a, layer): (0.0, 0.0)
    for a in ("gus", "jun", "lena", "dev", "kai", "fatima")
    for layer in ("prompt", "harness", "environment")
}
WORSE = {
    "e4b-low": (-3.0, 0.6),
    "e4b-none": (-3.0, 0.2),
    "qwen2b-low": (-3.0, 0.7),
    "qwen4b-none": (-3.0, 0.3),
}
PASSING = dict.fromkeys(DEFAULT_SCENARIO_WORLD.base, 6.0)
CONTROL = Actor(kind="system", id="control")


@dataclass
class Recording:
    """The synthetic executor, asked to store the run's map as the stack's executor is."""

    inner: Any
    asked: list[Log] = field(default_factory=list[Log])
    fails: bool = False

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def record_verification(self, log: Log) -> None:
        self.asked.append(log)
        if self.fails:
            raise VerificationError("an archive does not match its name")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.world_of_agents: ScenarioWorld = DEFAULT_SCENARIO_WORLD
        self.fails = False
        self.log: Log = ()
        self.said: list[str] = []
        self.executor: Recording | None = None
        self.world: World | None = None
        self.constitution = CONSTITUTION
        self.reports = MemoryReports()
        self.stored: VerificationMap | None = None
        self.data = tmp / "data"
        self.record: Record | None = None
        self.batch = 0


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def _helps() -> ScenarioWorld:
    return ScenarioWorld(
        base={**PASSING, ("shopping_trip", "retail"): -6.0},
        attempts={**QUIET, ("jun", "prompt"): (12.0, 0.0)},
        options=WORSE,
    )


@given("a learning loop in which a change for one agent helps a lot")
def _one_helps(ctx: Ctx) -> None:
    ctx.world_of_agents = _helps()


@given("a learning loop that adopts a change, with an executor whose map cannot be made")
def _map_fails(ctx: Ctx) -> None:
    ctx.world_of_agents = _helps()
    ctx.fails = True


@given("a learning loop in which nothing any agent tries helps")
def _nothing_helps(ctx: Ctx) -> None:
    ctx.world_of_agents = ScenarioWorld(attempts=QUIET, options=WORSE)


@when("the loop is played")
def _play(ctx: Ctx) -> None:
    ctx.batch += 1
    root = copy_reference(ctx.tmp / f"workspace-{ctx.batch}")
    path = spec_file(root, "constitution", NAME)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["seeds"] = [0, 1]
    data["baseline"] = None
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    settings = settings_for(root, ctx.tmp / f"runs-{ctx.batch}")
    loaded = load_layers(path, NAME, models=settings.workspace.models, profile="workstation_fast")
    assert isinstance(loaded, LoadedLab), loaded
    run_id = lab_run_name(NAME, 0, simulated=True)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world_of_agents
    )
    ctx.executor = Recording(inner, fails=ctx.fails)
    store = ensure_run(settings, run_id, 0)
    ctx.said = []
    LabRunner(
        store=store,
        loaded=loaded,
        seed=0,
        executor=ctx.executor,  # type: ignore[arg-type]
        synthetic=True,
        progress=ctx.said.append,
    ).run()
    ctx.log = store.read()


def _end(ctx: Ctx) -> AgentLoopFinished:
    found = [e.payload for e in ctx.log if isinstance(e.payload, AgentLoopFinished)]
    assert len(found) == 1
    return found[0]


@then("the loop's end is recorded, and the run says no verification map was made")
def _end_stands(ctx: Ctx) -> None:
    assert _end(ctx).adopted
    assert ctx.executor is not None
    assert len(ctx.executor.asked) == 1
    assert any("no verification map for this loop" in line for line in ctx.said)


@then("its end names the adopter as the rule called screen")
def _adopter(ctx: Ctx) -> None:
    end = _end(ctx)
    assert end.adopted
    assert not end.nothing_adopted
    assert end.adopted_by == Adopter(by="rule", name=SCREEN_RULE)
    assert SCREEN_RULE == "screen"
    assert end.model_dump(mode="json")["adopted_by"] == {"by": "rule", "name": "screen"}


@then("the executor was asked to store the run's verification map, after the end was recorded")
def _asked(ctx: Ctx) -> None:
    assert ctx.executor is not None
    assert len(ctx.executor.asked) == 1
    held = ctx.executor.asked[0]
    assert isinstance(held[-1].payload, AgentLoopFinished)


@then("its end adopted nothing and names no adopter")
def _no_adopter(ctx: Ctx) -> None:
    end = _end(ctx)
    assert end.nothing_adopted
    assert end.adopted_by is None
    # Unset, the field is not on the envelope: older logs and this one hash alike.
    assert "adopted_by" not in end.model_dump(mode="json")
    assert ctx.executor is not None
    assert len(ctx.executor.asked) == 1


@given("a recorded learning loop and a workspace with no verification policy")
def _no_policy(ctx: Ctx) -> None:
    ctx.world = world()
    ctx.constitution = ctx.tmp / "constitution"
    shutil.copytree(CONSTITUTION, ctx.constitution)
    (ctx.constitution / VERIFICATION_FILE).unlink()


@given("a recorded learning loop and the workspace's verification policy")
def _with_policy(ctx: Ctx) -> None:
    ctx.world = world()


def _loop_log(ctx: Ctx) -> Log:
    assert ctx.world is not None
    log = ctx.world.stores.runs.log(LOOP)
    assert log is not None
    return log.read()


@when("the loop's verification map is recorded")
def _record(ctx: Ctx) -> None:
    assert ctx.world is not None
    stores = ctx.world.stores
    ctx.stored = record_map(
        stores.reports, LOOP, _loop_log(ctx), stores.archives.read, ctx.constitution
    )


@then("nothing is stored, and the run has no verification map to serve")
def _nothing_stored(ctx: Ctx) -> None:
    assert ctx.stored is None
    assert ctx.world is not None
    assert ctx.world.stores.reports.get(LOOP, "verification-map", "json") is None
    assert ctx.world.client().get(f"/api/runs/{LOOP}/verification-map").status_code == 404
    assert ctx.world.asked.archives == []


@then(
    "the map is stored through the reports, under the run, as the map made from its log "
    "and archives"
)
def _stored(ctx: Ctx) -> None:
    assert ctx.world is not None
    assert ctx.stored is not None
    stores = ctx.world.stores
    policy = load_policy(CONSTITUTION)
    assert policy is not None
    made = log_map(_loop_log(ctx), stores.archives.read, policy, run=LOOP, confidence=0.95)
    assert ctx.stored.model_copy(update={"confidence": 0.95}) == made
    body = stores.reports.get(LOOP, "verification-map", "json")
    assert body == map_json(ctx.stored)
    assert (ctx.stored.run, ctx.stored.experiment) == (LOOP, EXPERIMENT)
    # The loop graded 17 open episodes; the map rests on those whose archives the export holds.
    graded = [e for e in _loop_log(ctx) if isinstance(e.payload, EpisodeGraded)]
    assert 0 < ctx.stored.episodes <= len(graded)
    assert ctx.stored.rows
    assert {row.department for row in ctx.stored.rows} >= {"airline", "retail"}


@then("the run's verification map is served, and it is the experiment's check now")
def _served(ctx: Ctx) -> None:
    assert ctx.world is not None
    client = ctx.world.client()
    served = client.get(f"/api/runs/{LOOP}/verification-map")
    assert served.status_code == 200
    assert VerificationMap.model_validate(served.json()) == ctx.stored
    change = t.VerificationChange.model_validate(
        client.get(f"/api/experiments/{EXPERIMENT}/verification").json()
    )
    assert (change.baseline_run, change.now_run) == (None, LOOP)
    assert ctx.stored is not None
    assert [row.check_now for row in change.rows] == [r.recommendation for r in ctx.stored.rows]
    assert all(row.check_baseline is None and not row.changed for row in change.rows)


@then("on the file store it is the file a person's command writes")
def _file(ctx: Ctx) -> None:
    assert ctx.world is not None
    stores = ctx.world.stores
    reports = FileReports(ctx.data)
    found = record_map(reports, LOOP, _loop_log(ctx), stores.archives.read, CONSTITUTION)
    assert found == ctx.stored
    assert read_map(ctx.data / LOOP) == ctx.stored
    assert (ctx.data / LOOP / "verification-map.json").read_text() == map_json(found)  # type: ignore[arg-type]


@given("a stack executor over a run's directory with the recorded loop's log and archives")
def _stack(ctx: Ctx) -> None:
    root = copy_reference(ctx.tmp / "workspace")
    shutil.copyfile(CONSTITUTION / VERIFICATION_FILE, root / "constitution" / VERIFICATION_FILE)
    run_dir = ctx.data / LOOP
    run_dir.mkdir(parents=True)
    shutil.copyfile(EXPORT / RUNS / LOOP / EVENTS, run_dir / EVENTS)
    shutil.copytree(EXPORT / "archives", run_dir / "trajectories")
    settings = settings_for(root, ctx.data)
    ctx.executor = ScenariosStackExecutor(  # type: ignore[assignment]
        settings=settings,
        services=None,  # type: ignore[arg-type]
        run_id=LOOP,
        spec=None,  # type: ignore[arg-type]
        seed=2,
        learners=None,  # type: ignore[arg-type]
    )
    ctx.constitution = root / "constitution"


@when("it records the verification map")
def _stack_records(ctx: Ctx) -> None:
    ctx.world = world()
    executor: Any = ctx.executor
    executor.record_verification(_loop_log(ctx))


@then("the run's directory holds the map, and the reports read it back")
def _stack_stored(ctx: Ctx) -> None:
    found = read_map(ctx.data / LOOP)
    assert found is not None
    assert found == run_map(ctx.data / LOOP, ctx.constitution)
    assert FileReports(ctx.data).get(LOOP, "verification-map", "json") == map_json(found)
    assert found.episodes > 0


# --- What a run records from now on, as the projections read it -------------------------------

NEW_RUN = "exp-new-layers-s0"
T0 = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def _new_run(adopter: Adopter) -> tuple[Payload, ...]:
    journey = "errand~j1"
    graded = []
    for payload in episode("visit-0", "fail", "sha256:" + "0" * 64, journey=journey, task="8"):
        if isinstance(payload, EpisodeGraded):
            located = LocatedFailure(kind="wrong_write", tool="cancel_reservation", action=4)
            payload = payload.model_copy(update={"located": located})
        graded.append(payload)
    visit = VisitRecord(
        store="airline", task="8", agent="dev", episode="visit-0", run=NEW_RUN, outcome="fail"
    )
    ran = JourneyRecord(scenario="errand", journey=journey, outcome="fail", visits=(visit,))
    return (
        started(NEW_RUN),
        ExperimentStarted(experiment="new", arm="layers", seed=0, spec="sha256:0", overrides={}),
        ScenariosRan(purpose="start", layout="scenarios", config=LabConfig(), journeys=(ran,)),
        JourneyStarted(
            journey=journey,
            template="errand",
            steps=({"agent": "dev", "company": "airline", "task": "8"},),
            seed=0,
            title="A refund for a cancelled flight",
        ),
        *graded,
        JourneyCompleted(
            journey=journey, episodes=("visit-0",), outcomes=("fail",), outcome="fail"
        ),
        ScenariosRan(purpose="after", layout="scenarios", config=LabConfig(), journeys=(ran,)),
        AgentLoopFinished(
            loop=1,
            agent="dev",
            store="airline",
            steps=(0,),
            adopted=(0,),
            finding="",
            adopted_by=adopter,
        ),
    )


def _read(adopter: Adopter) -> tuple[Record, Any]:
    stores = memory_stores()
    store = stores.runs.create(NEW_RUN)  # type: ignore[attr-defined]
    for n, payload in enumerate(_new_run(adopter)):
        store.append(payload, CONTROL, T0 + timedelta(seconds=n))
    reading = read_run(NEW_RUN, store.read())
    return Record(rows=stores.runs.experiments(), readings={NEW_RUN: reading}), stores


@given(
    "a run recorded from now on: a journey with a title, a grade with its located failure, "
    "and a loop's end with its adopter"
)
def _from_now(ctx: Ctx) -> None:
    ctx.record, _ = _read(Adopter(by="rule", name=SCREEN_RULE))


@when("its case and its experiment are read")
def _read_it() -> None:
    pass


@then("the case's title is the recorded one and why is the grade's located failure")
def _title_and_why(ctx: Ctx) -> None:
    assert ctx.record is not None
    reading = ctx.record.readings[NEW_RUN]
    case = reading.cases[0]
    policy = load_policy(CONSTITUTION)
    # The visits of the runs of the processes name no failure here: only the grade does.
    row = case_row(case, reading, played_of(ctx.record), Declared(policy=policy))
    assert row.title == "A refund for a cancelled flight"
    assert row.why == "Made wrongly: Cancel the whole reservation"
    assert (row.outcome, row.steps[0].decided) == ("wrong", True)


@then("the loop's row names who adopted")
def _row_adopter(ctx: Ctx) -> None:
    assert ctx.record is not None
    rows = loop_rows("new", ctx.record, Declared())
    assert [row.adopted_by for row in rows] == [Adopter(by="rule", name="screen")]


@then("a person who adopted reads as the role's id")
def _person(ctx: Ctx) -> None:
    _, stores = _read(Adopter(by="person", name="controller"))
    view = TestClient(create_app(stores=stores, web_dir=None)).get("/api/experiments/new").json()
    assert view["loops"][0]["adopted_by"] == {"by": "person", "name": "controller"}
