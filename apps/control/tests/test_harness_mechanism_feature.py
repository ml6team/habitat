"""Step definitions for features/harness_mechanism.feature (design note 173, experiment C
through control), on the synthetic world."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    Actor,
    EpisodeCompleted,
    EpisodeStarted,
    LabStopped,
    MechanismPlayed,
    MechanismPriced,
    MechanismRead,
    MechanismRegistered,
    SurveyRecorded,
    TaskQueued,
)
from habitat_core.lab_types import LabConfig
from habitat_core.mechanism import ARMS
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LabRunner, LoadedLab, lab_run_name, load_layers, spec_file
from habitat_control.shell.lab_scenarios_synthetic import (
    ScenarioWorld,
    SyntheticScenariosExecutor,
    piece_id,
)

from .fake_services import copy_reference, settings_for
from .test_closed_open_items_feature import Store

scenarios("harness_mechanism.feature")

BASE = "layers-commerce-memory-workstation"
NAME = "mechanism-commerce-test"
SOURCE = "exp-source"


@dataclass
class Ctx:
    tmp: Path
    root: Path
    world: ScenarioWorld = field(default_factory=ScenarioWorld)
    partitions: dict[str, dict[str, str]] = field(default_factory=dict[str, dict[str, str]])
    mechanism: dict[str, Any] = field(default_factory=dict[str, Any])
    changes: dict[str, Any] = field(default_factory=dict[str, Any])
    surveyed: bool = True
    log: list[Any] = field(default_factory=list[Any])
    error: str = ""

    def loaded(self) -> LoadedLab | str:
        data = yaml.safe_load(
            spec_file(self.root, "constitution", BASE).read_text(encoding="utf-8")
        )
        for key in ("chain", "checkpoint", "baseline", "harness", "classes"):
            data.pop(key, None)
        del data["layers"]["model"]
        data.update({"seeds": [0], "start": SOURCE, "mechanism": self.mechanism}, **self.changes)
        path = spec_file(self.root, "constitution", NAME)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.tmp / "runs")
        found = load_layers(
            path, NAME, models=settings.workspace.models, profile="workstation_fast"
        )
        return found if isinstance(found, LoadedLab) else str(found)

    def of[T](self, kind: type[T]) -> list[T]:
        return [e.payload for e in self.log if isinstance(e.payload, kind)]

    def mine(self) -> list[Any]:
        kinds = (MechanismRegistered, MechanismPlayed, MechanismPriced, MechanismRead)
        return [e.payload for e in self.log if isinstance(e.payload, kinds)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


@given(
    "a synthetic world where Dev fails tasks 1 and 2 by a transfer, 3 by a wrong write and 4 by "
    "a tool error, and passes 5"
)
def world(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        survey={"dev": (("1", "transfer"), ("2", "transfer"), ("3", "wrong_write"),
                        ("4", "tool_error"), ("5", None), ("6", "transfer"))}
    )  # fmt: skip


@given(parsers.parse('Dev\'s tasks "{learning}" are learning tasks and "{held}" is held out'))
def partitions(ctx: Ctx, learning: str, held: str) -> None:
    parts = {t.strip(): "learning" for t in learning.split(",")}
    parts.update({t.strip(): "held_out" for t in held.split(",")})
    ctx.partitions = {"airline": parts}


def _spec(ctx: Ctx) -> None:
    ctx.mechanism = {
        "agent": "dev", "source": SOURCE,
        "context": piece_id("context", 3.0, 0.0, "c173"),
        "harness": piece_id("harness", 3.0, -2.0, "h173"),
        "replicates": 3, "budget_minutes": 600, "check_minutes": 45,
    }  # fmt: skip


@given("a spec for C on Dev")
def a_spec(ctx: Ctx) -> None:
    _spec(ctx)


@given("a spec for C on Dev that is chained")
def chained(ctx: Ctx) -> None:
    _spec(ctx)
    ctx.changes = {"chain": True}


@given("a spec for C on Dev whose source holds no survey")
def no_survey(ctx: Ctx) -> None:
    _spec(ctx)
    ctx.surveyed = False


@then(parsers.parse('reading the spec is refused with "{words}"'))
def spec_refused(ctx: Ctx, words: str) -> None:
    found = ctx.loaded()
    assert isinstance(found, str), found
    assert words in found, found


def _source(ctx: Ctx, loaded: LoadedLab) -> list[Any]:
    """The source run's log: the start's run of the processes and, unless the test says not,
    Dev's survey played with the start's configuration."""
    if not ctx.surveyed:
        return []
    executor = SyntheticScenariosExecutor(spec=loaded.spec, seed=0, run_id=SOURCE, world=ctx.world)
    tasks = tuple(t for t, _ in ctx.world.survey["dev"])
    visits = executor.survey_visits(LabConfig(), "dev", "airline", tasks, "survey")
    found = SurveyRecorded(
        agent="dev", store="airline", tasks=tasks, config=LabConfig(), visits=visits,
        seconds=1.0,
    )  # fmt: skip
    return [SimpleNamespace(payload=found)]


@dataclass
class EndsAt:
    """The synthetic executor, with its attempt ending at the first play of one work, as an
    attempt ends when the rollout fails."""

    inner: Any
    work: str

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def replay_visits(self, *args: Any, **kwargs: Any) -> Any:
        if args[3] == self.work:
            raise RuntimeError("the rollout failed (500)")
        return self.inner.replay_visits(*args, **kwargs)


def _run(ctx: Ctx, times: int = 1, ends_at: str | None = None) -> None:
    loaded = ctx.loaded()
    assert isinstance(loaded, LoadedLab), loaded
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "submitted", run_id, 0)
    source = _source(ctx, loaded)
    for _ in range(times):
        executor = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world,
            named_logs={SOURCE: source}, task_partitions=ctx.partitions,  # type: ignore[dict-item]
        )  # fmt: skip
        runner = LabRunner(
            store=store, loaded=loaded, seed=0, synthetic=True, clock=time.time,
            executor=executor if ends_at is None else EndsAt(executor, ends_at),  # type: ignore[arg-type]
        )  # fmt: skip
        if ends_at is None:
            runner.run()
        else:
            with pytest.raises(RuntimeError, match="the rollout failed"):
                runner.run()
    ctx.log = list(store.read())


@when("C runs")
def runs(ctx: Ctx) -> None:
    _run(ctx)


@when("C runs and its attempt ends in round 1")
def runs_and_ends(ctx: Ctx) -> None:
    _run(ctx, ends_at="mechanism-r1")


@when("C runs again")
def runs_again(ctx: Ctx) -> None:
    _run(ctx)


@when(
    parsers.parse(
        "the log shows the pilot's plays in flight from minute {a:d} to {b:d} in one attempt and "
        "{c:d} to {d:d} in the next"
    )
)
def pilot_in_flight(ctx: Ctx, a: int, b: int, c: int, d: int) -> None:
    """Two of the pilot's plays as the stack records them, one an attempt each: each started
    and completed with its seconds, an hour after the synthetic run's records."""
    store = Store(ctx.root, ctx.tmp / "submitted", lab_run_name(NAME, 0, simulated=True), 0)
    zero = datetime.now(UTC) + timedelta(hours=1)
    actor = Actor(kind="system", id="control")
    for n, (start, end) in enumerate(((a, b), (c, d))):
        task, began = ("1", "3")[n], zero + timedelta(minutes=start)
        store.append(TaskQueued(task_id=task, department="airline"), actor, began)
        store.append(
            EpisodeStarted(agent="dev", department="airline", task_id=task, split="train", seed=1),
            actor, began,
        )  # fmt: skip
        store.append(
            EpisodeCompleted(
                agent="dev", department="airline", task_id=task, passed=False,
                reward_basis=("DB",), episode_id=f"mechanism-r0-c{n}-t{task}-r1-{n:04x}",
                seconds=(end - start) * 60.0,
            ),
            actor, zero + timedelta(minutes=end),
        )  # fmt: skip


