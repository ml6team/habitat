"""Step definitions for features/harness_decisions.feature (design note 166, parts 4 and 5).
Offline: the synthetic world's loops of the harness through the runner under `harness.screen`
and `harness.lab`, with what the executor was asked for recorded."""

import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    AgentLoopFinished,
    ChangeSetRecorded,
    CheckPlayed,
    ExperimentRunEnded,
    MemoryWritten,
    MoveMade,
    PinnedSetRecorded,
    PlaysRecorded,
    ResultRecorded,
    ScenariosRan,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.harness_loop import RULE_REVERTS, VERIFIED_WORDS
from habitat_core.harness_records import Move
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LabRunner, lab_run_name
from habitat_control.shell.lab_scenarios import reference_of
from habitat_control.shell.lab_scenarios_synthetic import (
    SyntheticMove,
    SyntheticScenariosExecutor,
)

from . import test_harness_check_feature as checks
from .fake_services import copy_reference
from .harness_lab_support import LabSeen
from .test_closed_open_items_feature import Store
from .test_harness_loop_feature import NAME, _names

scenarios("harness_decisions.feature")

DEFAULTS: dict[str, dict[str, Any]] = {
    "plan": {"diagnoses": "$diagnosis:kai"}, "implement": {"plan": "$plan"},
    "screen": {"change_set": "$change_set"}, "trial": {"change_set": "$change_set"},
    "run_loop": {"change_set": "$change_set"}, "adopt": {"change_set": "$change_set"},
    "refuse": {"change_set": "$change_set"},
}  # fmt: skip
HELD = ("t2", "t4", "t5", "t6", "t8")


@dataclass
class Ctx(checks.Ctx):
    pass


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _moves(ctx: Ctx, n: int, tool: str | None = None) -> list[Move]:
    return [m.move for m in ctx.payloads(n, MoveMade) if tool is None or m.move.tool == tool]


def _held(ctx: Ctx, n: int) -> list[VisitsReplayed]:
    return [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "held_out"]


def _ended(ctx: Ctx, run: int = 1) -> ExperimentRunEnded:
    return next(
        e for n in range(1, len(ctx.logs) + 1) for e in ctx.payloads(n, ExperimentRunEnded)
        if e.experiment_run == run
    )  # fmt: skip


def _ask_text(ask: Any) -> str:
    return "\n".join(
        [
            *ask.position, *ask.moves, *ask.records, *ask.bank, ask.refused,
            *(f"{m.move} {m.arguments} {m.does}" for m in ask.legal),
        ]
    )  # fmt: skip


# --- The world and the spec ----------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    checks.world(ctx)


