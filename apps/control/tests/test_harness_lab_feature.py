"""Step definitions for features/harness_lab.feature (design note 159, steps 4 and 5: B159.81
to B159.84, B159.90 to B159.99). Offline: the synthetic world's loops under `harness.lab`,
its lab agent scripted, with every call of the executor recorded and a run stopped before a
named call and run again on the same store."""

import re
import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    AgentLoopFinished,
    ChangeSetRecorded,
    DiagnosisRecorded,
    ExperimentRunEnded,
    ExperimentRunStarted,
    MemoryWritten,
    MoveMade,
    PlanRecorded,
    ResultRecorded,
    ReviewRecorded,
    StrategyRevised,
    VisitsReplayed,
)
from habitat_core.harness_loop import GOALS, change_lines, strategy_of, strategy_problem
from habitat_core.harness_records import Move
from habitat_core.scenarios_report import render_scenarios, scenarios_report
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LoadedLab, load_layers, spec_file
from habitat_control.shell.lab_scenarios_synthetic import SyntheticMove

from . import test_harness_loop_feature as step3
from .fake_services import copy_reference, settings_for
from .harness_lab_support import MEET, play
from .test_harness_loop_feature import (
    HELD_OUT,
    Ctx,
    _names,  # pyright: ignore[reportPrivateUsage]
    _strings,  # pyright: ignore[reportPrivateUsage]
)

scenarios("harness_lab.feature")

FIXED = "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
TEXTS = {
    "@nothing": "nothing is left to try",
    "@why": "Why does Kai hand a customer to a person while the request could be resolved?",
    "@command": "$(rm -rf /); DROP TABLE harness.records",
    "@revised": (
        "Take the diagnosis with the most failed learning cases first.\\n\\n## diagnostic\\n\\n"
        "Name one class at a time and say what would show it wrong."
    ).replace("\\n", "\n"),
    "@gate": "Lower the gate's alpha so that more change sets are adopted.",
}
STOPS: dict[str, tuple[str, str]] = {
    "the choice of move 3": ("choose", "m3"), "the plan's ask": ("plan_change", ""),
    "the change set's ask": ("implement_change", ""),
    "the trial's replay": ("replay_visits", "trial-"),
    "the held-out replay": ("replay_visits", "held-out-"),
    "the run after": ("processes", "processes-after-"), "the loop's track": ("track_loop", ""),
    "the bank's write": ("remember", "experiment-run-"),
}  # fmt: skip


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _moves(ctx: Ctx, n: int) -> list[Move]:
    return [m.move for m in ctx.payloads(n, MoveMade)]


def _said(moves: list[Move]) -> str:
    return ", ".join(f"{m.tool}{'!' if m.refused else ''}" for m in moves)


def _asks(ctx: Ctx, n: int) -> list[Any]:
    return ctx.asked("choose", n)


def _ask_for(ctx: Ctx, n: int, move: int) -> Any:
    return next(a for a in _asks(ctx, n) if a.move == move)


def _run(ctx: Ctx, kind: type[Any], number: int) -> tuple[int, Any]:
    return next(
        (n, p)
        for n in range(1, len(ctx.logs) + 1)
        for p in ctx.payloads(n, kind)
        if p.experiment_run == number
    )


# --- The spec and the scripts --------------------------------------------------------------------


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


@then(parsers.parse('loop {n:d} records that the chain stops because "{why}"'))
def chain_stops(ctx: Ctx, n: int, why: str) -> None:
    step3.chain_stops(ctx, n, why)


@then(parsers.parse("loop {n:d} ends at once because the chain stopped"))
def ends_at_once(ctx: Ctx, n: int) -> None:
    step3.ends_at_once(ctx, n)


@given(
    parsers.parse(
        "a lab agent's spec for {agents} with {loops:d} loops an experiment run and {runs:d} "
        "experiment runs"
    )
)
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


@given(parsers.parse("the lab agent's spec allows {moves:d} moves a loop"))
def lab_moves(ctx: Ctx, moves: int) -> None:
    ctx.harness["lab"]["moves"] = moves


