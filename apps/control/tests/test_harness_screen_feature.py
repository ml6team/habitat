"""Step definitions for features/harness_screen.feature (design note 166, parts 1 to 3).
Offline: the synthetic world's loops of the harness through the runner under
`harness.screen`, with what the executor was asked for recorded."""

import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest
from habitat_core.change_screen import PointReading
from habitat_core.classes import base_task
from habitat_core.events import (
    ChangeSetRecorded,
    ClassNamed,
    Log,
    MoveMade,
    ResultRecorded,
    ScreenRan,
    VisitsReplayed,
)
from habitat_core.scenarios import point_key, upper_tail
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LabRunner, lab_run_name
from habitat_control.shell.lab_harness import clock_of
from habitat_control.shell.lab_scenarios_synthetic import (
    SyntheticMove,
    SyntheticScenariosExecutor,
)

from . import test_harness_check_feature as checks
from .fake_services import copy_reference
from .harness_lab_support import LabSeen
from .test_closed_open_items_feature import Store
from .test_harness_loop_feature import NAME, QUIET

scenarios("harness_screen.feature")


@dataclass
class Ctx(checks.Ctx):
    # Part 2: the log of the record's run a scenario gave.
    earlier: Log | None = None

    def earlier_replays(self) -> list[VisitsReplayed]:
        assert self.earlier is not None
        return [e.payload for e in self.earlier if isinstance(e.payload, VisitsReplayed)]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


# --- The world and the spec ----------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    checks.world(ctx)