@given(
    parsers.parse(
        "a deciding spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    ctx.harness = {
        "agents": _names(agents), "check": {"plays": plays}, "screen": {},
        "lab": {"max_loops": 1, "max_experiment_runs": 1},
    }  # fmt: skip
    ctx.reference = n


@given(parsers.parse("the lab agent decides in {loops:d} loops an experiment run"))
def loops(ctx: Ctx, loops: int) -> None:
    ctx.harness["lab"] = {**ctx.harness["lab"], "max_loops": loops}


@given(parsers.parse("the lab agent has {moves:d} moves a loop"))
def moves_a_loop(ctx: Ctx, moves: int) -> None:
    ctx.harness["lab"] = {**ctx.harness["lab"], "moves": moves}


@given("the spec names no lab agent")
def no_lab(ctx: Ctx) -> None:
    del ctx.harness["lab"]


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    checks.fixes(ctx)


@given(
    parsers.parse(
        "a context change for {agent} that fixes its class and breaks the {store}'s visit of "
        "the travel abroad"
    )
)
def fixes_and_breaks(ctx: Ctx, agent: str, store: str) -> None:
    checks.fixes_and_breaks(ctx, agent, store)


@given("the changed arm's pinned set dips within the margin")
def dips(ctx: Ctx) -> None:
    checks.dips(ctx)


@given(
    parsers.parse('Kai\'s tasks "{learning}" are in the learning partition and "{held}" held out')
)
def partitions(ctx: Ctx, learning: str, held: str) -> None:
    ctx.partitions["telecom"] = {
        **dict.fromkeys(_names(learning), "learning"), **dict.fromkeys(_names(held), "held_out"),
    }  # fmt: skip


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


@given(parsers.parse("the lab agent fails at choice {choice:d} of loop {loop:d}"))
def lab_fails(ctx: Ctx, choice: int, loop: int) -> None:
    ctx.script(
        lab_errors={
            **ctx.world.harness.lab_errors, (loop, choice - 1): "the lab runner did not answer",
        }
    )  # fmt: skip


@given(parsers.parse("the run stops before the replay without loop {n:d}"))
def stops(ctx: Ctx, n: int) -> None:
    ctx.stop.append(("processes", f"processes-check-end-{n}-without{n}"))


RECORD_RUNS = tuple(f"exp-an-earlier-experiment-{n}-layers-s0" for n in range(6, 0, -1))


@given(
    parsers.parse(
        "the record holds {count:d} runs of other experiments that each adopted a change for "
        "Kai without a check"
    )
)
def record_runs(ctx: Ctx, count: int) -> None:
    earlier = Ctx(tmp=ctx.tmp / "earlier", root=ctx.root, reference=ctx.reference)
    earlier.tmp.mkdir()
    earlier.harness = {"agents": ["kai", "dev"], "check": {"plays": 5}}
    earlier.world = ctx.world
    # The first loop of two: its experiment run has not ended, so no check covered it.
    loaded = earlier.loaded([0, 1])
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(earlier.root, earlier.tmp / "submitted", run_id, 0)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id=run_id, world=earlier.world,
        task_partitions=earlier.partitions,
    )  # fmt: skip
    LabRunner(
        store=store, loaded=loaded, seed=0,  # type: ignore[arg-type]
        executor=LabSeen(inner, run_id, earlier.calls, earlier.stop),  # type: ignore[arg-type]
        synthetic=True, clock=time.time,
    ).run()  # fmt: skip
    log = store.read()
    (result,) = [e.payload for e in log if isinstance(e.payload, ResultRecorded)]
    assert (result.result.verdict, result.result.provisional) == ("adopted", True)
    ctx.record = [(name, log) for name in RECORD_RUNS[:count]]


# --- Runs ----------------------------------------------------------------------------------------


@when("the experiment plays its deciding loops")
def plays(ctx: Ctx) -> None:
    checks._play(ctx)  # pyright: ignore[reportPrivateUsage]


@when("the experiment plays its deciding loops, each run twice")
def plays_twice(ctx: Ctx) -> None:
    checks._play(ctx, again=True)  # pyright: ignore[reportPrivateUsage]


@when("the experiment plays its first deciding loop")
def plays_first(ctx: Ctx) -> None:
    """One loop of the two the spec allows: its experiment run does not end with it."""
    loaded = ctx.loaded([0, 1])
    run_id = lab_run_name(NAME, 0, simulated=True)
    store = Store(ctx.root, ctx.tmp / "submitted", run_id, 0)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=0, run_id=run_id, world=ctx.world,
        task_partitions=ctx.partitions,
    )  # fmt: skip
    LabRunner(
        store=store, loaded=loaded, seed=0,  # type: ignore[arg-type]
        executor=checks.Dipping(  # type: ignore[arg-type]
            inner, run_id, ctx.calls, ctx.stop, ctx.dip, ctx.fails, ctx.only
        ),
        synthetic=True, clock=time.time,
    ).run()  # fmt: skip
    ctx.logs = [(run_id, store.read())]


@when("it runs 1 fixed loop that screens")
def fixed(ctx: Ctx) -> None:
    checks._play(ctx, 1)  # pyright: ignore[reportPrivateUsage]


# --- Deny cases ----------------------------------------------------------------------------------


@then(parsers.parse('loop {n:d}\'s move "{tool}" was refused, saying "{words}"'))
def refused(ctx: Ctx, n: int, tool: str, words: str) -> None:
    found = [m for m in _moves(ctx, n, tool) if m.refused]
    assert found, [m.tool for m in _moves(ctx, n)]
    assert words in (found[0].refused or "")


@then(parsers.parse("loop {n:d} went on after it"))
def went_on(ctx: Ctx, n: int) -> None:
    moves = [m for m in _moves(ctx, n) if m.tool not in ("index", "track")]
    first = next(i for i, m in enumerate(moves) if m.tool in ("run_loop", "adopt"))
    assert len(moves) > first + 1


@then(parsers.parse("loop {n:d} played no check of the processes before its experiment run ended"))
@then(parsers.parse("loop {n:d} played no check of the processes"))
def no_check(ctx: Ctx, n: int) -> None:
    assert not ctx.payloads(n, CheckPlayed)