@when("C runs twice")
def runs_twice(ctx: Ctx) -> None:
    _run(ctx, 2)


def _ended(ctx: Ctx) -> str:
    ends = [s for s in ctx.of(LabStopped) if s.layer is None]
    assert ends, "the run did not end"
    return ends[-1].text


@then(parsers.parse('the run ends with "{words}"'))
def ends_with(ctx: Ctx, words: str) -> None:
    assert _ended(ctx) == words


@then("nothing was played")
def nothing_played(ctx: Ctx) -> None:
    assert not ctx.of(MechanismPlayed)
    assert not ctx.of(MechanismRegistered)


@then(
    parsers.parse(
        "the first of C's records is its registration, naming {n:d} learning tasks and the "
        'missing family "{family}"'
    )
)
def registration_first(ctx: Ctx, n: int, family: str) -> None:
    first = ctx.mine()[0]
    assert isinstance(first, MechanismRegistered)
    assert len(first.targets) == n
    assert first.missing == (family,)
    assert [a.arm for a in first.arms] == list(ARMS)


@then(parsers.parse('the pilot plays tasks "{tasks}" with every arm before the design is priced'))
def pilot_first(ctx: Ctx, tasks: str) -> None:
    kinds = [type(p) for p in ctx.mine()]
    assert kinds[1:3] == [MechanismPlayed, MechanismPriced], kinds
    pilot = ctx.of(MechanismPlayed)[0]
    assert pilot.round == 0
    assert list(pilot.tasks) == [t.strip() for t in tasks.split(",")]
    assert pilot.arms == ARMS