@given(
    parsers.parse(
        "a harness spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    checks.spec(ctx, agents, plays, n)


@given("the spec screens its change sets")
def screens(ctx: Ctx) -> None:
    ctx.harness["screen"] = {}


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    checks.fixes(ctx)


@when(parsers.parse("it runs {count:d} screened harness loop"))
@when(parsers.parse("it runs {count:d} screened harness loops"))
def runs(ctx: Ctx, count: int) -> None:
    checks._play(ctx, count)  # pyright: ignore[reportPrivateUsage]


# --- Part 3 (B166.12) ----------------------------------------------------------------------------


def _replayed(ctx: Ctx, n: int) -> dict[str | None, VisitsReplayed]:
    return {r.purpose: r for r in ctx.payloads(n, VisitsReplayed)}


@then(parsers.parse("loop {n:d}'s held-out verdict and its result name no task count"))
def no_task_count(ctx: Ctx, n: int) -> None:
    verdict = _replayed(ctx, n)["held_out"].verdict
    assert not any(k.startswith("tasks_") for k in verdict.model_dump(mode="json"))
    assert not any(k.startswith("tasks_") for k in ctx.result(n).result.model_dump(mode="json"))
    assert "tasks won" not in ctx.result(n).result.text


@then(parsers.parse("loop {n:d}'s result holds a p of {won:d} pairs won and none lost"))
def p_of_pairs(ctx: Ctx, n: int, won: int) -> None:
    found = ctx.result(n).result
    assert (found.won, found.lost) == (won, 0)
    assert found.p == pytest.approx(upper_tail(won, won))  # pyright: ignore[reportUnknownMemberType]


@then(
    parsers.parse(
        "loop {n:d}'s held-out verdict holds {pairs:d} pairs won and {won:d} tasks won, "
        "{lost:d} lost and {tied:d} tied"
    )
)
def verdict_by_task(ctx: Ctx, n: int, pairs: int, won: int, lost: int, tied: int) -> None:
    verdict = _replayed(ctx, n)["held_out"].verdict
    assert verdict.wins == pairs
    assert (verdict.tasks_won, verdict.tasks_lost, verdict.tasks_tied) == (won, lost, tied)


@then(
    parsers.parse(
        "loop {n:d}'s result holds {won:d} tasks won, {lost:d} lost and {tied:d} tied, and the "
        "p of {k:d} tasks won and none lost"
    )
)
def result_by_task(ctx: Ctx, n: int, won: int, lost: int, tied: int, k: int) -> None:
    found = ctx.result(n).result
    assert (found.tasks_won, found.tasks_lost, found.tasks_tied) == (won, lost, tied)
    assert found.p == pytest.approx(upper_tail(k, k))  # pyright: ignore[reportUnknownMemberType]


@then(parsers.parse('loop {n:d}\'s result says "{words}" and names no held-out task'))
def says_tasks(ctx: Ctx, n: int, words: str) -> None:
    text = ctx.result(n).result.text
    assert words in text
    held = _replayed(ctx, n)["held_out"]
    for target in held.targets:
        assert f"task {target.task}" not in text
        assert f" {target.task}," not in text


@then(parsers.parse("loop {n:d}'s trial and pinned verdicts name no task count"))
def others_by_pair(ctx: Ctx, n: int) -> None:
    found = _replayed(ctx, n)
    for purpose in ("trial", "pinned"):
        assert found[purpose].verdict.tasks_won is None


# --- Part 2 (B166.10, B166.11): the arm without the change, from the record ----------------------

RECORD_RUN = "exp-an-earlier-experiment-layers-s0"
PURPOSES = ("trial", "held_out", "pinned")


def _earlier(ctx: Ctx, *, seed: int = 0, trial_plays: int | None = None) -> None:
    """A first loop of another experiment of the harness, played into the record: Kai's
    class tried and measured with a change that fixes it."""
    earlier = Ctx(tmp=ctx.tmp / "earlier", root=ctx.root, reference=ctx.reference)
    earlier.tmp.mkdir()
    earlier.harness = {"agents": ["kai", "dev"], "check": {"plays": 5}, "screen": {}}
    if trial_plays is not None:
        earlier.harness["trial"] = {"plays": trial_plays}
    earlier.world = ctx.world
    checks.fixes(earlier)
    loaded = earlier.loaded([seed])
    run_id = lab_run_name(NAME, seed, simulated=True)
    store = Store(earlier.root, earlier.tmp / "submitted", run_id, seed)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=seed, run_id=run_id, world=earlier.world,
        task_partitions=earlier.partitions,
    )  # fmt: skip
    LabRunner(
        store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
        executor=LabSeen(inner, run_id, earlier.calls, earlier.stop),  # type: ignore[arg-type]
        synthetic=True, clock=time.time,
    ).run()  # fmt: skip
    ctx.earlier = store.read()
    assert {r.purpose for r in ctx.earlier_replays()} >= set(PURPOSES)
    ctx.record = [(RECORD_RUN, ctx.earlier)]


@given("the record holds a run of the same start that tried and measured Kai's class")
def record_same(ctx: Ctx) -> None:
    _earlier(ctx)


@given(
    "the record holds a run of another baseline condition version that tried and measured "
    "Kai's class"
)
def record_other(ctx: Ctx) -> None:
    # The synthetic world's baseline condition is its seed's: another seed, another version.
    _earlier(ctx, seed=5)


@given("the record holds a run of the same start whose trial played 1 time a side")
def record_small_trial(ctx: Ctx) -> None:
    _earlier(ctx, trial_plays=1)


def _asked(ctx: Ctx, n: int, purpose: str) -> Any:
    prefix = purpose.replace("_", "-") + "-"
    found = [a for a in ctx.replays(prefix, n) if a[3] != "pinned-kai"]
    assert len(found) == 1, (purpose, [a[3] for a in found])
    return found[0]


def _configurations(ctx: Ctx, n: int, purposes: tuple[str, ...], count: int) -> None:
    records = _replayed(ctx, n)
    for purpose in purposes:
        asked = _asked(ctx, n, purpose)
        assert len(asked[0]) == count, purpose
        assert asked[0][0] == records[purpose].candidate


@then(parsers.parse("loop {n:d}'s trial, held-out and pinned replays each played 2 configurations"))
def both_played(ctx: Ctx, n: int) -> None:
    _configurations(ctx, n, PURPOSES, 2)


@then(
    parsers.parse(
        "loop {n:d}'s trial, held-out and pinned replays each played 1 configuration, the "
        "changed one"
    )
)
def changed_alone(ctx: Ctx, n: int) -> None:
    _configurations(ctx, n, PURPOSES, 1)


@then(parsers.parse("loop {n:d}'s trial replay played 2 configurations"))
def trial_played(ctx: Ctx, n: int) -> None:
    _configurations(ctx, n, ("trial",), 2)
    assert not _replayed(ctx, n)["trial"].unchanged_from


@then(
    parsers.parse(
        "loop {n:d}'s held-out and pinned replays each played 1 configuration, the changed one"
    )
)
def measured_alone(ctx: Ctx, n: int) -> None:
    _configurations(ctx, n, ("held_out", "pinned"), 1)


@then(parsers.parse("none of loop {n:d}'s replays names a run its arm was read from"))
def none_read(ctx: Ctx, n: int) -> None:
    found = ctx.payloads(n, VisitsReplayed)
    assert found
    assert not any(r.unchanged_from for r in found)
    assert not any("unchanged_from" in r.model_dump(mode="json") for r in found)


@then(
    parsers.parse(
        "loop {n:d}'s trial, held-out and pinned records hold both arms, as many plays a side, "
        "and name the record's run"
    )
)
def arms_named(ctx: Ctx, n: int) -> None:
    records = _replayed(ctx, n)
    for purpose in PURPOSES:
        found = records[purpose]
        assert [len(t) for t in found.changed] == [len(t) for t in found.unchanged]
        assert found.unchanged_from == (lab_run_name(NAME, 0, simulated=True),)
        assert {v.run for t in found.unchanged for v in t} == set(found.unchanged_from)


@then("each arm read holds the record's plays of its tasks")
def arms_are_the_records(ctx: Ctx) -> None:
    earlier = {r.purpose: r for r in ctx.earlier_replays()}  # type: ignore[attr-defined]
    records = _replayed(ctx, 1)
    for purpose in PURPOSES:
        assert records[purpose].unchanged == earlier[purpose].unchanged


@then(parsers.parse("loop {n:d}'s result holds the counts the record's run measured"))
def same_counts(ctx: Ctx, n: int) -> None:
    assert ctx.earlier is not None
    (before,) = [e.payload for e in ctx.earlier if isinstance(e.payload, ResultRecorded)]
    found, was = ctx.result(n).result, before.result
    assert (found.held_with, found.held_without, found.tasks_won) == (
        was.held_with, was.held_without, was.tasks_won,
    )  # fmt: skip
    assert (found.trial_with, found.trial_without) == (was.trial_with, was.trial_without)


# --- Part 1 (B166.1 to B166.9, B166.13): a change set is screened at recorded decisions ----------

DEFAULTS = {
    "plan": {"diagnoses": "$diagnosis:kai"}, "implement": {"plan": "$plan"},
    "screen": {"change_set": "$change_set"}, "trial": {"change_set": "$change_set"},
    "run_loop": {"change_set": "$change_set"},
}  # fmt: skip


def _attempts(ctx: Ctx, effect: float, side: float) -> None:
    ctx.world = replace(
        ctx.world,
        attempts={
            **QUIET, **ctx.world.attempts, ("kai", "prompt"): (effect, side),
            ("kai", "harness"): (effect, side),
        },
    )  # fmt: skip


@given("the lab agent chooses the moves")
def lab(ctx: Ctx) -> None:
    ctx.harness["lab"] = {"max_loops": 1, "max_experiment_runs": 1}


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    moves: list[SyntheticMove] = []
    for item in script.split(";"):
        name, *arguments = item.split()
        given_: dict[str, Any] = {
            k: int(v) if v.isdigit() else v for k, v in (a.split("=", 1) for a in arguments)
        }
        moves.append(
            SyntheticMove(
                move=name, arguments={**DEFAULTS.get(name, {}), **given_},
                reason=f"the script's {name}",
            )
        )  # fmt: skip
    ctx.script(lab={**ctx.world.harness.lab, loop: tuple(moves)})


@given(parsers.parse("the spec screens its change sets with {asks:d} asks"))
def screens_with(ctx: Ctx, asks: int) -> None:
    ctx.harness["screen"] = {"asks": asks}


@given("a context change for Kai that changes nothing")
def changes_nothing(ctx: Ctx) -> None:
    _attempts(ctx, 0.0, 0.0)


@given("a context change for Kai that fixes its class and breaks what it did right")
def fixes_and_breaks(ctx: Ctx) -> None:
    _attempts(ctx, 12.0, -12.0)


@given("a context change for Kai that fixes its class and proposes the writes it made before")
def fixes_and_proposes(ctx: Ctx) -> None:
    _attempts(ctx, 12.0, 0.0)
    ctx.world = replace(ctx.world, screen_proposes=frozenset({"kai"}))


@given(
    parsers.parse('Kai\'s tasks "{learning}" are in the learning partition and "{held}" held out')
)
def kai_partitions(ctx: Ctx, learning: str, held: str) -> None:
    ctx.partitions["telecom"] = {
        **dict.fromkeys(_names(learning), "learning"), **dict.fromkeys(_names(held), "held_out")
    }  # fmt: skip


@given(
    parsers.parse('Kai\'s start answers its task "{task}" right about half the time at a decision')
)
def unsure(ctx: Ctx, task: str) -> None:
    ctx.world = replace(ctx.world, screen_unsure={"kai": (task,)})


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]