def _value(text: str) -> Any:
    if text in TEXTS:
        return TEXTS[text]
    return int(text) if text.isdigit() else text


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    moves: list[SyntheticMove] = []
    for item in script.split(";"):
        name, *arguments = item.split()
        moves.append(
            SyntheticMove(
                move=name,
                arguments={k: _value(v) for k, v in (a.split("=", 1) for a in arguments)},
                reason=f"the script's {name}",
            )
        )
    ctx.script(lab={**ctx.world.harness.lab, loop: tuple(moves)})


@given(parsers.parse("the lab agent fails at choice {choice:d} of loop {loop:d}"))
def lab_fails(ctx: Ctx, choice: int, loop: int) -> None:
    ctx.script(lab_errors={(loop, choice - 1): "the model's answer held no move"})


PROPOSALS = (
    "plan: diagnoses names no diagnosis of this experiment (one, in this step)",
    "run_loop: change_set names no change set that passed its checks in this experiment",
)


@given(
    parsers.parse(
        "the lab agent's run for choice {choice:d} of loop {loop:d} had {count:d} proposals refused"
    )
)
def lab_refused(ctx: Ctx, choice: int, loop: int, count: int) -> None:
    ctx.script(lab_refused={(loop, choice - 1): PROPOSALS[:count]})


@then(
    parsers.parse(
        "loop {n:d}'s {tool} move holds the {count:d} refused proposals, in order, and no "
        "other move holds one"
    )
)
def holds_proposals(ctx: Ctx, n: int, tool: str, count: int) -> None:
    """B160.71: on the move the choice recorded; the moves are numbered as without them."""
    moves = _moves(ctx, n)
    (found,) = [m for m in moves if m.refused_proposals]
    assert found.tool == tool
    assert found.refused_proposals == PROPOSALS[:count]
    assert [m.number for m in moves] == list(range(1, len(moves) + 1))


@then("a move with no refused proposal is recorded without the field, as before")
def no_field(ctx: Ctx) -> None:
    moves = _moves(ctx, 1)
    without = [m for m in moves if not m.refused_proposals]
    assert without
    for move in without:
        assert "refused_proposals" not in move.model_dump(mode="json")
    held = next(m for m in moves if m.refused_proposals)
    assert held.model_dump(mode="json")["refused_proposals"] == list(PROPOSALS)
    # An older log's move, which has no such field, reads as it did.
    older = {k: v for k, v in held.model_dump(mode="json").items() if k != "refused_proposals"}
    assert type(held).model_validate(older).refused_proposals == ()


@given(parsers.parse("the lab agent fails at every choice of loop {loop:d}"))
def lab_fails_all(ctx: Ctx, loop: int) -> None:
    ctx.script(errors={("lab", loop): "the model's answer held no move"})


@given(parsers.parse("the lab agent is not admitted in loop {loop:d}"))
def lab_not_admitted(ctx: Ctx, loop: int) -> None:
    ctx.script(errors={("lab", loop): "not admitted: the run's budget is spent"})


@given(parsers.parse('the diagnostic agent reviews Kai\'s diagnosis as "{verdict}"'))
def reviews(ctx: Ctx, verdict: str) -> None:
    ctx.script(reviews={"kai": verdict})


@given(parsers.parse("the run is stopped once before {where}"))
def stopped(ctx: Ctx, where: str) -> None:
    ctx.stop.append(STOPS[where])


# --- The demo's specs (B159.80) ------------------------------------------------------------------

FIXED_SPEC = "harness-commerce-workstation-1"
LAB_SPEC = "harness-commerce-lab-workstation-1"


@when("the demo's harness experiments are loaded")
def demo_loaded(ctx: Ctx) -> None:
    settings = settings_for(ctx.root, ctx.tmp / "runs")
    for name in (FIXED_SPEC, LAB_SPEC):
        found = load_layers(
            spec_file(ctx.root, "constitution", name), name,
            models=settings.workspace.models, profile="workstation_fast",
        )  # fmt: skip
        assert isinstance(found, LoadedLab), found
        ctx.demo[name] = found


