"""Step definitions for features/parallel_episodes_in_the_folds.feature (design note 085).

Offline: a run's log in a temporary directory, written through the run's store, and writers in
threads."""

import contextlib
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.events import (
    Actor,
    AgentRef,
    DepartmentRef,
    Envelope,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    Payload,
    PersonRequested,
    RunStarted,
    TaskQueued,
    append,
)
from habitat_core.people import PeopleRouting, due_requests
from habitat_core.state import check
from habitat_core.town import default_layout
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.episodes import EpisodeRow, episodes
from habitat_control.core.trajectories import TrajectoryRow, trajectory_rows
from habitat_control.shell.people import PEOPLE, raise_due
from habitat_control.shell.store import Due, JsonlEventStore

scenarios("parallel_episodes_in_the_folds.feature")

RUN = "parallel-folds"
AT = datetime(2026, 10, 10, 18, 0, tzinfo=UTC)
CONTROL = Actor(kind="system", id="control")
GRADER = Actor(kind="grader", id="habitat-grader")
ROUTING = PeopleRouting.model_validate(
    {"version": 0, "routes": {"review_desk": {"simulated": True}, "gate": {"simulated": True}}}
)


def run_started() -> RunStarted:
    return RunStarted(
        run_id=RUN, workspace="library-desk", profile="test", seed=0,
        departments=(DepartmentRef(id="desk", name="Desk", domain="library"),),
        agents=(AgentRef(id="robin", name="Robin", badges=("desk",)),),
        layout=default_layout(("desk",)),
    )  # fmt: skip


def started(task: str, episode_id: str, context: str | None = None) -> EpisodeStarted:
    return EpisodeStarted(
        agent="robin", department="desk", task_id=task, split="validation", seed=0,
        episode_id=episode_id, context=context,
    )  # fmt: skip


def graded(task: str, episode_id: str) -> EpisodeGraded:
    return EpisodeGraded(
        episode_id=episode_id, agent="robin", department="desk", task_id=task, outcome="fail",
        basis=("DB",), checks=(), reported=(), termination="customer_transfer", governed=True,
        trajectory="sha256:" + "0" * 64,
    )  # fmt: skip


def completed(task: str, episode_id: str) -> EpisodeCompleted:
    return EpisodeCompleted(
        agent="robin", department="desk", task_id=task, passed=False, reward_basis=("DB",),
        handed_off=True, episode_id=episode_id,
    )  # fmt: skip


def handed_off(n: int) -> list[tuple[Payload, Actor]]:
    """n handed-off episodes of distinct tasks, one after the other."""
    found: list[tuple[Payload, Actor]] = [(run_started(), CONTROL)]
    for i in range(n):
        task, episode_id = f"task-{i}", f"ep-{i}"
        found += [
            (TaskQueued(department="desk", task_id=task), CONTROL),
            (started(task, episode_id), CONTROL),
            (graded(task, episode_id), GRADER),
            (completed(task, episode_id), CONTROL),
        ]
    return found


class ReadTogether:
    """The run's store, where every writer's read of the log waits until all of them have
    read: the interleaving in which a fold outside the lock appends what another fold
    already found due."""

    def __init__(self, inner: JsonlEventStore, writers: int) -> None:
        self.inner = inner
        self.barrier = threading.Barrier(writers, timeout=2.0)

    def read(self) -> Log:
        log = self.inner.read()
        with contextlib.suppress(threading.BrokenBarrierError):
            self.barrier.wait()
        return log

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        return self.inner.append(payload, actor, at)

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        return self.inner.append_due(due, actor, at)


class Ctx:
    def __init__(self, path: Path) -> None:
        self.store = JsonlEventStore(path / RUN / "events.jsonl", RUN)
        self.errors: list[BaseException] = []
        self.release = threading.Event()
        self.entered = threading.Event()
        self.first: threading.Thread | None = None
        self.second_done_before_release = False
        self.rows: tuple[EpisodeRow, ...] = ()
        self.trajectories: tuple[TrajectoryRow, ...] = ()
        self.log: Log = ()


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def requests(log: Log) -> list[str]:
    return [e.payload.subject.id for e in log if isinstance(e.payload, PersonRequested)]


def in_thread(ctx: Ctx, work: Callable[[], object]) -> threading.Thread:
    def run() -> None:
        try:
            work()
        except BaseException as error:
            ctx.errors.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    return thread


# --- Given -----------------------------------------------------------------------------------


