"""Step definitions for features/harness_lab.feature (design note 159, steps 4 and 5: the
rules of the lab agent's moves and its strategy)."""

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.harness_clock import LoopClock, Tick, loop_clock
from habitat_core.harness_loop import (
    DEFAULT_STRATEGY,
    ChangeSetInHand,
    DiagnosisInHand,
    LoopState,
    PlanInHand,
    StrategyComparison,
    fixed_next,
    learning_rate,
    legal_moves,
    move_arguments,
    move_problem,
    runs_needed,
    short,
    stage_words,
    strategy_comparison,
    strategy_of,
    strategy_problem,
)
from habitat_core.harness_records import Move, Strategy
from habitat_core.lab import LabSpec, load_lab_spec

scenarios("../features/harness_lab.feature")

AGENTS = ("dev", "kai")
T0 = datetime(2026, 12, 11, tzinfo=UTC)


def rid(label: str) -> str:
    """A record id for a label of the feature."""
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    state: LoopState = field(default_factory=lambda: LoopState(agents=AGENTS))
    labels: list[str] = field(default_factory=list[str])
    move: str = ""
    arguments: dict[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    problem: str | None = None
    strategy: Strategy | None = None
    moves: list[Move] = field(default_factory=list[Move])
    clock: LoopClock | None = None
    rates: dict[int, list[float]] = field(default_factory=dict[int, list[float]])
    compared: StrategyComparison | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _spec(**lab: Any) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "layers",
        "subject": "scenarios",
        "chain": True,
        "lab_runner": "claude-code",
        "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "harness": {"agents": list(AGENTS), "lab": lab},
    }


# --- B159.80 -------------------------------------------------------------------------------------


@given(parsers.parse("a harness spec with a lab agent whose {name} is {value:d}"))
def spec_field(ctx: Ctx, name: str, value: int) -> None:
    ctx.spec = _spec(**{name: value})


@given(
    parsers.parse(
        "a harness spec with a lab agent of {loops:d} loops and {runs:d} experiment runs that "
        "writes {seeds} seeds"
    )
)
def spec_seeds(ctx: Ctx, loops: int, runs: int, seeds: str) -> None:
    ctx.spec = _spec(max_loops=loops, max_experiment_runs=runs)
    if seeds != "no":
        ctx.spec["seeds"] = list(range(int(seeds)))


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "harness.yaml")


@then(parsers.parse('it is refused, naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(name in problem.path for problem in ctx.loaded), ctx.loaded


@then(
    parsers.parse(
        "it loads with {seeds:d} seeds, {moves:d} moves a loop and a lab agent capped at "
        "{iterations:d} iterations"
    )
)
def loads(ctx: Ctx, seeds: int, moves: int, iterations: int) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.seeds == tuple(range(seeds))
    lab = ctx.loaded.harness.lab  # type: ignore[union-attr]
    assert lab is not None
    assert (lab.moves, lab.caps.iterations) == (moves, iterations)
    assert (lab.max_loops, lab.max_experiment_runs) == (2, 3)


@then("a harness spec without a lab agent is recorded without the field")
def unset(ctx: Ctx) -> None:
    data = _spec()
    del data["harness"]["lab"]
    data["seeds"] = [0, 1, 2]
    found = load_lab_spec(data, "harness.yaml")
    assert isinstance(found, LabSpec), found
    assert "lab" not in found.model_dump(mode="json")["harness"]
    # And without `harness.lab` a spec still writes its seeds.
    del data["seeds"]
    assert isinstance(load_lab_spec(data, "harness.yaml"), tuple)


# --- A loop's state ------------------------------------------------------------------------------

WHOLE = (
    'a loop\'s state with a survey, a candidate diagnosis "d1cand", a diagnosis "d2small" that '
    'selects 3 held-out cases, a supported plan "p1plan" of "d1cand", a change set "c1ok" of it '
    'whose trial did not favour it and an adopted change set "c0adopted" of an earlier loop'
)


@given(WHOLE)
def whole(ctx: Ctx) -> None:
    ctx.labels = ["d1cand", "d2small", "p1plan", "c1ok", "c0adopted"]
    ctx.state = LoopState(
        agents=AGENTS, surveyed=True, first_move=False, moves_used=5,
        diagnoses=(
            DiagnosisInHand(
                record=rid("d1cand"), statement="transfers too early", agent="kai",
                candidate=True, plan=rid("p1plan"),
            ),
            DiagnosisInHand(
                record=rid("d2small"), statement="a small class", agent="kai",
                why_not="selects 3 held-out cases",
            ),
        ),
        plans=(PlanInHand(record=rid("p1plan"), diagnosis=rid("d1cand"), implemented=True),),
        change_sets=(
            ChangeSetInHand(
                record=rid("c1ok"), diagnosis=rid("d1cand"), plan=rid("p1plan"),
                trial="not_favoured",
            ),
            ChangeSetInHand(
                record=rid("c0adopted"), diagnosis=rid("d0"), here=False, adopted=True
            ),
        ),
    )  # fmt: skip


@given(
    parsers.parse(
        'a loop\'s state with a survey and a candidate diagnosis "{label}" reviewed "{verdict}"'
    )
)
def reviewed(ctx: Ctx, label: str, verdict: str) -> None:
    ctx.labels = [label]
    ctx.state = LoopState(
        agents=AGENTS, surveyed=True,
        diagnoses=(
            DiagnosisInHand(record=rid(label), candidate=True, reviewed=verdict),  # type: ignore[arg-type]
        ),
    )  # fmt: skip


@given(
    parsers.parse('a loop\'s state with a survey and a plan "{label}" whose diagnosis was tried')
)
def plan_tried(ctx: Ctx, label: str) -> None:
    ctx.labels = [label]
    ctx.state = LoopState(
        agents=AGENTS, surveyed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), why_not="tried in learning loop 1"),),
        plans=(PlanInHand(record=rid(label), diagnosis=rid("d"), tried=True),),
    )  # fmt: skip


