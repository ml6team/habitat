"""Step definitions for features/harness_clock.feature (design note 159, "The clock of a
loop": B159.100 to B159.109). Offline: the synthetic world's loops of the harness on a clock
that only the executor's calls move, every event stamped with it, so a loop's stages are known
to the minute; a run stopped before a named call stays stopped for a while and is run again
on the same store."""

import re
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    Actor,
    AgentLoopFinished,
    ExperimentRunEnded,
    LabStopped,
    Log,
    LoopContinued,
    MoveMade,
    ResultRecorded,
)
from habitat_core.harness_clock import Tick, ticks
from habitat_core.harness_loop import learning_rate
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.episode import run_started
from habitat_control.shell.lab import LabRunner, lab_run_name
from habitat_control.shell.lab_harness import clock_of, clocked
from habitat_control.shell.lab_scenarios_synthetic import SyntheticScenariosExecutor
from habitat_control.shell.pg.derived import run_clock
from habitat_control.shell.runner import SYSTEM, ensure_run, event_store

from . import test_harness_loop_feature as step3
from .fake_services import copy_reference, settings_for
from .harness_lab_support import LabSeen
from .test_harness_loop_feature import (  # pyright: ignore[reportPrivateUsage]
    NAME,
    STOPS,
    StoppedError,
    _names,
)

scenarios("harness_clock.feature")

T0 = datetime(2026, 12, 11, tzinfo=UTC).timestamp()
# The minutes each call of the executor takes on the tests' clock: a survey, an agent's ask, a
# replay by its work's prefix, a run of the processes. Anything else takes none.
SURVEY, DIAGNOSE, PLAN, IMPLEMENT, TRIAL, PINNED_SET, HELD_OUT, PROCESSES, TRACK, CHOOSE = (
    20.0, 10.0, 2.0, 3.0, 5.0, 8.0, 30.0, 14.0, 1.0, 0.5
)  # fmt: skip
ASKS = {
    "survey": SURVEY, "diagnose_loop": DIAGNOSE, "plan_change": PLAN,
    "implement_change": IMPLEMENT, "processes": PROCESSES, "track_loop": TRACK, "choose": CHOOSE,
}  # fmt: skip
STOPPED = {"the held-out replays": STOPS["held_out"]}
FINDING = re.compile(
    r"Minutes by stage: (?P<stages>.*?); (?P<all>[\d.]+) in all, "
    r"(?:none of them stopped|(?P<stopped>[\d.]+) of them stopped and not counted)"
)
HOURS = re.compile(r"in ([\d.]+) hours of work")


def minutes_of(name: str, work: str) -> float:
    if name == "replay_visits":
        if work.startswith("trial-"):
            return TRIAL
        if work.startswith("held-out-"):
            return HELD_OUT
        # An agent's pinned set, played once (`pinned-kai`); the pinned tasks replayed beside
        # the held-out ones (`pinned-<step>-<change>`) are in flight with them and add none.
        return PINNED_SET if re.fullmatch(r"pinned-[a-z]+", work) else 0.0
    return ASKS.get(name, 0.0)


@dataclass
class Clock:
    """The tests' clock: it moves only when it is told to."""

    now: float = T0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def __call__(self) -> float:
        return self.now

    def at(self) -> datetime:
        return datetime.fromtimestamp(self.now, UTC)

    def advance(self, minutes: float) -> None:
        with self.lock:
            self.now += minutes * 60


class Stamped:
    """A run's store whose every event, its first included, is stamped with the tests' clock."""

    def __init__(self, root: Path, data: Path, run_id: str, seed: int, clock: Clock) -> None:
        settings = settings_for(root, data)
        store = event_store(settings, run_id)
        if not store.read():
            store.append(
                run_started(settings.workspace, run_id, settings.profile, seed), SYSTEM, clock.at()
            )
        self.inner = ensure_run(settings, run_id, seed)
        self.clock = clock

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Any, actor: Actor, at: datetime) -> object:
        del at
        return self.inner.append(payload, actor, self.clock.at())