@when(parsers.parse("it runs {count:d} loop of the lab agent"))
def runs_lab(ctx: Ctx, count: int) -> None:
    del count
    checks._play(ctx)  # pyright: ignore[reportPrivateUsage]


def _screens(ctx: Ctx, n: int) -> list[ScreenRan]:
    return [s for s in ctx.payloads(n, ScreenRan) if s.change_set]


def _screen(ctx: Ctx, n: int) -> ScreenRan:
    (found,) = _screens(ctx, n)
    assert found.reading is not None
    return found


def _points(ctx: Ctx, n: int) -> tuple[PointReading, ...]:
    reading = _screen(ctx, n).reading
    assert reading is not None
    return reading.points


@then(parsers.parse("loop {n:d} recorded no screen of a change set"))
def no_screen(ctx: Ctx, n: int) -> None:
    assert not _screens(ctx, n)


@then(parsers.parse('loop {n:d}\'s clock has no stage "{stage}"'))
def no_stage(ctx: Ctx, n: int, stage: str) -> None:
    clock = clock_of(ctx.logs[n - 1][1])
    assert clock is not None
    assert stage not in dict(clock.stages)


@then(parsers.parse('loop {n:d}\'s clock has a stage "{stage}"'))
def has_stage(ctx: Ctx, n: int, stage: str) -> None:
    clock = clock_of(ctx.logs[n - 1][1])
    assert clock is not None
    assert stage in dict(clock.stages)
    assert abs(sum(s for _, s in clock.stages) - clock.wall_seconds) < 1e-6