@given("a loop's state with nothing in hand")
def nothing(ctx: Ctx) -> None:
    ctx.state = LoopState(agents=AGENTS)


@given(
    parsers.parse(
        'a loop\'s state with a survey and a change set "{label}" written in this loop with no '
        "trial"
    )
)
def untried(ctx: Ctx, label: str) -> None:
    ctx.labels = [label]
    ctx.state = LoopState(
        agents=AGENTS, surveyed=True, trial_plays=2,
        change_sets=(ChangeSetInHand(record=rid(label), diagnosis=rid("d")),),
    )  # fmt: skip


@given(parsers.parse("a loop's state at the first move of experiment run {run:d}"))
def first_move(ctx: Ctx, run: int) -> None:
    ctx.state = LoopState(agents=AGENTS, experiment_run=run, first_move=True, surveyed=True)


def _arguments(ctx: Ctx, text: str) -> dict[str, JsonValue]:
    """`name=value, name=value`; a value that is a label of the feature is given as the short
    id a lab agent reads in its ask."""
    found: dict[str, JsonValue] = {}
    for item in text.split(", "):
        name, _, value = item.partition("=")
        if value in ctx.labels:
            found[name] = short(rid(value))
        elif value.isdigit():
            found[name] = int(value)
        else:
            found[name] = value
    return found


@when(parsers.parse("the lab agent chooses {move} with {arguments}"))
def chooses(ctx: Ctx, move: str, arguments: str) -> None:
    ctx.move, ctx.arguments = move, _arguments(ctx, arguments)
    ctx.problem = move_problem(move, ctx.arguments, ctx.state)


@then(parsers.parse('the move is refused because "{why}"'))
def move_refused(ctx: Ctx, why: str) -> None:
    assert ctx.problem is not None
    assert why in ctx.problem, ctx.problem
    assert move_arguments(ctx.move, ctx.arguments, ctx.state) == {}


@then("the move is legal")
def move_legal(ctx: Ctx) -> None:
    assert ctx.problem is None, ctx.problem


@then("the move is legal, its change set the whole record id and its plays the spec's 2")
def trial_resolved(ctx: Ctx) -> None:
    assert ctx.problem is None, ctx.problem
    assert move_arguments(ctx.move, ctx.arguments, ctx.state) == {
        "change_set": rid(ctx.labels[0]), "plays": 2,
    }  # fmt: skip


@then("the move is legal, its change set the whole record id")
def run_loop_resolved(ctx: Ctx) -> None:
    assert ctx.problem is None, ctx.problem
    assert move_arguments(ctx.move, ctx.arguments, ctx.state) == {"change_set": rid(ctx.labels[0])}


def _legal(ctx: Ctx) -> list[str]:
    return [m.move for m in legal_moves(ctx.state)]


@then(parsers.parse("the legal moves are {moves}"))
def legal_are(ctx: Ctx, moves: str) -> None:
    assert _legal(ctx) == moves.split(", ")


@then(parsers.parse("the legal moves hold {move}"))
def legal_hold(ctx: Ctx, move: str) -> None:
    assert move in _legal(ctx)