@then("no held-out replay was played for the refused move")
def none_played(ctx: Ctx) -> None:
    moves = _moves(ctx, 1)
    refused_at = next(i for i, m in enumerate(moves) if m.tool == "run_loop" and m.refused)
    assert moves[refused_at].episodes == 0
    # What the loop measured afterwards is within the ceilings.
    for look in _held(ctx, 1):
        assert len(look.targets) <= 6


@then(parsers.parse("no held-out replay was played in loop {n:d}"))
def no_replay(ctx: Ctx, n: int) -> None:
    assert not _held(ctx, n)
    assert not ctx.replays("held-out-", n)


@then(
    "no ask of the lab agent, the diagnostic agent, the performance agent or the tracker "
    "names a held-out task of Kai or a case of one"
)
def names_none(ctx: Ctx) -> None:
    held = {t.task for n in (1, 2) for look in _held(ctx, n) for t in look.targets}
    episodes = {
        v.episode
        for n in (1, 2) for look in _held(ctx, n)
        for arm in (look.changed, look.unchanged) for plays in arm for v in plays
    }  # fmt: skip
    assert held
    assert held <= set(HELD)
    texts: list[str] = [_ask_text(a) for a in ctx.asked("choose")]
    texts += [a.question for a in ctx.asked("diagnose_loop")]
    texts += ["\n".join(a.earlier) for a in ctx.asked("plan_change")]
    texts += ["\n".join(a.of.earlier) for a in ctx.asked("implement_change")]
    texts += [f"{a.figures} {a.result.text} {a.change_lines}" for a in ctx.asked("track_loop")]
    texts += [a.content for a in ctx.asked("remember")]
    assert len(texts) > 10
    for text in texts:
        for task in HELD:
            assert not re.search(rf"(?<![\w-]){task}(?![\w-])", text), (task, text)
        for episode in episodes:
            assert episode not in text


# --- run_loop ------------------------------------------------------------------------------------


def _looks(ctx: Ctx, n: int, look: int) -> list[VisitsReplayed]:
    return [r for r in _held(ctx, n) if r.look == look]


@then(
    parsers.parse(
        "loop {n:d}'s first run_loop played {tasks:d} held-out tasks once a side and the pinned set"
    )
)
def first_look(ctx: Ctx, n: int, tasks: int) -> None:
    (look,) = _looks(ctx, n, 1)
    assert len(look.targets) == tasks
    assert all(len(plays) == 1 for arm in (look.changed, look.unchanged) for plays in arm)
    assert [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "pinned"]


def _measured(ctx: Ctx, n: int, which: int) -> Move:
    return [m for m in _moves(ctx, n, "run_loop") if not m.refused][which]


@then(
    parsers.parse(
        'its move\'s words give look 1, "{tasks}", the pinned set, the signals and "{line}"'
    )
)
def first_words(ctx: Ctx, tasks: str, line: str) -> None:
    move = _measured(ctx, 1, 0)
    for words in ("look 1", tasks, "on its pinned set", "signals:", line, "handed"):
        assert words in move.text, (words, move.text)
    assert move.record == ctx.payloads(1, ChangeSetRecorded)[-1].record
    assert move.episodes > 0


@then("its move names no held-out task")
def move_names_none(ctx: Ctx) -> None:
    move = _measured(ctx, 1, 0)
    for look in _held(ctx, 1):
        for target in look.targets:
            assert not re.search(rf"(?<![\w-]){target.task}(?![\w-])", move.text)


@then(
    parsers.parse(
        "loop {n:d}'s second run_loop played {fresh:d} held-out task {replays:d} times a side "
        "and {more:d} held-out tasks {top:d} more time a side"
    )
)
def second_look(ctx: Ctx, n: int, fresh: int, replays: int, more: int, top: int) -> None:
    first = {t.task for look in _looks(ctx, n, 1) for t in look.targets}
    found = _looks(ctx, n, 2)
    sizes = sorted(
        (len(look.targets), len(look.changed[0]), {t.task for t in look.targets} <= first)
        for look in found
    )
    assert sizes == sorted([(fresh, replays, False), (more, top, True)])
    for look in found:
        assert all(len(a) == len(b) for a, b in zip(look.changed, look.unchanged, strict=True))


@then(parsers.parse("the pinned set was replayed once in loop {n:d}"))
def pinned_once(ctx: Ctx, n: int) -> None:
    assert len([r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "pinned"]) == 1