def _moves(ctx: Ctx, n: int, tool: str) -> list[Any]:
    return [m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == tool]


@then(parsers.parse('loop {n:d}\'s move "{tool}" is refused, saying "{words}"'))
def move_refused(ctx: Ctx, n: int, tool: str, words: str) -> None:
    found = _moves(ctx, n, tool)
    assert found
    assert all(words in (m.refused or "") for m in found)


@then(parsers.parse("loop {n:d}'s screen reads {fixes:d} fixes"))
def reads_fixes(ctx: Ctx, n: int, fixes: int) -> None:
    found = _screen(ctx, n)
    assert found.reading is not None
    assert (found.fixes, found.reading.fixes) == (fixes, fixes)
    assert found.reading.failure_points > 0


@then(parsers.parse('loop {n:d}\'s result is "{verdict}", saying "{words}"'))
def result_is(ctx: Ctx, n: int, verdict: str, words: str) -> None:
    found = ctx.result(n).result
    assert found.verdict == verdict
    assert words in found.text
    assert found.change_set == _screen(ctx, n).change_set


@then(parsers.parse("loop {n:d} played no replay"))
def no_replay(ctx: Ctx, n: int) -> None:
    assert not ctx.payloads(n, VisitsReplayed)
    assert not ctx.replays("trial-", n)
    assert not ctx.replays("held-out-", n)