@then(parsers.parse("the legal moves do not hold {move}"))
def legal_lack(ctx: Ctx, move: str) -> None:
    assert move not in _legal(ctx)


@then('the legal move implement names "p1plan" and, with like, "d1cand" and "c0adopted"')
def implement_names(ctx: Ctx) -> None:
    (found,) = [m for m in legal_moves(ctx.state) if m.move == "implement"]
    for label in ("p1plan", "d1cand", "c0adopted"):
        assert short(rid(label)) in found.arguments, found.arguments
    assert "like" in found.arguments


@then("no legal move's words hold a task")
def no_task(ctx: Ctx) -> None:
    for found in legal_moves(ctx.state):
        assert "task " not in f"{found.arguments} {found.does}".replace("learning tasks", "")


# --- The fixed order's next move (B159.82) -------------------------------------------------------

HANDS: dict[str, LoopState] = {
    "nothing in hand": LoopState(agents=AGENTS),
    "a survey": LoopState(agents=AGENTS, surveyed=True),
    "a candidate diagnosis": LoopState(
        agents=AGENTS, surveyed=True, diagnosed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), candidate=True),),
    ),
    "a supported plan": LoopState(
        agents=AGENTS, surveyed=True, diagnosed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), candidate=True, plan=rid("p")),),
        plans=(PlanInHand(record=rid("p"), diagnosis=rid("d")),),
    ),
    "a change set and no trial": LoopState(
        agents=AGENTS, surveyed=True, diagnosed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), candidate=True, plan=rid("p")),),
        plans=(PlanInHand(record=rid("p"), diagnosis=rid("d"), implemented=True),),
        change_sets=(ChangeSetInHand(record=rid("c"), diagnosis=rid("d"), plan=rid("p")),),
    ),
    "a change set its trial favoured": LoopState(
        agents=AGENTS, surveyed=True, diagnosed=True,
        plans=(PlanInHand(record=rid("p"), diagnosis=rid("d"), implemented=True),),
        change_sets=(
            ChangeSetInHand(
                record=rid("c"), diagnosis=rid("d"), plan=rid("p"), trial="favoured"
            ),
        ),
    ),
    "a plan whose diagnosis was tried": LoopState(
        agents=AGENTS, surveyed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), why_not="tried in learning loop 1"),),
        plans=(PlanInHand(record=rid("p"), diagnosis=rid("d"), tried=True),),
    ),
    "a diagnose made and no candidate": LoopState(
        agents=AGENTS, surveyed=True, diagnosed=True,
        diagnoses=(DiagnosisInHand(record=rid("d"), why_not="no failed learning task"),),
    ),
}  # fmt: skip


@then(parsers.parse("the fixed order's next move with {hand} is {move}"))
def next_move(hand: str, move: str) -> None:
    state = HANDS[hand]
    found, arguments = fixed_next(state)
    assert found == move
    # What control makes in the lab agent's place is itself a legal move.
    assert move_problem(found, arguments, state) is None


# --- The strategy (B159.85, B159.97) -------------------------------------------------------------


@when(parsers.parse('the strategy "{text}" is checked'))
def strategy_checked(ctx: Ctx, text: str) -> None:
    ctx.problem = strategy_problem(text)


@when(parsers.parse("a strategy of {chars:d} characters is checked"))
def long_strategy(ctx: Ctx, chars: int) -> None:
    ctx.problem = strategy_problem("a" * chars)


@then(parsers.parse('it is refused because "{why}"'))
def strategy_refused(ctx: Ctx, why: str) -> None:
    assert ctx.problem is not None
    assert why in ctx.problem, ctx.problem


@then(parsers.parse('the default strategy is not refused, and its lab part opens with "{opening}"'))
def default_strategy(opening: str) -> None:
    assert strategy_problem(DEFAULT_STRATEGY) is None
    found = strategy_of(DEFAULT_STRATEGY)
    assert found.version == 1
    assert found.lab.startswith(opening)
    assert strategy_problem("a" * 6000) is None
    assert strategy_problem("  ") == "the strategy holds no text"


@then(parsers.parse('a strategy that says "{text}" is not refused'))
def sound_strategy(text: str) -> None:
    assert strategy_problem(text) is None


@when(
    parsers.parse(
        'the strategy text "{lab}" with a part "{heading}" of "{part}" is read as version '
        "{version:d}"
    )
)
def strategy_read(ctx: Ctx, lab: str, heading: str, part: str, version: int) -> None:
    ctx.strategy = strategy_of(f"{lab}\n\n{heading}\n\n{part}\n", version)