@then(
    parsers.parse(
        "its second reading counts {plays:d} plays a side over {tasks:d} tasks and gives look "
        "{look:d}"
    )
)
def second_reading(ctx: Ctx, plays: int, tasks: int, look: int) -> None:
    move = _measured(ctx, 1, 1)
    assert f"look {look}" in move.text
    assert f"of {plays} with the change" in move.text
    assert f"of {tasks} tasks won" in move.text


@then(parsers.parse("loop {n:d}'s result holds {looks:d} looks"))
def result_looks(ctx: Ctx, n: int, looks: int) -> None:
    found = ctx.result(n).result
    assert found.looks == looks
    assert found.held_with is not None
    assert found.held_with.played == 6


# --- The decisions -------------------------------------------------------------------------------


@then(
    parsers.parse(
        'loop {n:d}\'s result is "{verdict}" by the lab agent, with its reason and the line '
        '"{line}"'
    )
)
def decided(ctx: Ctx, n: int, verdict: str, line: str) -> None:
    found = ctx.result(n).result
    assert (found.verdict, found.decided_by) == (verdict, "lab_agent")
    assert found.reason == f"the script's {'adopt' if verdict == 'adopted' else 'refuse'}"
    assert found.rule == line
    assert found.rule_adopts is (line == "by the rule: would adopt")
    assert found.reason in found.text
    assert line in found.text
    if verdict == "adopted":
        assert found.provisional


@then(
    parsers.parse(
        "loop {n:d}'s result is \"{verdict}\" by the lab agent, with its reason and no rule's line"
    )
)
def decided_unread(ctx: Ctx, n: int, verdict: str) -> None:
    found = ctx.result(n).result
    assert (found.verdict, found.decided_by, found.rule) == (verdict, "lab_agent", "")
    assert found.rule_adopts is None
    assert found.reason == "the script's refuse"


@then(parsers.parse('loop {n:d}\'s result is "{verdict}" by the rule, with the line "{line}"'))
def decided_by_rule(ctx: Ctx, n: int, verdict: str, line: str) -> None:
    found = ctx.result(n).result
    assert (found.verdict, found.decided_by) == (verdict, "rule")
    assert found.rule.startswith(line)


@then(parsers.parse("loop {n:d}'s result holds no reason of a lab agent"))
def no_reason(ctx: Ctx, n: int) -> None:
    assert ctx.result(n).result.reason == ""


@then(parsers.parse("loop {n:d}'s end names the {who} as adopter"))
def adopter(ctx: Ctx, n: int, who: str) -> None:
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.adopted_by is not None
    assert (ended.adopted_by.by, ended.adopted_by.name) == (
        ("agent", "lab") if who == "lab agent" else ("rule", "screen")
    )


@then(parsers.parse("loop {n:d} ended with the adoption and made no further move of the lab agent"))
def ended_with(ctx: Ctx, n: int) -> None:
    moves = [m for m in _moves(ctx, n) if m.tool not in ("index", "track")]
    assert moves[-1].tool == "adopt"
    assert len(_moves(ctx, n, "run_loop")) == 1


@then(parsers.parse("loop {n:d} hands on the change set's configuration"))
def hands_on_change(ctx: Ctx, n: int) -> None:
    assert ctx.ended_on(n) != ctx.start(n)
    assert ctx.ended_on(n) == _held(ctx, n)[0].candidate


@then(parsers.parse("loop {n:d} hands on its start"))
@then(parsers.parse("loop {n:d} adopted nothing and hands on its start"))
def hands_on_start(ctx: Ctx, n: int) -> None:
    assert ctx.ended_on(n) == ctx.start(n)
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.nothing_adopted


@then(parsers.parse("loop {n:d} hands on loop {m:d}'s start"))
def hands_on_earlier(ctx: Ctx, n: int, m: int) -> None:
    assert ctx.ended_on(n) == ctx.start(m)
    assert ctx.start(n) != ctx.start(m)


@then(parsers.parse("the end check in loop {n:d} covered loop {m:d} and reads none broken"))
def end_holds(ctx: Ctx, n: int, m: int) -> None:
    played = ctx.check(n, "end")
    assert (played.covers, played.checked, played.broken) == ((m,), (m,), ())


@then(
    parsers.parse(
        "experiment run {run:d} ended with {verified:g} verified points and {provisional:g} "
        "provisional"
    )
)
def run_ended(ctx: Ctx, run: int, verified: float, provisional: float) -> None:
    ended = _ended(ctx, run)
    assert (ended.gain_points, ended.provisional_points) == (verified, provisional)