@then(parsers.parse('"{name}" names no lab agent'))
def no_lab(ctx: Ctx, name: str) -> None:
    harness = ctx.demo[name].spec.harness
    assert harness is not None
    assert harness.lab is None
    assert ctx.demo[name].strategy == ""


@then(
    parsers.parse(
        '"{name}" names a lab agent with {loops:d} loops an experiment run, {runs:d} experiment '
        "run and {moves:d} moves a loop"
    )
)
def names_lab(ctx: Ctx, name: str, loops: int, runs: int, moves: int) -> None:
    spec = ctx.demo[name].spec
    assert spec.harness is not None
    lab = spec.harness.lab
    assert lab is not None
    assert (lab.max_loops, lab.max_experiment_runs, lab.moves) == (loops, runs, moves)
    assert lab.caps.iterations == 6
    assert len(spec.seeds) == loops * runs


@then("the two differ in nothing else")
def nothing_else(ctx: Ctx) -> None:
    fixed = ctx.demo[FIXED_SPEC].spec.model_dump(mode="json")
    lab = ctx.demo[LAB_SPEC].spec.model_dump(mode="json")
    assert "lab" not in fixed["harness"]
    del lab["harness"]["lab"]
    assert lab == fixed


@then("the lab agent's experiment is loaded with version 1 of the workspace's strategy")
def demo_strategy(ctx: Ctx) -> None:
    written = (ctx.root / "constitution" / "harness" / "strategy.md").read_text(encoding="utf-8")
    assert ctx.demo[LAB_SPEC].strategy == written
    assert strategy_problem(written) is None
    found = strategy_of(written, 1)
    assert "fixed order" in found.lab
    assert "with like" in found.lab
    assert all((found.diagnostic, found.performance, found.tracker))


# --- Runs ----------------------------------------------------------------------------------------


@when(parsers.parse("the experiment plays {count:d} loop"))
@when(parsers.parse("the experiment plays {count:d} loops"))
def plays(ctx: Ctx, count: int) -> None:
    play(ctx, count)


@when("the experiment plays its loops")
def plays_all(ctx: Ctx) -> None:
    play(ctx)


@when(parsers.parse("the experiment plays {count:d} loop, each run again"))
def plays_again(ctx: Ctx, count: int) -> None:
    play(ctx, count, again=True)
    assert not ctx.stop, "the run was never stopped where the scenario said"


# --- A move is asked for, checked, made and recorded ---------------------------------------------


@then(parsers.parse('loop {n:d}\'s moves are "{moves}"'))
def moves_are(ctx: Ctx, n: int, moves: str) -> None:
    assert _said(_moves(ctx, n)) == moves


@then(parsers.parse('loop {n:d}\'s moves start "{moves}"'))
def moves_start(ctx: Ctx, n: int, moves: str) -> None:
    assert _said(_moves(ctx, n)).startswith(moves), _said(_moves(ctx, n))


@then(parsers.parse("the lab agent was asked {count:d} times in loop {n:d}"))
@then(parsers.parse("the lab agent was asked {count:d} time in loop {n:d}"))
def asked_times(ctx: Ctx, count: int, n: int) -> None:
    assert len(_asks(ctx, n)) == count, [a.move for a in _asks(ctx, n)]


@then(
    parsers.parse(
        "every move the lab agent chose in loop {n:d} holds its reason, its arguments and what "
        "choosing took"
    )
)
def chosen_hold(ctx: Ctx, n: int) -> None:
    chosen = [m for m in _moves(ctx, n) if m.tool not in ("index", "track")]
    assert len(chosen) == 6
    for move in chosen:
        assert move.reason == "synthetic: the fixed order's next move"
        assert move.chosen_tokens == 10_000
        assert move.chosen_seconds is not None
    by = {m.tool: m for m in chosen}
    assert by["observe"].arguments == {"agents": ctx.harness["agents"], "plays": 1}
    (planned,) = ctx.payloads(n, PlanRecorded)
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    assert by["plan"].arguments == {"diagnoses": [planned.answers[0]]}
    assert by["implement"].arguments == {"plan": planned.record}
    assert by["run_loop"].arguments == {"change_set": changed.record}