@then(parsers.parse('loop {n:d}\'s moves "trial" and "run_loop" are skipped'))
def skipped(ctx: Ctx, n: int) -> None:
    moves = ctx.moves(n)
    assert moves["trial"].skipped
    assert moves["run_loop"].skipped
    assert "screen" in moves["trial"].reason


@then(
    parsers.re(
        r"loop (?P<n>\d+)'s screen reads (?P<fixes>at least 1 fix|0 fixes) and "
        r"(?P<breaks>at least 1 break|0 breaks)"
    )
)
def reads(ctx: Ctx, n: str, fixes: str, breaks: str) -> None:
    found = _screen(ctx, int(n)).reading
    assert found is not None
    assert (found.fixes >= 1) == fixes.startswith("at least")
    assert (found.breaks >= 1) == breaks.startswith("at least")
    assert found.guard_points > 0


@then(
    "each broken point's reading holds its task, its tool or kind, both arms' counts, the answers' "
    "classes and two answers"
)
def broken_points(ctx: Ctx) -> None:
    broken = [p for p in _points(ctx, 1) if p.state == "break"]
    assert broken
    for point in broken:
        assert point.task
        assert point.tool or point.kind == "kept"
        assert point.guard
        assert point.start_asks == 10
        assert point.start_right >= 8
        assert point.asks >= 5
        assert point.right < point.asks
        assert sum(count for _, count in point.classes) == point.asks
        assert len(point.answers) == 2


@then(parsers.parse("loop {n:d}'s screen has guard points, none of a held-out task of Kai"))
def guard_not_held_out(ctx: Ctx, n: int) -> None:
    found = _screen(ctx, n)
    held = {t for t, part in ctx.partitions["telecom"].items() if part != "learning"}
    guards = [p for p in (*found.points, *found.start_points) if not p.failure]
    assert [p for p in found.points if not p.failure]
    assert not [p for p in guards if base_task(p.task_id) in held]


@then(
    parsers.parse(
        "every failure point of loop {n:d}'s screen is a failed learning task of its class"
    )
)
def failure_points_learning(ctx: Ctx, n: int) -> None:
    (named,) = ctx.payloads(n, ClassNamed)
    failures = [p for p in _screen(ctx, n).points if p.failure]
    assert failures
    assert {p.task_id for p in failures} <= set(named.failure_class.learning)


@then(
    parsers.parse(
        "loop {n:d}'s screen lists a point of task \"{task}\" as not readable, with the start's "
        "count"
    )
)
def not_readable(ctx: Ctx, n: int, task: str) -> None:
    found = [p for p in _points(ctx, n) if p.task == task]
    assert found
    assert all(p.state == "not_readable" for p in found)
    assert all(p.start_asks == 10 and p.start_right < 8 and p.asks == 0 for p in found)
    reading = _screen(ctx, n).reading
    assert reading is not None
    assert reading.not_readable == len(found)
    assert "not readable" in reading.text