@then(parsers.parse('its rate says "{words}"'))
def rate_says(ctx: Ctx, words: str) -> None:
    ended = _ended(ctx)
    assert words in ended.rate
    assert any(words.split("(")[-1].rstrip(")") in why for why in ended.provisional_why) or (
        "in effect" in words and any("in effect" in why for why in ended.provisional_why)
    )
    assert words in ctx.last_line()


@then(parsers.parse('loop {n:d}\'s finding says "{words}"'))
def finding_says(ctx: Ctx, n: int, words: str) -> None:
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert words in ended.finding


@then(
    parsers.parse(
        'its end lists the decision of loop {n:d} with the reason, the rule\'s line and "{state}"'
    )
)
def decision_listed(ctx: Ctx, n: int, state: str) -> None:
    ended = _ended(ctx)
    (line,) = [d for d in ended.decisions if d.startswith(f"learning loop {n}: adopt")]
    for words in ("the script's adopt", "by the rule: would adopt", state):
        assert words in line, (words, line)
    assert "Decisions" in ctx.last_line() or "decision" in ctx.last_line()


@then("its end lists no decision where the lab agent and the rule differed")
def none_differed(ctx: Ctx) -> None:
    assert _ended(ctx).differed == ()


@then(
    parsers.parse(
        "its end lists the decision of loop {n:d} among those where the lab agent and the "
        "rule differed"
    )
)
def differed(ctx: Ctx, n: int) -> None:
    ended = _ended(ctx)
    assert [d for d in ended.differed if d.startswith(f"learning loop {n}:")]
    assert "differed" in ctx.last_line()


@then(
    parsers.parse(
        "loop {n:d} recorded the revert of loop {m:d} with the lab agent's reason, and ended"
    )
)
def reverted(ctx: Ctx, n: int, m: int) -> None:
    (played,) = [c for c in ctx.payloads(n, CheckPlayed) if c.kind == "revert"]
    assert (played.withdrawn, played.reverted, played.plays) == (m, (m,), ())
    assert played.reason == "the script's revert"
    moves = [m_ for m_ in _moves(ctx, n) if m_.tool not in ("index", "track")]
    assert [m_.tool for m_ in moves] == ["revert"]
    assert not ctx.payloads(n, ResultRecorded)


@then("the tracker agent was asked with the revert and its reason")
def tracker_reverted(ctx: Ctx) -> None:
    asks = [a for a in ctx.asked("track_loop", 2) if "check" in a.figures]
    (ask,) = asks
    assert "the script's revert" in str(ask.figures["check"])
    assert ask.result.verdict == "reverted"
    assert [entry["loop"] for entry in ask.figures["reverted_loops"]] == [1]


@then(parsers.parse("its end lists the decision of loop {n:d}, a revert, with its reason"))
def revert_listed(ctx: Ctx, n: int) -> None:
    ended = _ended(ctx)
    (line,) = [d for d in ended.decisions if d.startswith(f"learning loop {n}: revert")]
    assert "the script's revert" in line
    assert ended.reverted == (1,)


# --- The check -----------------------------------------------------------------------------------


@then(
    parsers.parse(
        "loop {n:d} played a check the lab agent asked for, covering loop {m:d}, on the "
        "configuration in effect"
    )
)
def asked_check(ctx: Ctx, n: int, m: int) -> None:
    played = ctx.check(n, "asked")
    assert (played.covers, played.checked) == ((m,), (m,))
    assert played.config == ctx.start(n) == ctx.ended_on(m)
    assert played.plays
    assert played.batches[0] == 3


@then("its line is in the move's words, and it reverted nothing")
def check_words(ctx: Ctx) -> None:
    played = ctx.check(2, "asked")
    move = next(m for m in _moves(ctx, 2, "check") if not m.refused)
    assert played.text in move.text
    assert played.reverted == ()
    assert ctx.ended_on(2) == ctx.start(2)


@then(parsers.parse('loop {n:d}\'s second "{tool}" was refused'))
def second_refused(ctx: Ctx, n: int, tool: str) -> None:
    first, second = _moves(ctx, n, tool)
    assert first.refused is None
    assert second.refused


@then(parsers.parse("loop {n:d} played no end check"))
def no_end_check(ctx: Ctx, n: int) -> None:
    assert not [c for c in ctx.payloads(n, CheckPlayed) if c.kind in ("end", "repeat")]