@then(parsers.parse("loop {n:d}'s index and track moves hold no choice"))
def control_moves(ctx: Ctx, n: int) -> None:
    own = [m for m in _moves(ctx, n) if m.tool in ("index", "track")]
    assert len(own) == 4
    for move in own:
        assert move.chosen_tokens is None
        assert move.chosen_seconds is None
        assert move.fallback is None


@then(parsers.parse("every move of loop {n:d} is of experiment run {run:d}"))
def of_run(ctx: Ctx, n: int, run: int) -> None:
    made = ctx.payloads(n, MoveMade)
    assert made
    assert {m.experiment_run for m in made} == {run}


@then(
    parsers.parse(
        "loop {n:d}'s ask for move {move:d} holds the goals, version {version:d} of the "
        'strategy and the legal moves "{legal}"'
    )
)
def first_ask(ctx: Ctx, n: int, move: int, version: int, legal: str) -> None:
    ask = _ask_for(ctx, n, move)
    assert ask.goals == GOALS
    assert ask.strategy_version == version
    assert ask.strategy.startswith("Start from the fixed order")
    assert ", ".join(item.move for item in ask.legal) == legal
    assert ask.position[0] == "experiment run 1 of 2"


@then(parsers.parse('loop {n:d}\'s move {move:d} was refused saying "{why}"'))
def refused(ctx: Ctx, n: int, move: int, why: str) -> None:
    found = _moves(ctx, n)[move - 1]
    assert found.number == move
    assert found.refused is not None
    assert why in found.refused, found.refused
    assert found.reason
    assert found.skipped


@then(
    parsers.parse(
        'loop {n:d}\'s ask for move {move:d} says the move before was refused because "{why}"'
    )
)
def ask_refused(ctx: Ctx, n: int, move: int, why: str) -> None:
    assert why in _ask_for(ctx, n, move).refused
    assert _ask_for(ctx, n, move - 1).refused == ""


@then(parsers.parse("no executor call was made for loop {n:d}'s move {move:d}"))
def nothing_made(ctx: Ctx, n: int, move: int) -> None:
    names = [name for name, _, _ in ctx.calls]
    first = names.index("choose")
    assert names[first + 1] == "choose"
    assert not ctx.asked("replay_visits", n) or names.index("replay_visits") > first + 1
    assert _moves(ctx, n)[move - 1].seconds == 0


@then(parsers.parse('loop {n:d}\'s move {move:d} holds the argument move "{name}"'))
def unknown_name(ctx: Ctx, n: int, move: int, name: str) -> None:
    assert _moves(ctx, n)[move - 1].arguments == {"move": name, "target": "production"}


@then(parsers.parse('loop {n:d}\'s finding says "{said}"'))
def finding(ctx: Ctx, n: int, said: str) -> None:
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert said in ended.finding, ended.finding


@then(
    parsers.parse(
        "loop {n:d}'s {tool} move says it was made in the lab agent's place, with the error"
    )
)
def fallback(ctx: Ctx, n: int, tool: str) -> None:
    move = next(m for m in _moves(ctx, n) if m.tool == tool)
    assert move.fallback == "the model's answer held no move"
    assert "made in the lab agent's place" in move.reason
    others = [m for m in _moves(ctx, n) if m.tool != tool]
    assert all(m.fallback is None for m in others)


@then(parsers.parse('loop {n:d}\'s result is "{verdict}"'))
def result_is(ctx: Ctx, n: int, verdict: str) -> None:
    assert ctx.result(n).result.verdict == verdict


@then(parsers.parse("loop {n:d} has a result"))
def has_result(ctx: Ctx, n: int) -> None:
    assert ctx.result(n).loop == n


# --- The ceilings --------------------------------------------------------------------------------