@then(
    parsers.parse(
        'its version is {version:d}, its lab part "{lab}" and its diagnostic part "{part}"'
    )
)
def strategy_parts(ctx: Ctx, version: int, lab: str, part: str) -> None:
    assert ctx.strategy is not None
    assert (ctx.strategy.version, ctx.strategy.lab, ctx.strategy.diagnostic) == (version, lab, part)
    # Read again from its own text, it is the same strategy.
    assert strategy_of(ctx.strategy.text, version) == ctx.strategy


@then("its performance and tracker parts are empty and left out of its record")
def strategy_omits(ctx: Ctx) -> None:
    assert ctx.strategy is not None
    assert set(ctx.strategy.model_dump(mode="json")) == {"version", "lab", "diagnostic"}


# --- Minutes by stage (B159.96) ------------------------------------------------------------------


@given(
    parsers.parse(
        "moves of {a:d} seconds at observe chosen in {ca:d}, {b:d} at review chosen in {cb:d} "
        "and {c:d} at run_loop chosen in {cc:d}"
    )
)
def chosen_moves(ctx: Ctx, a: int, ca: int, b: int, cb: int, c: int, cc: int) -> None:
    ctx.moves = [
        Move(number=1, tool="observe", reason="r", seconds=a, chosen_seconds=ca, chosen_tokens=10),
        Move(number=2, tool="review", reason="r", seconds=b, chosen_seconds=cb, chosen_tokens=10),
        Move(number=3, tool="run_loop", reason="r", seconds=c, chosen_seconds=cc, chosen_tokens=10),
    ]
    # B159.106: each move recorded when its choosing and its own time have passed.
    at, found = T0, [Tick(at=T0, type="RunStarted")]
    for made in ctx.moves:
        at += timedelta(seconds=made.seconds + (made.chosen_seconds or 0.0))
        found.append(
            Tick(at=at, type="MoveMade", tool=made.tool, chosen_seconds=made.chosen_seconds)
        )
    ctx.clock = loop_clock(found)


@then(parsers.parse('the minutes by stage read "{text}"'))
def stage_text(ctx: Ctx, text: str) -> None:
    assert ctx.clock is not None
    assert stage_words(ctx.clock) == text


@then(parsers.parse("the rate's hours count the choosing: {minutes:g} minutes"))
def rate_counts(ctx: Ctx, minutes: float) -> None:
    rate = learning_rate([(ctx.clock, ctx.moves, None)])
    assert rate.hours == round(minutes / 60, 2)
    assert rate.tokens == 30
    # A move of step 3 records none of the new fields.
    plain = Move(number=1, tool="observe", reason="r").model_dump(mode="json")
    assert not {"chosen_seconds", "chosen_tokens", "arguments", "refused", "fallback"} & set(plain)


# --- The comparison (B159.99) --------------------------------------------------------------------


def _rates(text: str) -> list[float]:
    return [float(item) for item in text.split(", ")]


@given(
    parsers.parse(
        "strategy version 1 with experiment runs at {first} points an hour and version 2 at "
        "{second}"
    )
)
def two_versions(ctx: Ctx, first: str, second: str) -> None:
    ctx.rates = {1: _rates(first), 2: _rates(second)}


@given(
    parsers.parse(
        "strategy version 1 with experiment runs at {first} points an hour and no other version"
    )
)
def one_version(ctx: Ctx, first: str) -> None:
    ctx.rates = {1: _rates(first)}


@when("the strategies are compared")
def compared(ctx: Ctx) -> None:
    ctx.compared = strategy_comparison(ctx.rates)


@then(parsers.parse('the comparison says "{words}" and names {ahead} as ahead'))
def comparison_says(ctx: Ctx, words: str, ahead: str) -> None:
    assert ctx.compared is not None
    assert words in ctx.compared.text, ctx.compared.text
    assert ctx.compared.ahead == (None if ahead == "none" else int(ahead.removeprefix("v")))
    for version, found in ctx.rates.items():
        assert f"strategy v{version}: {len(found)} experiment run" in ctx.compared.text


@then(
    parsers.parse(
        "two versions at {first} and {second} need {runs:d} experiment runs each at power "
        "{power:g} and alpha {alpha:g}"
    )
)
def needed(first: str, second: str, runs: int, power: float, alpha: float) -> None:
    # "10, 20 and 14, 26" parses greedily: split it by hand.
    assert runs_needed(_rates(first), _rates(second), power=power, alpha=alpha) == runs


@then("a version with one experiment run gives no number of runs needed")
def one_run() -> None:
    assert runs_needed([10.0], [20.0, 22.0]) is None