@then(parsers.parse('loop {n:d}\'s reading holds the signal "{name}" as fired, with its counts'))
def signal_fired(ctx: Ctx, n: int, name: str) -> None:
    found = ctx.result(n).result
    (signal,) = [s for s in found.signals if s.name == name]
    assert signal.fired
    assert "passed" in signal.read
    move = _measured(ctx, n, 0)
    assert f"{name} fired" in move.text


@then(
    parsers.parse(
        "the end check in loop {n:d} covered loops {covers} and read the travel abroad's "
        "{store} visit broken"
    )
)
def end_broken(ctx: Ctx, n: int, covers: str, store: str) -> None:
    checks.end_broken(ctx, n, covers, store)


def _after(ctx: Ctx, n: int) -> list[Move]:
    return [m for m in _moves(ctx, n) if m.arguments.get("after_check")]


@then(
    'the lab agent was asked after it with the check\'s line, and only "revert" and "keep" '
    "were legal"
)
def asked_after(ctx: Ctx) -> None:
    played = ctx.check(1, "end")
    (ask,) = [a for a in ctx.asked("choose", 1) if a.state.after_check]
    assert ask.state.after_check == played.text
    assert [m.move for m in ask.legal] == ["revert", "keep"]
    assert played.text in "\n".join(ask.position)


@then(
    parsers.parse(
        "loop {k:d} was withdrawn by the lab agent, and the broken visit's journey played "
        "again {plays:d} times without it"
    )
)
def withdrawn_by_agent(ctx: Ctx, k: int, plays: int) -> None:
    checks.withdrawn(ctx, k, plays)
    (move,) = _after(ctx, 1)
    assert (move.tool, move.fallback) == ("revert", None)
    (repeat,) = [c for c in ctx.payloads(1, CheckPlayed) if c.kind == "repeat"]
    assert repeat.reason == "the script's revert"


@then(
    parsers.parse(
        "loop {k:d} was withdrawn, and the broken visit's journey played again {plays:d} "
        "times without it"
    )
)
def withdrawn(ctx: Ctx, k: int, plays: int) -> None:
    checks.withdrawn(ctx, k, plays)


@then(
    parsers.parse(
        'its end lists the decision of loop {n:d} with the reason, the rule\'s line and "reverted"'
    )
)
def decision_reverted(ctx: Ctx, n: int) -> None:
    decision_listed(ctx, n, "reverted")


@then(
    parsers.parse(
        "loop {n:d} recorded the lab agent's keep with its reason, and no journey was played again"
    )
)
def kept(ctx: Ctx, n: int) -> None:
    (move,) = _after(ctx, n)
    assert (move.tool, move.reason) == ("keep", "the script's keep")
    assert not [c for c in ctx.payloads(n, CheckPlayed) if c.kind == "repeat"]


@then(
    parsers.parse("loop {n:d} recorded a revert made in the lab agent's place, by note 162's rule")
)
def fell_back(ctx: Ctx, n: int) -> None:
    (move,) = _after(ctx, n)
    assert move.tool == "revert"
    assert move.fallback == "the lab runner did not answer"
    assert RULE_REVERTS in move.reason
    (repeat,) = [c for c in ctx.payloads(n, CheckPlayed) if c.kind == "repeat"]
    assert repeat.reason == ""


@then("the lab agent was asked once after the broken check")
def asked_once(ctx: Ctx) -> None:
    assert len([a for a in ctx.asked("choose", 1) if a.state.after_check]) == 1
    assert len(_after(ctx, 1)) == 1


@then(parsers.parse("loop {n:d} recorded one end check and one replay without loop {m:d}"))
def once_each(ctx: Ctx, n: int, m: int) -> None:
    kinds = [c.kind for c in ctx.payloads(n, CheckPlayed)]
    assert kinds == ["end", "repeat"]
    assert ctx.check(n, "repeat").withdrawn == m


# --- What the lab agent is told ------------------------------------------------------------------


def _ask_after(ctx: Ctx, n: int, tool: str) -> Any:
    """The lab agent's ask for the move after its first `tool` of loop `n`."""
    at = next(i for i, m in enumerate(a for a in _chosen(ctx, n)) if m.tool == tool)
    return ctx.asked("choose", n)[at + 1]


def _chosen(ctx: Ctx, n: int) -> list[Move]:
    return [m for m in _moves(ctx, n) if m.tool not in ("index", "track")]