@then(
    parsers.parse(
        "experiment run {run:d} started in loop {first:d} and ended in loop {last:d} because "
        '"{why}"'
    )
)
def run_bounds(ctx: Ctx, run: int, first: int, last: int, why: str) -> None:
    loops = range(1, len(ctx.logs) + 1)
    started = [
        (n, p) for n in loops for p in ctx.payloads(n, ExperimentRunStarted)
        if p.experiment_run == run
    ]  # fmt: skip
    ended = [
        (n, p) for n in loops for p in ctx.payloads(n, ExperimentRunEnded)
        if p.experiment_run == run
    ]  # fmt: skip
    assert [n for n, _ in started] == [first]
    assert [n for n, _ in ended] == [last]
    assert why in ended[0][1].reason, ended[0][1].reason
    assert started[0][1].of == ctx.harness["lab"]["max_experiment_runs"]


# --- What the lab agent reads --------------------------------------------------------------------


@then("no ask of the lab agent or of a review holds a held-out task")
def no_held_out(ctx: Ctx) -> None:
    asks = [(name, ask) for name, _, ask in ctx.calls if name in ("choose", "review")]
    assert {name for name, _ in asks} == {"choose", "review"}
    named = re.compile(r"\bt[2468]\b|SYN(?:t[2468]|1|4|9|12)X")
    for name, ask in asks:
        for path, text in _strings(ask):
            assert text not in HELD_OUT, (name, path, text)
            assert not named.search(text), (name, path, text)
    held = {t.task for n in (1, 2) for r in ctx.payloads(n, VisitsReplayed)
            if r.purpose == "held_out" for t in r.targets}  # fmt: skip
    assert held
    assert held <= HELD_OUT


@then("the lab agent's asks say how many held-out tasks were measured on")
def held_out_count(ctx: Ctx) -> None:
    assert "no held-out task measured on so far" in _asks(ctx, 1)[0].position
    assert any("held-out tasks measured on so far" in line for line in _asks(ctx, 2)[0].position)


@then(parsers.parse("no review was asked for in loop {n:d}"))
def no_review(ctx: Ctx, n: int) -> None:
    assert not ctx.asked("review", n)
    assert not ctx.payloads(n, ReviewRecorded)


# --- The moves' arguments ------------------------------------------------------------------------


@then(parsers.parse("loop {n:d}'s diagnostic agent was asked the lab agent's question"))
def question(ctx: Ctx, n: int) -> None:
    (ask,) = ctx.asked("diagnose_loop", n)
    assert ask.question.startswith(TEXTS["@why"])
    assert ask.move == 3


@then(parsers.parse("loop {n:d}'s trial played each task {plays:d} time a side"))
def trial_plays(ctx: Ctx, n: int, plays: int) -> None:
    (trial,) = [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "trial"]
    assert {len(arm) for arm in trial.changed} == {plays}
    assert {len(arm) for arm in trial.unchanged} == {plays}


@then(
    parsers.parse(
        "loop {n:d}'s observe played Kai's surveyed learning tasks {plays:d} times and no "
        "held-out task"
    )
)
def observed_again(ctx: Ctx, n: int, plays: int) -> None:
    surveys = [(name, ask) for name, run, ask in ctx.calls
               if name == "survey" and run == ctx.logs[n - 1][0]]  # fmt: skip
    assert [ask for _, ask in surveys] == ["kai"] * plays
    move = _moves(ctx, n)[0]
    assert move.episodes > 0
    assert move.episodes % plays == 0
    assert "Kai passed" in move.text


@pytest.fixture(autouse=True)
def _no_meeting() -> Iterator[None]:
    yield
    MEET.clear()


@given(parsers.parse("an observe's surveys each wait until {count:d} are in flight"))
def surveys_meet(ctx: Ctx, count: int) -> None:
    del ctx
    MEET["observe"] = threading.Barrier(count, timeout=3)


