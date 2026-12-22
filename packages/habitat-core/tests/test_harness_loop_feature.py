"""Step definitions for features/harness_loop.feature (design note 159, step 3: the rules of a
loop of the harness)."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.dataset import ClassCounts, Diagnosis, record_of
from habitat_core.harness_clock import LoopClock, Tick, loop_clock
from habitat_core.harness_loop import (
    Candidate,
    ClassTasks,
    Counted,
    LeftOut,
    TaskCases,
    candidate_diagnoses,
    change_set_problems,
    held_out_draw,
    learning_rate,
    replays_a_side,
    stage_words,
    trial_verdict,
)
from habitat_core.harness_records import ChangeLines, LoopResult, Move
from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.lab_types import VisitRecord

scenarios("../features/harness_loop.feature")

T0 = datetime(2026, 12, 11, tzinfo=UTC)

CASES = 3


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    surveys: dict[str, list[VisitRecord]] = field(default_factory=dict[str, list[VisitRecord]])
    diagnoses: list[Counted] = field(default_factory=list[Counted])
    names: dict[str, str] = field(default_factory=dict[str, str])
    tasks: dict[str, ClassTasks] = field(default_factory=dict[str, ClassTasks])
    tried: dict[str, int] = field(default_factory=dict[str, int])
    candidates: tuple[Candidate, ...] = ()
    left: tuple[LeftOut, ...] = ()
    held: list[str] = field(default_factory=list[str])
    drawn: tuple[str, ...] = ()
    trial: tuple[bool, str] = (False, "")
    problems: tuple[str, ...] = ()
    changes: tuple[ChangeLines, ...] = ()
    changed_agent: str = ""
    loops: list[tuple[LoopClock | None, list[Move], LoopResult | None]] = field(
        default_factory=list[tuple[LoopClock | None, list[Move], LoopResult | None]]
    )
    ticks: list[Tick] = field(default_factory=list[Tick])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _names(text: str) -> list[str]:
    return [a.strip() for a in text.replace(" and ", ", ").split(",") if a.strip()]


def _spec(agents: list[str], **harness: Any) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "layers",
        "subject": "scenarios",
        "seeds": [0, 1, 2],
        "chain": True,
        "lab_runner": "claude-code",
        "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "harness": {"agents": agents, **harness},
    }


# --- B159.50 -------------------------------------------------------------------------------------


@given(parsers.parse("a harness spec for {agents} that is {shape}"))
def harness_spec(ctx: Ctx, agents: str, shape: str) -> None:
    ctx.spec = _spec(_names(agents))
    if shape == "not chained":
        ctx.spec["chain"] = False
    elif shape == "not on scenarios":
        del ctx.spec["subject"]
        ctx.spec["agent"] = "dev"
        ctx.spec["departments"] = ["airline"]
    elif shape == "without lab runner":
        del ctx.spec["lab_runner"]
    elif shape == "with classes":
        ctx.spec["classes"] = {"agents": _names(agents)}
    elif shape == "with models":
        ctx.spec["layers"]["model"] = {"catalogue": "profile", "shortlist": 2}


@given(parsers.parse("a harness spec for {agents} whose {name} is {value:d}"))
def harness_field(ctx: Ctx, agents: str, name: str, value: int) -> None:
    first, _, second = name.partition(".")
    ctx.spec = _spec(_names(agents), **{first: {second: value} if second else value})


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "harness.yaml")


@then(parsers.parse('it is refused, naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(name in problem.path for problem in ctx.loaded), ctx.loaded


@then(
    parsers.parse(
        "it loads with a survey of {survey:d}, a trial of {tasks:d} tasks and {plays:d} plays, "
        "{held:d} held-out tasks at {replays:d} replays and {pairs:d} pairs"
    )
)
def loads(
    ctx: Ctx, survey: int, tasks: int, plays: int, held: int, replays: int, pairs: int
) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    found = ctx.loaded.harness
    assert found is not None
    assert found.agents == ("dev", "kai")
    assert (found.survey, found.trial.tasks, found.trial.plays) == (survey, tasks, plays)
    assert (found.held_out.tasks, found.held_out.replays, found.held_out.pairs) == (
        held, replays, pairs
    )  # fmt: skip
    assert found.pinned.margin > 0


@then("a spec without a harness is recorded without the field")
def omitted(ctx: Ctx) -> None:
    data = dict(ctx.spec)
    del data["harness"]
    plain = load_lab_spec(data, "plain.yaml")
    assert isinstance(plain, LabSpec), plain
    assert "harness" not in plain.model_dump(mode="json")
    assert isinstance(ctx.loaded, LabSpec)
    assert "harness" in ctx.loaded.model_dump(mode="json")


# --- B159.51, B159.63 ----------------------------------------------------------------------------


@given(
    "the agents dev at the airline and kai at the telecom, with the context and the harness layers"
)
def agents(ctx: Ctx) -> None:
    ctx.surveys = {"dev": [], "kai": []}


@given(parsers.parse("{agent}'s survey failed tasks {failed} and passed {passed}"))
def survey(ctx: Ctx, agent: str, failed: str, passed: str) -> None:
    name = agent.lower()
    store = {"dev": "airline", "kai": "telecom"}[name]

    def visit(task: str, ok: bool) -> VisitRecord:
        return VisitRecord(
            store=store, task=task, agent=name, episode=f"survey-{name}-{task}", run="exp-1",
            outcome="pass" if ok else "fail", seconds=60.0,
        )  # fmt: skip

    ctx.surveys[name] = [
        *(visit(t, False) for t in _names(failed)), *(visit(t, True) for t in _names(passed))
    ]  # fmt: skip


def _diagnosis(ctx: Ctx, name: str, agent: str, lever: str, learning: str, held: str) -> Counted:
    diagnosis = Diagnosis(
        scope="agent", agent=agent, failure_class=name,
        class_query=f"SELECT case_id FROM steps WHERE class = '{name}'", cases=("case-1",),
        cause="it lacks the procedure", lever=lever,  # type: ignore[arg-type]
        reason="the lever reaches the cause", covers=6, refuted_by="the cases passing",
    )  # fmt: skip
    record = record_of(diagnosis)
    found = ClassTasks(
        learning=tuple(TaskCases(task=t, cases=CASES, passed=0) for t in _names(learning)),
        held_out=tuple(TaskCases(task=t, cases=CASES, passed=0) for t in _names(held)),
    )
    counted = Counted(
        record=record, diagnosis=diagnosis,
        counts=ClassCounts(
            learning=CASES * len(found.learning), learning_passed=0,
            held_out=CASES * len(found.held_out), held_out_passed=0,
        ),
    )  # fmt: skip
    ctx.diagnoses.append(counted)
    ctx.names[record] = name
    ctx.tasks[record] = found
    return counted


@given(
    parsers.parse(
        'a diagnosis "{name}" of {agent} with lever {lever} selecting learning tasks {learning} '
        "and held-out tasks {held}, tried in loop {loop:d}"
    )
)
def diagnosis_tried(
    ctx: Ctx, name: str, agent: str, lever: str, learning: str, held: str, loop: int
) -> None:
    ctx.tried[_diagnosis(ctx, name, agent, lever, learning, held).record] = loop


@given(
    parsers.parse(
        'a diagnosis "{name}" of {agent} with lever {lever} selecting learning tasks {learning} '
        "and held-out tasks {held}"
    )
)
def diagnosis(ctx: Ctx, name: str, agent: str, lever: str, learning: str, held: str) -> None:
    _diagnosis(ctx, name, agent, lever, learning, held)


@when("the candidates are chosen")
def choose(ctx: Ctx) -> None:
    ctx.candidates, ctx.left = candidate_diagnoses(
        ctx.diagnoses, stores={"dev": "airline", "kai": "telecom"},
        layers=("prompt", "harness"), surveys=ctx.surveys, tasks=ctx.tasks, tried=ctx.tried,
    )  # fmt: skip


@when(parsers.parse("the candidates are chosen {how}"))
def choose_how(ctx: Ctx, how: str) -> None:
    ctx.candidates, ctx.left = candidate_diagnoses(
        ctx.diagnoses, stores={"dev": "airline", "kai": "telecom"},
        layers=("prompt", "harness"), surveys=ctx.surveys, tasks=ctx.tasks, tried=ctx.tried,
        by_source=how == "by the source",
    )  # fmt: skip


@then("there is no candidate")
def none(ctx: Ctx) -> None:
    assert ctx.candidates == ()


@then(parsers.parse('"{name}" is left out because "{why}"'))
def left_out(ctx: Ctx, name: str, why: str) -> None:
    (found,) = [item for item in ctx.left if item.statement == name]
    assert why in found.why, found.why


@then(parsers.parse("the candidates are {names}"))
def ranked(ctx: Ctx, names: str) -> None:
    assert [ctx.names[c.counted.record] for c in ctx.candidates] == names.split('"')[1::2]


@then(
    parsers.parse(
        "the first candidate is {agent}'s at the {layer} layer, with learning tasks {learning} "
        "and held-out tasks {held}"
    )
)
def first(ctx: Ctx, agent: str, layer: str, learning: str, held: str) -> None:
    top = ctx.candidates[0]
    assert (top.agent, top.store, top.layer) == (agent, "telecom", layer)
    assert list(top.learning) == _names(learning)
    assert list(top.held_out) == _names(held)
    assert top.failed_held_out == CASES * len(top.held_out)


@given(parsers.parse("held-out tasks {tasks}"))
def held(ctx: Ctx, tasks: str) -> None:
    ctx.held = _names(tasks)


@when(parsers.parse("{most:d} are drawn for seed {seed:d} and loop {loop:d}"))
def draw(ctx: Ctx, most: int, seed: int, loop: int) -> None:
    ctx.drawn = held_out_draw(ctx.held, most, seed, loop)


@then(
    parsers.parse(
        "{count:d} of them are drawn, the same when drawn again and another draw for loop {other:d}"
    )
)
def drawn(ctx: Ctx, count: int, other: int) -> None:
    assert len(ctx.drawn) == count
    assert set(ctx.drawn) < set(ctx.held)
    assert held_out_draw(ctx.held, count, 0, 2) == ctx.drawn
    assert held_out_draw(ctx.held, count, 0, other) != ctx.drawn
    assert held_out_draw(ctx.held[:3], count, 0, 2) == tuple(ctx.held[:3])


@then(
    parsers.parse(
        "{held:d} held-out tasks at {replays:d} replays and {pairs:d} pairs are replayed "
        "{side:d} times a side"
    )
)
def replays(held: int, replays: int, pairs: int, side: int) -> None:
    assert replays_a_side(held, replays, pairs) == side


# --- B159.55, B159.54 ----------------------------------------------------------------------------


def _plays(passed: int, of: int) -> list[VisitRecord]:
    return [
        VisitRecord(
            store="airline", task="0", agent="dev", episode=f"trial-{n}", run="exp-1",
            outcome="pass" if n < passed else "fail", seconds=60.0,
        )
        for n in range(of)
    ]  # fmt: skip


@given(
    parsers.parse(
        "a trial that passed {changed:d} of 6 plays with the change and {unchanged:d} of 6 without"
    )
)
def trial(ctx: Ctx, changed: int, unchanged: int) -> None:
    ctx.trial = trial_verdict(_plays(changed, 6), _plays(unchanged, 6))


@then(parsers.parse('the trial\'s verdict is "{words}" and the change set {goes}'))
def trial_says(ctx: Ctx, words: str, goes: str) -> None:
    assert ctx.trial == (goes == "goes on", words)


@given(parsers.parse('a change set of {agent} on the surfaces {surfaces} with the line "{line}"'))
def change_set(ctx: Ctx, agent: str, surfaces: str, line: str) -> None:
    ctx.changed_agent = agent
    ctx.changes = tuple(
        ChangeLines(surface=s, lines=(line,))  # type: ignore[arg-type]
        for s in _names(surfaces)
    )


@when(
    parsers.parse(
        "control checks it for {agent} on the surfaces {surfaces} with the leak list {leaks}"
    )
)
def check(ctx: Ctx, agent: str, surfaces: str, leaks: str) -> None:
    ctx.problems = change_set_problems(
        agent=agent, changed_agent=ctx.changed_agent, changes=ctx.changes,
        surfaces=_names(surfaces), leaks=frozenset(_names(leaks)),  # type: ignore[arg-type]
    )  # fmt: skip


@then(parsers.parse('it is refused because "{why}"'))
def refused_because(ctx: Ctx, why: str) -> None:
    assert any(why in problem for problem in ctx.problems), ctx.problems


@then(parsers.parse('a change set of dev with no change is refused because "{why}"'))
def empty(why: str) -> None:
    assert change_set_problems(
        agent="dev", changed_agent="dev", changes=(), surfaces=("playbook",), leaks=frozenset()
    ) == (why,)


@then(parsers.parse('a change set of dev on the playbook with the line "{line}" is not refused'))
def sound(line: str) -> None:
    assert not change_set_problems(
        agent="dev", changed_agent="dev",
        changes=(ChangeLines(surface="playbook", lines=(line,)),),
        surfaces=("playbook",), leaks=frozenset({"SYN7X"}),
    )  # fmt: skip


# --- B159.72 -------------------------------------------------------------------------------------


def _loop(ctx: Ctx, minutes: int, tokens: int, result: LoopResult | None) -> None:
    # B159.107: the loop's time is its clock's, whatever its moves' own seconds say.
    half = minutes * 30.0
    clock = loop_clock(
        [
            Tick(at=T0, type="RunStarted"),
            Tick(at=T0 + timedelta(seconds=half), type="MoveMade", tool="diagnose"),
            Tick(at=T0 + timedelta(seconds=2 * half), type="MoveMade", tool="run_loop"),
        ]
    )
    ctx.loops.append(
        (
            clock,
            [
                Move(number=3, tool="diagnose", reason="r", seconds=1.0, tokens=tokens),
                Move(number=7, tool="run_loop", reason="r", seconds=1.0),
            ],
            result,
        )
    )


@given(
    parsers.parse(
        "a loop of {minutes:d} minutes and {tokens:d} tokens that adopted a change with a gain "
        "of {points:d} points"
    )
)
def loop_adopted(ctx: Ctx, minutes: int, tokens: int, points: int) -> None:
    _loop(ctx, minutes, tokens, LoopResult(
        diagnosis="sha256:d", verdict="adopted", text="adopted", gain_points=points
    ))  # fmt: skip


@given(
    parsers.parse(
        "a loop of {minutes:d} minutes and {tokens:d} tokens that was refused at its trial"
    )
)
def loop_refused(ctx: Ctx, minutes: int, tokens: int) -> None:
    # A refused change set's arms are not a verified gain, whatever they say.
    _loop(ctx, minutes, tokens, LoopResult(
        diagnosis="sha256:e", verdict="refused_at_trial", text="refused", gain_points=25
    ))  # fmt: skip


@given(parsers.parse("a loop of {minutes:d} minutes and {tokens:d} tokens that chose no diagnosis"))
def loop_empty(ctx: Ctx, minutes: int, tokens: int) -> None:
    _loop(ctx, minutes, tokens, None)


@when("the rate is computed")
def rate(ctx: Ctx) -> None:
    ctx.loaded = learning_rate(ctx.loops)


@then(
    parsers.parse(
        "the gain is {points:d} points in {hours:d} hours, {per_hour:d} an hour and {per_m:d} a "
        "million tokens"
    )
)
def rate_is(ctx: Ctx, points: int, hours: int, per_hour: int, per_m: int) -> None:
    found = ctx.loaded
    assert (found.gain_points, found.hours, found.per_hour, found.per_million_tokens) == (
        points, hours, per_hour, per_m
    )  # fmt: skip


@then(parsers.parse("the hit rate is {hits:d} of {loops:d} loops"))
def hit_rate(ctx: Ctx, hits: int, loops: int) -> None:
    assert (ctx.loaded.hits, ctx.loaded.loops) == (hits, loops)
    assert f"hit rate {hits} of {loops} loops" in ctx.loaded.text


@then(parsers.parse('the rate\'s words lead with "{words}"'))
def rate_words(ctx: Ctx, words: str) -> None:
    assert ctx.loaded.text.startswith(words), ctx.loaded.text


@given(parsers.parse("moves of {a:d} seconds at observe, {b:d} at diagnose and {c:d} at trial"))
def moves(ctx: Ctx, a: int, b: int, c: int) -> None:
    # Recorded in another order than the fixed one, each move taking its seconds.
    ctx.ticks = [
        Tick(at=T0, type="RunStarted"),
        Tick(at=T0 + timedelta(seconds=c), type="MoveMade", tool="trial"),
        Tick(at=T0 + timedelta(seconds=c + a), type="MoveMade", tool="observe"),
        Tick(at=T0 + timedelta(seconds=c + a + b), type="MoveMade", tool="diagnose"),
    ]


@then(parsers.parse('the minutes by stage read "{words}"'))
def stage(ctx: Ctx, words: str) -> None:
    clock = loop_clock(ctx.ticks)
    assert clock is not None
    assert stage_words(clock) == words