@given(parsers.parse("a run's log where {n:d} handed-off episodes have no request yet"))
@given(parsers.parse("a run's log where {n:d} handed-off episode has no request yet"))
def log_with_due(ctx: Ctx, n: int) -> None:
    for payload, actor in handed_off(n):
        ctx.store.append(payload, actor, AT)
    assert len(due_requests(ctx.store.read(), ROUTING)) == n


@given("a writer folding what is due under the lock is held before it appends")
def held_writer(ctx: Ctx) -> None:
    def fold(log: Log) -> Sequence[Payload]:
        ctx.entered.set()
        ctx.release.wait(timeout=10.0)
        return due_requests(log, ROUTING)

    ctx.first = in_thread(ctx, lambda: ctx.store.append_due(fold, PEOPLE, AT))
    assert ctx.entered.wait(timeout=10.0), "the first writer never folded"


@given(
    parsers.parse(
        'a gate\'s two arms on task "{task}" by "robin", started as "{a}" under context "{ca}" '
        'and "{b}" under context "{cb}", in parallel'
    )
)
def two_arms(ctx: Ctx, task: str, a: str, ca: str, b: str, cb: str) -> None:
    log: Log = ()
    steps: list[tuple[Payload, Actor]] = [
        (run_started(), CONTROL),
        (TaskQueued(department="desk", task_id=task), CONTROL),
        (TaskQueued(department="desk", task_id=task), CONTROL),
        (started(task, a, ca), CONTROL),
        (started(task, b, cb), CONTROL),
        (graded(task, b), GRADER),
        (graded(task, a), GRADER),
        (completed(task, a), CONTROL),
        (completed(task, b), CONTROL),
    ]
    for i, (payload, actor) in enumerate(steps):
        log = append(log, run=RUN, at=AT + timedelta(seconds=i), actor=actor, payload=payload)
    assert check(log) == (), check(log)
    ctx.log = log


# --- When ------------------------------------------------------------------------------------


@when(
    parsers.parse(
        "{writers:d} writers raise what is due at the same moment, each having read the log first"
    )
)
def writers_at_once(ctx: Ctx, writers: int) -> None:
    store = ReadTogether(ctx.store, writers)
    threads = [in_thread(ctx, lambda: raise_due(store, ROUTING)) for _ in range(writers)]
    for thread in threads:
        thread.join(timeout=30.0)


@when("a second writer raises what is due meanwhile")
def second_writer(ctx: Ctx) -> None:
    second = in_thread(ctx, lambda: raise_due(ctx.store, ROUTING))
    second.join(timeout=0.5)
    ctx.second_done_before_release = not second.is_alive()
    ctx.release.set()
    assert ctx.first is not None
    ctx.first.join(timeout=30.0)
    second.join(timeout=30.0)


@when("control folds the episode rows and the trajectory rows")
def fold_rows(ctx: Ctx) -> None:
    ctx.rows = episodes(ctx.log)
    ctx.trajectories = trajectory_rows(ctx.log, {})


# --- Then ------------------------------------------------------------------------------------


@then(parsers.parse("{n:d} requests are appended, one on each episode"))
def appended_once_each(ctx: Ctx, n: int) -> None:
    assert ctx.errors == [], ctx.errors
    found = requests(ctx.store.read())
    assert sorted(found) == [f"ep-{i}" for i in range(n)], found


@then("the log checks clean")
def log_clean(ctx: Ctx) -> None:
    assert check(ctx.store.read()) == ()


@then("the second writer folds only after the first appended")
def second_after_first(ctx: Ctx) -> None:
    assert ctx.errors == [], ctx.errors
    assert not ctx.second_done_before_release, "the second writer finished while the first held"


@then(parsers.parse("{n:d} request is appended"))
def appended(ctx: Ctx, n: int) -> None:
    assert len(requests(ctx.store.read())) == n, requests(ctx.store.read())


@then(parsers.parse('the row of "{episode}" names context "{context}" and its own start'))
def row_names(ctx: Ctx, episode: str, context: str) -> None:
    row = next(r for r in ctx.rows if r.episode_id == episode)
    assert row.context == context, row
    start = next(
        e
        for e in ctx.log
        if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id == episode
    )
    trajectory = next(t for t in ctx.trajectories if t.episode.episode_id == episode)
    assert trajectory.episode.context == context, trajectory
    assert trajectory.started_at == start.at, (trajectory.started_at, start.at)
    assert trajectory.configuration.get("context") == context, trajectory.configuration