@then(
    parsers.parse(
        "loop {n:d}'s observe says what Kai and Dev passed, in the order the spec names them"
    )
)
def observed_at_once(ctx: Ctx, n: int) -> None:
    move = _moves(ctx, n)[0]
    assert move.error is None, move.error
    said = move.text.split("; ")
    agents = list(ctx.harness["agents"])
    assert [line.split()[0].lower() for line in said] == agents
    assert set(agents) == {"kai", "dev"}
    assert not MEET["observe"].broken


@then(parsers.parse('loop {n:d} records a review of Kai\'s diagnosis with the verdict "{verdict}"'))
def review_recorded(ctx: Ctx, n: int, verdict: str) -> None:
    (review,) = ctx.payloads(n, ReviewRecorded)
    kai = next(d for d in ctx.payloads(n, DiagnosisRecorded) if d.diagnosis.agent == "kai")
    assert review.review.of == kai.record
    assert review.review.kind == "diagnosis"
    assert review.review.verdict == verdict
    assert review.answers == (kai.record,)
    move = next(m for m in _moves(ctx, n) if m.tool == "review")
    assert move.record == review.record
    assert move.tokens == 10_000


@then(
    "the review's ask held the diagnosis as recorded and the experiment's other diagnoses by "
    "their records"
)
def review_ask(ctx: Ctx) -> None:
    (ask,) = ctx.asked("review")
    diagnoses = ctx.payloads(1, DiagnosisRecorded)
    kai = next(d for d in diagnoses if d.diagnosis.agent == "kai")
    assert ask.record == kai.record
    assert ask.kind == "diagnosis"
    assert ask.content == kai.diagnosis.model_dump(mode="json")
    assert ask.others == tuple(
        f"{d.record}: {d.diagnosis.failure_class}" for d in diagnoses if d.record != kai.record
    )
    assert ask.strategy


@then(
    parsers.parse(
        "loop {n:d}'s performance agent was asked for a change set with no plan and the lines "
        "of loop {earlier:d}'s adopted change set"
    )
)
def from_diagnosis(ctx: Ctx, n: int, earlier: int) -> None:
    (ask,) = ctx.asked("implement_change", n)
    (adopted,) = ctx.payloads(earlier, ChangeSetRecorded)
    assert ask.plan is None
    assert ask.plan_record is None
    assert ask.like == change_lines(adopted.change_set.changes)
    assert ask.like
    (changed,) = ctx.payloads(n, ChangeSetRecorded)
    assert changed.change_set.plan is None
    assert changed.change_set.agent == "dev"
    move = next(m for m in _moves(ctx, n) if m.tool == "implement")
    assert move.arguments["like"] == adopted.record


@then(parsers.parse("loop {n:d} asked for no plan and played no trial"))
def no_plan_no_trial(ctx: Ctx, n: int) -> None:
    assert not ctx.asked("plan_change", n)
    assert not ctx.payloads(n, PlanRecorded)
    assert not ctx.replays("trial-", n)


@then(parsers.parse("loop {n:d}'s implement was asked for the plan loop {earlier:d} adopted"))
def continued(ctx: Ctx, n: int, earlier: int) -> None:
    (planned,) = ctx.payloads(earlier, PlanRecorded)
    (ask,) = ctx.asked("implement_change", n)
    assert ask.plan_record == planned.record
    moves = _moves(ctx, n)
    assert moves[0].arguments == {"plan": planned.record, "loops": 1}
    for move in moves[1:3]:
        assert move.arguments["continued"] is True
        assert move.chosen_tokens is None
        assert "continue_plan" in move.reason


# --- Experiment runs, the strategy, the bank -----------------------------------------------------


@then(
    parsers.parse(
        "experiment run {run:d}'s end holds strategy version {version:d}, {loops:d} loop, a "
        "gain of {points:d} points and its rate in words"
    )
)
def run_figures(ctx: Ctx, run: int, version: int, loops: int, points: int) -> None:
    _, ended = _run(ctx, ExperimentRunEnded, run)
    assert ended.strategy == version
    assert ended.loops == loops
    assert ended.gain_points == points
    assert ended.tokens > 0
    assert ended.rate.startswith("verified gain")
    assert "hit rate 1 of 1 loops" in ended.rate