@dataclass
class Timed(LabSeen):
    """The recorder of the executor's calls, each call taking its minutes on the clock."""

    clock: Clock = field(default_factory=Clock)

    def for_agent(self, agent: str, store: str) -> "Timed":
        return Timed(
            self.inner.for_agent(agent, store), self.run, self.calls, self.stop, self.clock
        )

    def _call(self, name: str, work: str, ask: Any) -> None:
        super()._call(name, work, ask)
        self.clock.advance(minutes_of(name, work))


@dataclass
class Ctx(step3.Ctx):
    # Per run, the length of its log after its first attempt.
    first: dict[str, int] = field(default_factory=dict[str, int])

    def log(self, n: int) -> Log:
        return self.logs[n - 1][1]

    def index(self, n: int, kind: type[Any]) -> int:
        return next(i for i, e in enumerate(self.log(n)) if isinstance(e.payload, kind))

    def finding(self, n: int) -> str:
        (ended,) = self.payloads(n, AgentLoopFinished)
        return ended.finding

    def stages(self, n: int) -> dict[str, float]:
        found = FINDING.search(self.finding(n))
        assert found is not None, self.finding(n)
        return {
            name: float(value)
            for name, value in (part.rsplit(" ", 1) for part in found["stages"].split(", "))
        }

    def in_all(self, n: int) -> tuple[float, float]:
        """The finding's wall minutes and its stopped minutes."""
        found = FINDING.search(self.finding(n))
        assert found is not None, self.finding(n)
        return float(found["all"]), float(found["stopped"] or 0.0)

    def works(self, n: int, name: str, prefix: str) -> list[str]:
        """The works of the loop's calls of `name` that start with `prefix`: a run of the
        processes is recorded with its work, a replay with its arguments, the work fourth."""
        run = self.logs[n - 1][0]
        works = [
            ask if isinstance(ask, str) else str(ask[3])
            for called, at, ask in self.calls
            if called == name and at == run
        ]
        return [work for work in works if work.startswith(prefix)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def play(ctx: Ctx, loops: int, *, attempts: int = 1, pause: float = 0.0) -> None:
    """The experiment's first `loops` loops on the tests' clock, each run `attempts` times on
    its store; a run stopped where `ctx.stop` says stays stopped `pause` minutes."""
    lab = ctx.harness.get("lab")
    seeds = lab["max_loops"] * lab["max_experiment_runs"] if lab else loops
    loaded = ctx.loaded(list(range(seeds)))
    clock = Clock()
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds[:loops]:
        run_id = lab_run_name(NAME, seed, simulated=True)
        store = Stamped(ctx.root, ctx.tmp / "submitted", run_id, seed, clock)
        for attempt in range(attempts):
            inner = SyntheticScenariosExecutor(
                spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
                earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
            )  # fmt: skip
            runner = LabRunner(
                store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
                executor=Timed(inner, run_id, ctx.calls, ctx.stop, clock),  # type: ignore[arg-type]
                synthetic=True, clock=clock,
            )  # fmt: skip
            try:
                runner.run()
            except StoppedError:
                clock.advance(pause)
            if attempt == 0:
                ctx.first[run_id] = len(store.read())
        logs.append((run_id, store.read()))
    ctx.logs = logs


# --- The world and the spec: step 3's ------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    step3.world(ctx)


@given(
    parsers.parse(
        "the {store}'s tasks {learning} in the learning partition and {held} in the held-out "
        "partition"
    )
)
def partitions(ctx: Ctx, store: str, learning: str, held: str) -> None:
    step3.partitions(ctx, store, learning, held)


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    step3.fixes(ctx)


@given(parsers.parse("a harness spec for {agents}"))
def spec(ctx: Ctx, agents: str) -> None:
    step3.spec(ctx, agents)


@given(
    parsers.parse(
        "a lab agent's spec for {agents} with {loops:d} loop an experiment run and {runs:d} "
        "experiment runs"
    )
)
def lab_spec(ctx: Ctx, agents: str, loops: int, runs: int) -> None:
    ctx.harness = {
        "agents": _names(agents), "lab": {"max_loops": loops, "max_experiment_runs": runs}
    }  # fmt: skip


# --- The runs ------------------------------------------------------------------------------------


@when(parsers.parse("it runs {loops:d} clocked loops"))
@when(parsers.parse("it runs {loops:d} clocked loop"))
@when(parsers.parse("it runs {loops:d} clocked loop under the lab agent"))
def runs(ctx: Ctx, loops: int) -> None:
    play(ctx, loops)


@when(
    parsers.parse(
        "it runs 1 clocked loop that is stopped before {at}, stays stopped {minutes:g} minutes "
        "and is run again"
    )
)
def runs_stopped(ctx: Ctx, at: str, minutes: float) -> None:
    ctx.stop.append(STOPPED[at])
    play(ctx, 1, attempts=2, pause=minutes)
    assert not ctx.stop, "the run was never stopped"


@when("it runs 1 clocked loop, and its finished run is run again")
def runs_finished(ctx: Ctx) -> None:
    play(ctx, 1, attempts=2)


# --- B159.100: a move taken up again -------------------------------------------------------------


def _plays_after(ctx: Ctx, n: int) -> int:
    """The runs of the processes the loop played on its adoption: the reference's and the run
    after's, without the chain's final checkpoint."""
    return len(ctx.works(n, "processes", "processes-baseline")) + len(
        ctx.works(n, "processes", "processes-after")
    )


@then(
    parsers.parse(
        "loop {n:d}'s run_loop move holds only the seconds of the attempt that recorded it"
    )
)
def stopwatch(ctx: Ctx, n: int) -> None:
    (move,) = [m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == "run_loop"]
    # The second attempt: the held-out replays and the plays on the adoption. The first
    # attempt's pinned set is in no move's seconds, which is defect D17.
    assert move.seconds == pytest.approx((HELD_OUT + _plays_after(ctx, n) * PROCESSES) * 60)  # pyright: ignore[reportUnknownMemberType]
    stages = ctx.stages(n)
    assert move.seconds / 60 < stages["run_loop"] + stages["after_adoption"]


@then(
    parsers.parse(
        "loop {n:d}'s finding gives run_loop the minutes of its pinned set's play and of its "
        "held-out replays"
    )
)
def run_loop_stage(ctx: Ctx, n: int) -> None:
    assert ctx.stages(n)["run_loop"] == PINNED_SET + HELD_OUT


@then(
    parsers.parse(
        "loop {n:d}'s finding gives after_adoption the minutes of the reference's and the run "
        "after's plays"
    )
)
def after_stage(ctx: Ctx, n: int) -> None:
    plays = _plays_after(ctx, n)
    assert plays >= 3
    assert ctx.stages(n)["after_adoption"] == plays * PROCESSES


@then(parsers.parse("loop {n:d} made no move twice"))
def once(ctx: Ctx, n: int) -> None:
    tools = [m.move.tool for m in ctx.payloads(n, MoveMade)]
    assert tools == [
        "observe",
        "index",
        "diagnose",
        "plan",
        "implement",
        "trial",
        "run_loop",
        "track",
    ]
    assert len(ctx.works(n, "replay_visits", "trial-")) == 1
    assert len([w for w in ctx.works(n, "replay_visits", "pinned-") if w == "pinned-kai"]) == 1


# --- B159.103, B159.104: stopped time ------------------------------------------------------------


@then(parsers.parse("loop {n:d} recorded {count:d} continuation, of {minutes:g} minutes"))
@then(parsers.parse("loop {n:d} recorded {count:d} continuations, of {minutes:g} minutes"))
def continuations(ctx: Ctx, n: int, count: int, minutes: float) -> None:
    found = ctx.payloads(n, LoopContinued)
    assert [(c.loop, c.stopped_seconds) for c in found] == [(n, minutes * 60)] * count
    if found:
        # Recorded before the loop goes on: the attempt's first event.
        log = ctx.log(n)
        assert isinstance(log[ctx.first[ctx.logs[n - 1][0]]].payload, LoopContinued)


@then(parsers.parse('loop {n:d}\'s finding says "{said}"'))
def finding_says(ctx: Ctx, n: int, said: str) -> None:
    assert said in ctx.finding(n), ctx.finding(n)


@then(
    parsers.parse("loop {n:d}'s finding's stages and its stopped minutes sum to its wall minutes")
)
def sums(ctx: Ctx, n: int) -> None:
    log, end = ctx.log(n), ctx.index(n, AgentLoopFinished)
    wall = (log[end - 1].at - log[0].at).total_seconds() / 60
    in_all, stopped = ctx.in_all(n)
    assert in_all == round(wall, 2)
    assert sum(ctx.stages(n).values()) + stopped == pytest.approx(in_all, abs=0.05)  # pyright: ignore[reportUnknownMemberType]
    assert wall > 10


@then(parsers.parse("loop {n:d}'s recorded minutes are its wall minutes less {stopped:g}"))
def recorded_minutes(ctx: Ctx, n: int, stopped: float) -> None:
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    in_all, said = ctx.in_all(n)
    assert said == stopped
    assert ended.minutes == pytest.approx(in_all - stopped, abs=0.011)  # pyright: ignore[reportUnknownMemberType]


@then(
    parsers.parse(
        "loop {n:d}'s finding states the rate over its working hours, {stopped:g} stopped and "
        "not counted"
    )
)
def working_rate(ctx: Ctx, n: int, stopped: float) -> None:
    in_all, said = ctx.in_all(n)
    hours = round((in_all - said) / 60, 2)
    assert f"in {hours:g} hours of work, {stopped:g} stopped and not counted" in ctx.finding(n)


@then(parsers.parse("the second run added nothing to loop {n:d}'s log"))
def nothing_added(ctx: Ctx, n: int) -> None:
    run = ctx.logs[n - 1][0]
    assert ctx.first[run] == len(ctx.log(n))
    assert isinstance(ctx.log(n)[-1].payload, LabStopped)


# --- B159.101, B159.108: the stages --------------------------------------------------------------


@then(parsers.parse("loop {n:d}'s finding lists the stages {stages}"))
def lists(ctx: Ctx, n: int, stages: str) -> None:
    assert list(ctx.stages(n)) == _names(stages)


@then(
    parsers.parse(
        "the tracker was given loop {n:d}'s stages up to its ask, as its finding has them, and "
        "{stopped:g} stopped minutes"
    )
)
def tracker_figures(ctx: Ctx, n: int, stopped: float) -> None:
    (ask,) = ctx.asked("track_loop", n)
    given, found = ask.figures["minutes_by_stage"], ctx.stages(n)
    assert list(given) == [name for name in found if name != "track"]
    assert given == {name: found[name] for name in given}
    assert ask.figures["stopped_minutes"] == stopped


@then(parsers.parse("loop {n:d}'s result's seconds are the loop's working time up to its record"))
def result_seconds(ctx: Ctx, n: int) -> None:
    clock = clock_of(ctx.log(n)[: ctx.index(n, ResultRecorded)])
    assert clock is not None
    assert ctx.result(n).result.seconds == round(clock.work_seconds, 3)
    assert ctx.result(n).result.seconds > 3600


# --- B159.109: one clock for every rate ----------------------------------------------------------


def _hours(text: str) -> float:
    found = HOURS.search(text)
    assert found is not None, text
    return float(found[1])


@then(
    "each loop's finding states the rate of the loops' clocks read up to its last event before "
    "its end"
)
def finding_rate(ctx: Ctx) -> None:
    for n in range(1, len(ctx.logs) + 1):
        earlier = [clocked(log) for _, log in ctx.logs[: n - 1]]
        mine = clocked(ctx.log(n)[: ctx.index(n, AgentLoopFinished)])
        rate = learning_rate([*earlier, mine])
        assert rate.hours > 1
        (ended,) = ctx.payloads(n, AgentLoopFinished)
        assert ended.rate == rate.text
        assert f"So far: {rate.text}." in ended.finding


@then(parsers.parse("loop {later:d}'s finding states more hours of work than loop {n:d}'s"))
def more_hours(ctx: Ctx, later: int, n: int) -> None:
    assert _hours(ctx.finding(later)) > _hours(ctx.finding(n))


def _last_line(ctx: Ctx, n: int) -> tuple[int, str]:
    log = ctx.log(n)
    at = next(
        i
        for i, e in enumerate(log)
        if isinstance(e.payload, LabStopped) and e.payload.layer is None
    )
    payload = log[at].payload
    assert isinstance(payload, LabStopped)
    return at, payload.text


@then(parsers.parse("the chain's end played the final checkpoint after loop {n:d}'s end"))
def final_checkpoint(ctx: Ctx, n: int) -> None:
    assert ctx.works(n, "processes", "processes-final-")
    clock = clock_of(ctx.log(n))
    assert clock is not None
    assert clock.seconds("closing") >= PROCESSES * 60


@then(
    parsers.parse(
        "loop {n:d}'s last line states the rate of its clock read up to its last event before "
        "its stop"
    )
)
def last_line_rate(ctx: Ctx, n: int) -> None:
    at, text = _last_line(ctx, n)
    earlier = [clocked(log) for _, log in ctx.logs[: n - 1]]
    assert text.startswith(learning_rate([*earlier, clocked(ctx.log(n)[:at])]).text)


@then(parsers.parse("loop {n:d}'s last line states more hours of work than its finding"))
def last_line_more(ctx: Ctx, n: int) -> None:
    assert _hours(_last_line(ctx, n)[1]) > _hours(ctx.finding(n))


@then(
    parsers.parse("loop {n:d}'s finding lists choosing with the minutes the lab agent's asks took")
)
def choosing(ctx: Ctx, n: int) -> None:
    chosen = [m.move.chosen_seconds for m in ctx.payloads(n, MoveMade) if m.move.chosen_seconds]
    assert chosen
    assert all(seconds == CHOOSE * 60 for seconds in chosen)
    assert ctx.stages(n)["choosing"] == round(sum(chosen) / 60, 2)
    log, end = ctx.log(n), ctx.index(n, AgentLoopFinished)
    in_all, stopped = ctx.in_all(n)
    assert in_all == round((log[end - 1].at - log[0].at).total_seconds() / 60, 2)
    assert sum(ctx.stages(n).values()) + stopped == pytest.approx(in_all, abs=0.05)  # pyright: ignore[reportUnknownMemberType]


@then("the experiment run's end states the hours of its loop's clock read up to that event")
def run_end_hours(ctx: Ctx) -> None:
    (ended,) = ctx.payloads(1, ExperimentRunEnded)
    clock = clock_of(ctx.log(1)[: ctx.index(1, ExperimentRunEnded)])
    assert clock is not None
    assert ended.hours == round(clock.work_seconds / 3600, 2)
    assert ended.hours > 1
    assert f"in {ended.hours:g} hours of work, none stopped" in ended.rate


# --- B159.110: the derived row's clock -----------------------------------------------------------


@then("the experiment run's row would start at loop 1's first event and end at loop 2's stop")
def row_span(ctx: Ctx) -> None:
    started, ended, _ = run_clock({run: ticks(log) for run, log in ctx.logs})
    assert started == ctx.log(1)[0].at
    assert ended == ctx.log(2)[_last_line(ctx, 2)[0]].at


@then("its hours would be the hours of loop 2's last line")
def row_hours(ctx: Ctx) -> None:
    _, _, hours = run_clock({run: ticks(log) for run, log in ctx.logs})
    assert round(hours, 2) == _hours(_last_line(ctx, 2)[1])
    assert hours > 2


@then("an event after a loop's latest move, continuation, end or stop would add nothing to them")
def row_cut(ctx: Ctx) -> None:
    loops = {run: ticks(log) for run, log in ctx.logs}
    _, ended, hours = run_clock(loops)
    assert ended is not None
    run, events = next(reversed(loops.items()))
    late = Tick(at=ended.replace(year=ended.year + 1), type="EpisodeGraded")
    assert run_clock({**loops, run: (*events, late)}) == (ctx.log(1)[0].at, ended, hours)
    # A loop that has recorded no move, continuation, end or stop adds no time yet.
    assert run_clock({"exp-new": (late,)}) == (None, None, 0.0)