def _change_line(ctx: Ctx, ask: Any) -> str:
    record = ctx.payloads(1, ChangeSetRecorded)[-1].record
    return next(line for line in ask.records if line.startswith(record[7:19]))


@then(
    "loop 1's ask after the run_loop holds the reading in the change set's line: its looks, "
    "its counts by task and the rule's line"
)
def reading_in_ask(ctx: Ctx) -> None:
    line = _change_line(ctx, _ask_after(ctx, 1, "run_loop"))
    for words in ("its held-out reading: look 1", "of 4 tasks won 4, lost 0, tied 0",
                  "by the rule: would adopt"):  # fmt: skip
        assert words in line, (words, line)


@then("that line holds the change set's summary and its surfaces")
def summary_in_line(ctx: Ctx) -> None:
    changed = ctx.payloads(1, ChangeSetRecorded)[-1].change_set
    line = _change_line(ctx, _ask_after(ctx, 1, "run_loop"))
    assert changed.summary
    assert changed.summary[:60] in line
    for change in changed.changes:
        assert change.surface in line


@then("the plan's line in that ask holds what it puts at risk")
def at_risk_in_line(ctx: Ctx) -> None:
    ask = _ask_after(ctx, 1, "run_loop")
    (line,) = [r for r in ask.records if ": plan for the diagnosis" in r]
    assert "puts at risk: " in line


@then(
    'that ask\'s position holds the two conditions of "verified", the uses of held-out '
    "tasks, Kai's pinned set's size and its visits with the reference's counts"
)
def position_holds(ctx: Ctx) -> None:
    ask = _ask_after(ctx, 1, "run_loop")
    said = "\n".join(ask.position)
    (pinned,) = [p for p in ctx.payloads(1, PinnedSetRecorded) if p.agent == "kai"]
    for words in (
        VERIFIED_WORDS, "4 held-out tasks measured on so far",
        f"Kai's pinned set: {len(pinned.pinned)} tasks",
        "the travel abroad's Telco visit passed",
    ):  # fmt: skip
        assert words in said, (words, said)
    assert re.search(r"Kai's visits of the processes, in the \d+ plays? of the start", said)


@then(parsers.parse('loop {n:d}\'s first ask says the adoption of loop {m:d} is "{state}"'))
def adoption_state(ctx: Ctx, n: int, m: int, state: str) -> None:
    said = "\n".join(ctx.asked("choose", n)[0].position)
    assert f"the adoption of learning loop {m} (Kai) is in effect: {state}" in said


@then('the legal moves of loop 2\'s first ask hold "revert" and "check", each with its words')
def legal_words(ctx: Ctx) -> None:
    legal = {m.move: m for m in ctx.asked("choose", 2)[0].legal}
    assert "Withdraws the newest adoption in effect" in legal["revert"].does
    assert "reverts nothing" in legal["check"].does


# --- Precedents, and what an agent does right ----------------------------------------------------


def _precedents(lines: Any, agent: str) -> list[str]:
    return [line for line in lines if line.startswith(f"precedent, {agent}: ")]


@then(
    parsers.parse(
        "loop {n:d}'s first ask of the lab agent holds a precedent of Kai: loop {m:d}'s class, "
        '"{state}"'
    )
)
def precedent_in_ask(ctx: Ctx, n: int, m: int, state: str) -> None:
    (line,) = _precedents(ctx.asked("choose", n)[0].bank, "Kai")
    assert f"learning loop {m}" in line
    assert state in line
    assert "the class" in line


@then(parsers.parse("loop {n:d}'s question to the diagnostic agent holds the same precedent"))
def precedent_in_question(ctx: Ctx, n: int) -> None:
    (line,) = _precedents(ctx.asked("choose", n)[0].bank, "Kai")
    (ask,) = ctx.asked("diagnose_loop", n)
    assert line in ask.question


@then(parsers.parse("loop {n:d}'s plan ask for Dev holds no precedent of Kai"))
def plan_other_agent(ctx: Ctx, n: int) -> None:
    (ask,) = ctx.asked("plan_change", n)
    assert ask.agent == "dev"
    assert not _precedents(ask.earlier, "Kai")
    assert any("no precedent of Dev" in line for line in ask.earlier)