@then(
    parsers.parse(
        "every round played each of its tasks once with each of the {n:d} arms, at its replicate"
    )
)
def rounds_whole(ctx: Ctx, n: int) -> None:
    for played in ctx.of(MechanismPlayed):
        assert len(played.visits) == n
        assert played.replicate == max(played.round, 1)
        for visits in played.visits:
            assert [v.task for v in visits] == list(played.tasks)
        unchanged, again = played.visits[0], played.visits[1]
        assert {v.episode for v in unchanged}.isdisjoint(v.episode for v in again)


@then(parsers.parse("round 1 plays only task {task}, the one the pilot left out"))
def round_one(ctx: Ctx, task: str) -> None:
    (first,) = [p for p in ctx.of(MechanismPlayed) if p.round == 1]
    assert first.tasks == (task,)


@then(parsers.parse('a reading follows every main round, each saying "{word}"'))
def readings(ctx: Ctx, word: str) -> None:
    rounds = [p.round for p in ctx.of(MechanismPlayed) if p.round > 0]
    read = ctx.of(MechanismRead)
    assert [r.reading.round for r in read] == rounds
    assert all(word in r.reading.text for r in read)


@then("the run ends with the last reading's ending")
def ends_with_reading(ctx: Ctx) -> None:
    last = ctx.of(MechanismRead)[-1].reading
    assert last.ending is not None
    assert _ended(ctx) == last.ending


@then("each round was played once")
def once(ctx: Ctx) -> None:
    rounds = [p.round for p in ctx.of(MechanismPlayed)]
    assert len(rounds) == len(set(rounds)), rounds
    assert len(ctx.of(MechanismRegistered)) == 1


@then(
    parsers.parse(
        "C is priced again from a pilot of {minutes:d} minutes, after its first price, which "
        "stays in the record"
    )
)
def priced_again(ctx: Ctx, minutes: int) -> None:
    prices = ctx.of(MechanismPriced)
    assert len(prices) == 2, prices
    assert prices[0].priced.minutes < 1
    assert prices[-1].priced.minutes == pytest.approx(minutes)
    assert prices[-1].priced.per_play == pytest.approx(minutes / prices[-1].priced.plays)