@then(parsers.parse("loop {n:d}'s index was asked for experiment run {run:d}"))
def index_run(ctx: Ctx, n: int, run: int) -> None:
    asked = ctx.asked("index_loop", n)
    assert asked
    assert set(asked) == {(n, run)}


@then(parsers.parse("loop {n:d}'s report leads with the rate and names the experiment run's end"))
def report(ctx: Ctx, n: int) -> None:
    text = render_scenarios(scenarios_report(ctx.logs[n - 1][1]))
    assert text.startswith("Rate so far: verified gain")
    moves = _moves(ctx, n)
    assert sum(m.chosen_seconds or 0 for m in moves) >= 0
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert "Minutes by stage: observe" in ended.finding


@then(parsers.parse("experiment run {run:d} starts on version 1 of the strategy, the workspace's"))
def workspace_strategy(ctx: Ctx, run: int) -> None:
    _, started = _run(ctx, ExperimentRunStarted, run)
    written = (ctx.root / "constitution" / "harness" / "strategy.md").read_text(encoding="utf-8")
    assert started.strategy == strategy_of(written, 1)
    assert started.strategy.diagnostic
    assert started.strategy.performance
    assert started.strategy.tracker


@then("the diagnostic, the performance and the tracker agent were each asked with their part of it")
def parts(ctx: Ctx) -> None:
    _, started = _run(ctx, ExperimentRunStarted, 1)
    strategy = started.strategy
    assert [a.strategy for a in ctx.asked("diagnose_loop")] == [strategy.diagnostic]
    assert [a.of.strategy if hasattr(a, "of") else a.strategy
            for a in ctx.asked("plan_change")] == [strategy.performance]  # fmt: skip
    assert [a.of.strategy for a in ctx.asked("implement_change")] == [strategy.performance]
    assert {a.strategy for a in ctx.asked("track_loop")} == {strategy.tracker}
    assert all(a.strategy == strategy.lab for a in ctx.asked("choose"))


@then(parsers.parse("loop {n:d} records version {version:d} of the strategy"))
def revised(ctx: Ctx, n: int, version: int) -> None:
    (found,) = ctx.payloads(n, StrategyRevised)
    assert found.strategy == strategy_of(TEXTS["@revised"], version)
    assert found.experiment_run == 2


@then(parsers.parse("control wrote the strategy to the lab agent's bank as version {version:d}"))
def strategy_written(ctx: Ctx, version: int) -> None:
    (ask,) = [a for a in ctx.asked("remember") if a.entry == "strategy"]
    assert ask.bank == "lab_agent"
    assert ask.about["version"] == version
    assert "Take the diagnosis with the most failed learning cases first." in ask.content
    written = [m.entry for m in ctx.payloads(2, MemoryWritten) if m.entry.entry == "strategy"]
    assert [(e.bank, e.version) for e in written] == [("lab_agent", version)]


@then(parsers.parse("loop {n:d}'s ask for move {move:d} holds version {version:d} of the strategy"))
def ask_version(ctx: Ctx, n: int, move: int, version: int) -> None:
    ask = _ask_for(ctx, n, move)
    assert ask.strategy_version == version
    assert ask.strategy == strategy_of(TEXTS["@revised"], version).lab
    assert _ask_for(ctx, n, 1).strategy_version == version - 1


@then(parsers.parse("loop {n:d}'s diagnostic agent was asked with the revised part"))
def revised_part(ctx: Ctx, n: int) -> None:
    (ask,) = ctx.asked("diagnose_loop", n)
    assert ask.strategy == "Name one class at a time and say what would show it wrong."


@then(
    parsers.parse(
        'experiment run {run:d}\'s end holds strategy version {version:d} and says "{said}"'
    )
)
def strategies(ctx: Ctx, run: int, version: int, said: str) -> None:
    n, ended = _run(ctx, ExperimentRunEnded, run)
    assert ended.strategy == version
    assert said in ended.strategies, ended.strategies
    text = render_scenarios(scenarios_report(ctx.logs[n - 1][1]))
    assert said in text