@then(
    parsers.parse(
        "loop {n:d}'s first ask of the lab agent holds {count:d} precedents of Kai, the "
        'newest run\'s first, each "{state}"'
    )
)
def record_precedents(ctx: Ctx, n: int, count: int, state: str) -> None:
    lines = _precedents(ctx.asked("choose", n)[0].bank, "Kai")
    assert len(lines) == count
    assert all(state in line for line in lines), lines
    assert "an-earlier-experiment-6" in lines[0]
    assert "an-earlier-experiment-2" in lines[-1]


@then(parsers.parse("loop {n:d}'s plan ask for Kai holds the same {count:d} precedents"))
def plan_precedents(ctx: Ctx, n: int, count: int) -> None:
    (ask,) = ctx.asked("plan_change", n)
    assert _precedents(ask.earlier, "Kai") == _precedents(ctx.asked("choose", n)[0].bank, "Kai")
    assert len(_precedents(ask.earlier, "Kai")) == count


def _right(ctx: Ctx) -> tuple[list[str], list[str]]:
    (plan,) = ctx.asked("plan_change", 1)
    changed = ctx.asked("implement_change", 1)[0]
    return list(plan.earlier), list(changed.of.earlier)


@then(
    "loop 1's plan ask and its change set ask hold Kai's guard table by tool, each tool with "
    "its passed episodes"
)
def guard_table(ctx: Ctx) -> None:
    for lines in _right(ctx):
        (table,) = [line for line in lines if line.startswith("what Kai does right, by tool: ")]
        assert re.search(r"fix_\w+ right in \d+ passed episodes?", table), table


@then("both hold the reference's count for each visit of the processes Kai takes part in")
def reference_counts(ctx: Ctx) -> None:
    for lines in _right(ctx):
        (line,) = [x for x in lines if x.startswith("Kai's visits of the processes, in the ")]
        assert re.search(r"the travel abroad's Telco visit passed \d+ of \d+", line), line
        assert "Airline" not in line


@then("the guard table counts no episode of a held-out task")
def guard_no_held_out(ctx: Ctx) -> None:
    plan, _ = _right(ctx)
    (table,) = [line for line in plan if line.startswith("what Kai does right, by tool: ")]
    counted = sum(int(n) for n in re.findall(r"right in (\d+) passed", table))
    log = ctx.logs[0][1]
    (survey,) = [s for s in ctx.payloads(1, SurveyRecorded) if s.agent == "kai"]
    # t8 is passed and held out.
    assert {v.task: v.outcome for v in survey.visits}["t8"] == "pass"
    passed = {v.episode for v in survey.visits if v.outcome == "pass" and v.task != "t8"}
    start = next(r for r in ctx.payloads(1, ScenariosRan) if r.purpose == "start")
    more = [p.plays for p in ctx.payloads(1, PlaysRecorded) if p.purpose == "start"]
    plays = (start.journeys, *(more[-1] if more else ()), *reference_of(log))
    passed |= {
        v.episode for play in plays for j in play for v in j.visits
        if v.outcome == "pass" and "kai" in v.agents
    }  # fmt: skip
    assert counted == len(passed)


@then(parsers.parse("the tracker's ask for loop 1's result holds the adoption's state \"{state}\""))
def tracker_state(ctx: Ctx, state: str) -> None:
    ask = next(a for a in ctx.asked("track_loop", 1) if a.record is not None)
    assert ask.figures["adoptions"] == [f"learning loop 1 (Kai): {state}"]
    assert ask.figures["state"] == state


def _written(ctx: Ctx) -> list[Any]:
    return [
        m.entry for m in ctx.payloads(1, MemoryWritten)
        if m.entry.bank == "precedents" and m.entry.entry.startswith("result-")
    ]  # fmt: skip


@then(parsers.parse('control wrote a precedent for loop 1\'s result that leads with "{state}"'))
def control_entry(ctx: Ctx, state: str) -> None:
    first = _written(ctx)[0]
    assert first.content.startswith(f"{state[:1].upper()}{state[1:]}.")
    assert first.about["loop"] == 1
    assert first.about["agent"] == "kai"


@then(
    parsers.parse('after the end check control wrote its next version, which leads with "{state}"')
)
def control_entry_again(ctx: Ctx, state: str) -> None:
    first, second = _written(ctx)
    assert second.entry == first.entry
    assert second.content.startswith(f"{state[:1].upper()}{state[1:]}.")
    log = [e.payload for e in ctx.logs[0][1]]
    check = next(i for i, p in enumerate(log) if isinstance(p, CheckPlayed))
    assert (
        log.index(next(p for p in log if isinstance(p, MemoryWritten) and p.entry == second))
        > check
    )