@then(parsers.parse('the changed agent was asked at no point of task "{task}"'))
def not_asked(ctx: Ctx, task: str) -> None:
    assert task not in {p.task_id for p in _screen(ctx, 1).points}


@then(parsers.parse("loop {n:d}'s screen reads 0 breaks and at least 1 point that asks again"))
def asks_again(ctx: Ctx, n: int) -> None:
    found = _screen(ctx, n).reading
    assert found is not None
    assert found.breaks == 0
    assert found.asks_again >= 1
    again = [p for p in found.points if p.state == "asks_again"]
    assert all(p.proposed > 0 and len(p.answers) == 2 for p in again)


@then(parsers.parse("loop {n:d}'s trial was played"))
def trial_was_played(ctx: Ctx, n: int) -> None:
    assert [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "trial"]
    assert not ctx.moves(n)["trial"].skipped


@then(
    parsers.parse("loop {n:d}'s screen is recorded before its trial, with the change set's record")
)
def before_trial(ctx: Ctx, n: int) -> None:
    payloads = [e.payload for e in ctx.logs[n - 1][1]]
    screen = _screen(ctx, n)
    trial = next(p for p in payloads if isinstance(p, VisitsReplayed) and p.purpose == "trial")
    assert payloads.index(screen) < payloads.index(trial)
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    assert screen.change_set == changed.record
    assert screen.loop == n
    assert not ctx.replays("screen", n)


@then("the reading gives each point its kind, its task and both arms' counts")
def reading_points(ctx: Ctx) -> None:
    screen = _screen(ctx, 1)
    points = _points(ctx, 1)
    assert len(points) == len(screen.points)
    for point, asked, answers in zip(points, screen.points, screen.answers, strict=True):
        assert (point.kind, point.task) == (asked.turn.kind, asked.task_id)
        assert point.guard != asked.failure
        assert point.start_asks == 10
        assert point.asks == answers.asks
        assert point.right == answers.candidate_right


@then(parsers.parse("loop {n:d}'s result's tokens hold the screen's"))
def tokens_hold(ctx: Ctx, n: int) -> None:
    payloads = [e.payload for e in ctx.logs[n - 1][1]]
    result = ctx.result(n)
    before = payloads[: payloads.index(result)]
    moves = sum(p.move.tokens for p in before if isinstance(p, MoveMade))
    screen = _screen(ctx, n)
    assert screen.tokens > 0
    assert result.result.tokens >= moves + screen.tokens


@then(parsers.parse('loop {n:d}\'s fixed order recorded no move "{tool}"'))
def no_move(ctx: Ctx, n: int, tool: str) -> None:
    assert not _moves(ctx, n, tool)


@then(parsers.parse("every point of loop {n:d}'s screen was asked of the change {asks:d} times"))
def asked_times(ctx: Ctx, n: int, asks: int) -> None:
    screen = _screen(ctx, n)
    assert screen.answers
    assert {a.asks for a in screen.answers} == {asks}
    assert {len(a.candidate_classes) for a in screen.answers} == {asks}


@then(parsers.parse("the start was asked {asks:d} times at each of its points"))
def start_asked(ctx: Ctx, asks: int) -> None:
    screen = _screen(ctx, 1)
    assert screen.start_points
    assert len(screen.start_points) == len(screen.start_answers)
    assert {a.asks for a in screen.start_answers} == {asks}
    assert {point_key(p) for p in screen.points} <= {point_key(p) for p in screen.start_points}


def _earlier_screen(ctx: Ctx) -> ScreenRan:
    assert ctx.earlier is not None
    (found,) = [
        e.payload for e in ctx.earlier
        if isinstance(e.payload, ScreenRan) and e.payload.change_set
    ]  # fmt: skip
    return found