@then("no strategy was revised")
def not_revised(ctx: Ctx) -> None:
    assert not [p for n in (1, 2) for p in ctx.payloads(n, StrategyRevised)]
    assert not [a for a in ctx.asked("remember") if a.entry == "strategy"]
    assert {e.strategy for n in (1, 2) for e in ctx.payloads(n, ExperimentRunEnded)} == {1}


@then(
    parsers.parse(
        "control wrote experiment run {run:d}'s entry to the lab agent's bank with its figures "
        "and its moves"
    )
)
def run_entry(ctx: Ctx, run: int) -> None:
    n, ended = _run(ctx, ExperimentRunEnded, run)
    asks = [a for a in ctx.asked("remember") if a.entry.startswith("experiment-run-")
            and a.about["experiment_run"] == run]  # fmt: skip
    assert len(asks) == 1
    (ask,) = asks
    assert ask.bank == "lab_agent"
    assert ask.entry == f"experiment-run-{ended.experiment}-{run}"
    assert f"{ended.gain_points:g} points" in ask.content
    assert f"strategy v{ended.strategy}" in ask.content
    for tool in ("observe", "diagnose", "run_loop"):
        assert f"loop {n} {tool} " in ask.content
    written = [m for m in ctx.payloads(n, MemoryWritten) if m.entry.entry == ask.entry]
    assert len(written) == 1


@then(
    parsers.parse(
        "the tracker agent was asked once for what experiment run {run:d} showed, with no agent "
        "and no diagnosis"
    )
)
def run_tracked(ctx: Ctx, run: int) -> None:
    asks = [a for a in ctx.asked("track_loop") if a.diagnosis is None]
    assert len([a for a in asks if a.experiment_run == run]) == 1
    ask = next(a for a in asks if a.experiment_run == run)
    assert ask.agent == ""
    assert ask.record is None
    assert "experiment_run_ended" in ask.figures


@then(
    parsers.parse(
        "loop {n:d}'s ask for move {move:d} holds the bank's entries of experiment run {run:d}"
    )
)
def bank(ctx: Ctx, n: int, move: int, run: int) -> None:
    ask = _ask_for(ctx, n, move)
    assert len(ask.bank) == 2
    assert ask.bank[0].startswith(f"experiment-run-{ask.experiment}-{run} v1: Experiment run")
    assert ask.bank[1].startswith(f"experiment-run-{run}-showed v1: ")
    assert _ask_for(ctx, 1, 1).bank == ()


# --- A loop run again ----------------------------------------------------------------------------


@then(parsers.parse("loop {n:d} numbers its moves 1 to {last:d} and records each record once"))
def once(ctx: Ctx, n: int, last: int) -> None:
    assert [m.number for m in _moves(ctx, n)] == list(range(1, last + 1))
    for kind in (DiagnosisRecorded, PlanRecorded, ChangeSetRecorded, ResultRecorded):
        records = Counter(p.record for p in ctx.payloads(n, kind))
        assert records
        assert set(records.values()) == {1}, kind
    assert len(ctx.payloads(n, ResultRecorded)) == 1
    assert len(ctx.payloads(n, AgentLoopFinished)) == 1
    assert len(ctx.payloads(n, ExperimentRunStarted)) == 1


@then("the performance agent was asked for one plan and one change set")
def asked_once(ctx: Ctx) -> None:
    assert len(ctx.asked("plan_change")) == 1
    assert len(ctx.asked("implement_change")) == 1
    assert len(ctx.asked("diagnose_loop")) == 1


@then(
    parsers.parse("the lab agent was asked {count:d} times in loop {n:d}, twice for move {move:d}")
)
def asked_twice(ctx: Ctx, count: int, n: int, move: int) -> None:
    asked = Counter(a.move for a in _asks(ctx, n))
    assert sum(asked.values()) == count
    assert asked[move] == 2
    assert {v for k, v in asked.items() if k != move} == {1}