@then(parsers.parse("loop {n:d}'s screen asked the start at no point the record's screen asked"))
def start_not_asked_again(ctx: Ctx, n: int) -> None:
    before = {point_key(p) for p in _earlier_screen(ctx).start_points}
    screen = _screen(ctx, n)
    assert before
    assert not before & {point_key(p) for p in screen.start_points}
    assert {point_key(p) for p in screen.points} <= before
    assert screen.tokens < _earlier_screen(ctx).tokens


@then(parsers.parse("loop {n:d}'s reading holds the start's counts the record's screen read"))
def same_start_counts(ctx: Ctx, n: int) -> None:
    was = _earlier_screen(ctx).reading
    assert was is not None
    counts = {(p.task, p.kind, p.tool): (p.start_right, p.start_asks) for p in was.points}
    for point in _points(ctx, n):
        assert counts[(point.task, point.kind, point.tool)] == (
            point.start_right, point.start_asks,
        )  # fmt: skip


@then('the lab agent was offered the move "screen" after its implement, with its sizes')
def offered(ctx: Ctx) -> None:
    asks = ctx.asked("choose", 1)
    offered_at = [a for a in asks if any(m.move == "screen" for m in a.legal)]
    assert offered_at
    assert all(any(c.here for c in a.state.change_sets) for a in offered_at)
    (legal,) = [m for m in offered_at[0].legal if m.move == "screen"]
    assert "asks (1 to 20" in legal.arguments
    assert "guard (0 to 16" in legal.arguments
    assert not any(m.move == "screen" for m in asks[0].legal)


@then(
    parsers.parse(
        "loop {n:d}'s move \"screen\" was made, with the reading and the change set's record"
    )
)
def screen_made(ctx: Ctx, n: int) -> None:
    (move,) = _moves(ctx, n, "screen")
    screen = _screen(ctx, n)
    assert screen.reading is not None
    assert move.refused is None
    assert move.error is None
    assert not move.skipped
    assert (move.record, move.text, move.tokens, move.episodes) == (
        screen.change_set, screen.reading.text, screen.tokens, 0,
    )  # fmt: skip
    assert screen.reading.breaks >= 1


@then(
    parsers.parse('loop {n:d}\'s moves "trial" and "run_loop" were made after it, neither refused')
)
def made_after(ctx: Ctx, n: int) -> None:
    tools = [m.move.tool for m in ctx.payloads(n, MoveMade)]
    assert tools.index("screen") < tools.index("trial")
    for tool in ("trial", "run_loop"):
        found = _moves(ctx, n, tool)
        assert found
        assert all(m.refused is None and not m.skipped for m in found)
    assert [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "trial"]


@then("the lab agent's ask after the screen holds the reading in the change set's line")
def ask_holds_reading(ctx: Ctx) -> None:
    screen = _screen(ctx, 1)
    assert screen.reading is not None
    assert screen.change_set is not None
    asks = [a for a in ctx.asked("choose", 1) if any("screen" in m for m in a.moves)]
    assert asks
    short = screen.change_set.removeprefix("sha256:")[:12]
    lines = [line for line in asks[0].records if line.startswith(short)]
    assert lines, asks[0].records
    assert all(screen.reading.text in line for line in lines), asks[0].records
    (changed,) = [c for c in asks[0].state.change_sets if c.record == screen.change_set]
    assert changed.screen == "breaks"


@then(parsers.parse("loop {n:d}'s screen has {count:d} guard point"))
def guard_count(ctx: Ctx, n: int, count: int) -> None:
    screen = _screen(ctx, n)
    assert len([p for p in screen.points if not p.failure]) == count
    assert {a.asks for a in screen.answers} <= {5, 10}


@then(parsers.parse("the performance agent's ask in loop {n:d} holds loop {m:d}'s reading"))
def next_ask_holds(ctx: Ctx, n: int, m: int) -> None:
    reading = _screen(ctx, m).reading
    assert reading is not None
    asks = ctx.asked("plan_change", n)
    assert asks
    assert any(reading.text in line for line in asks[0].earlier), asks[0].earlier
