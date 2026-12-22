"""Step definitions for features/failure_classes.feature (design note 158 §1 to §4, §8)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.classes import (
    agent_turn,
    canary_verdict,
    candidate_classes,
    checked_class,
    class_canaries,
    class_split,
    fixed_class,
    held_out_replays,
    leaked,
    specifics,
    survey_draw,
)
from habitat_core.lab import LabSpec, load_lab_spec
from habitat_core.lab_types import LocatedTurn, VisitFailure, VisitRecord

scenarios("../features/failure_classes.feature")


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    records: list[str] = field(default_factory=list[str])
    allowed: str = ""
    leaks: frozenset[str] = frozenset()
    found: tuple[str, ...] = ()
    train: list[str] = field(default_factory=list[str])
    layout: list[str] = field(default_factory=list[str])
    drawn: tuple[str, ...] = ()
    survey: list[VisitRecord] = field(default_factory=list[VisitRecord])
    used: set[str] = field(default_factory=set[str])
    task_records: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    result: Any = None
    tasks: list[str] = field(default_factory=list[str])
    agents: tuple[str, ...] = ()
    changed: list[VisitRecord] = field(default_factory=list[VisitRecord])
    unchanged: list[VisitRecord] = field(default_factory=list[VisitRecord])
    # Design note 159 (B159.46): each task's partition, none assigned by default.
    partitions: dict[str, str] = field(default_factory=dict[str, str])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _numbers(text: str) -> list[str]:
    return [t.strip() for t in text.replace(" and ", ", ").split(",") if t.strip()]


# --- B158.1, B158.2: the spec --------------------------------------------------------------------


def _spec(agents: list[str], **classes: Any) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "layers",
        "subject": "scenarios",
        "seeds": [0, 1, 2],
        "chain": True,
        "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "classes": {"agents": agents, **classes},
    }


@given(parsers.parse("a classes spec for {agents} that is {shape}"))
def classes_spec(ctx: Ctx, agents: str, shape: str) -> None:
    ctx.spec = _spec(_numbers(agents))
    if shape == "not chained":
        ctx.spec["chain"] = False
    elif shape == "not on scenarios":
        del ctx.spec["subject"]
        ctx.spec["agent"] = "dev"
        ctx.spec["departments"] = ["airline"]
    elif shape == "with models":
        ctx.spec["layers"]["model"] = {"catalogue": "profile", "shortlist": 2}


@given(parsers.parse("a classes spec for {agents} whose {name} is {value:d}"))
def classes_field(ctx: Ctx, agents: str, name: str, value: int) -> None:
    ctx.spec = _spec(_numbers(agents), **{name: value})


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "classes.yaml")


@then(parsers.parse('it is refused, naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any(name in problem.path for problem in ctx.loaded), ctx.loaded


@then(
    parsers.parse(
        "it loads with a survey of {survey:d}, classes of at least {least:d}, {learning:d} "
        "learning tasks, {replays:d} replays, {pairs:d} pairs, {canaries:d} canaries at "
        "{canary_replays:d} replays"
    )
)
def loads(
    ctx: Ctx, survey: int, least: int, learning: int, replays: int, pairs: int, canaries: int,
    canary_replays: int,
) -> None:  # fmt: skip
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    found = ctx.loaded.classes
    assert found is not None
    assert (
        found.survey, found.least, found.learning, found.replays, found.pairs, found.canaries,
        found.canary_replays,
    ) == (survey, least, learning, replays, pairs, canaries, canary_replays)  # fmt: skip
    assert found.agents == ("dev", "kai")


# --- B158.5, B158.6: the leak check --------------------------------------------------------------


@given(parsers.parse('learning records that say "{said}" and call {tool}'))
def records(ctx: Ctx, said: str, tool: str) -> None:
    ctx.records = [said, f'{tool} {{"reservation_id": "ZFA04Y"}}']
    ctx.allowed = f'{{"name": "{tool}", "description": "Cancel the whole reservation."}}'


@given(parsers.parse('a policy that says "{policy}"'))
def policy(ctx: Ctx, policy: str) -> None:
    ctx.allowed = f"{policy}\n{ctx.allowed}"


@when("the leak list is built")
def leak_list(ctx: Ctx) -> None:
    ctx.leaks = specifics(ctx.records, ctx.allowed)


@then(parsers.parse("it holds {words}"))
def holds(ctx: Ctx, words: str) -> None:
    for word in _quoted(words):
        assert word in ctx.leaks, (word, sorted(ctx.leaks))


@then(parsers.parse("it does not hold {words}"))
def not_holds(ctx: Ctx, words: str) -> None:
    for word in _quoted(words):
        assert word not in ctx.leaks, (word, sorted(ctx.leaks))


def _quoted(words: str) -> list[str]:
    return [w for i, w in enumerate(words.split('"')) if i % 2 == 1]


@when(parsers.parse('a change adds "{added}" and removes "{removed}"'))
def change_both(ctx: Ctx, added: str, removed: str) -> None:
    ctx.found = leaked(["playbook:", added, removed], specifics(ctx.records, ctx.allowed))


@when(parsers.parse('a change adds "{added}"'))
def change_adds(ctx: Ctx, added: str) -> None:
    ctx.found = leaked(["playbook:", added], specifics(ctx.records, ctx.allowed))


@then(parsers.parse("it leaks {words}"))
def leaks(ctx: Ctx, words: str) -> None:
    if words == "nothing":
        assert ctx.found == (), ctx.found
        return
    assert set(ctx.found) == set(_quoted(words)), ctx.found


# --- B158.7: the survey's draw -------------------------------------------------------------------


@given(parsers.parse("train tasks {tasks}"))
def train(ctx: Ctx, tasks: str) -> None:
    ctx.train = _numbers(tasks)


@given(parsers.parse("the evaluation layout plays tasks {tasks}"))
def layout(ctx: Ctx, tasks: str) -> None:
    ctx.layout = _numbers(tasks)


@when(parsers.parse("the survey draws at most {size:d} with seed {seed:d}"))
def draw(ctx: Ctx, size: int, seed: int) -> None:
    ctx.drawn = survey_draw(ctx.train, ctx.layout, size, seed)


@then(parsers.parse("it draws {n:d} tasks, neither {a} nor {b}"))
def drew(ctx: Ctx, n: int, a: str, b: str) -> None:
    assert len(ctx.drawn) == n
    assert a not in ctx.drawn
    assert b not in ctx.drawn


@then(
    parsers.parse(
        "when it draws at most {size:d} with seed {seed:d} "
        "twice, both draws are the same {n:d} tasks"
    )
)
def twice(ctx: Ctx, size: int, seed: int, n: int) -> None:
    first = survey_draw(ctx.train, ctx.layout, size, seed)
    assert first == survey_draw(ctx.train, ctx.layout, size, seed)
    assert len(first) == n


# --- B158.12 to B158.15: the classes -------------------------------------------------------------


def _visit(task: str, kind: str | None, *, passed: bool = False) -> VisitRecord:
    failure = (
        VisitFailure(
            agent="dev",
            turn=LocatedTurn(kind=kind, action=3, turn=5, text=f"{kind} here"),  # pyright: ignore[reportArgumentType]
        )
        if kind not in (None, "ending")
        else None
    )
    return VisitRecord(
        store="airline", task=task, agent="dev", episode=f"survey-dev-{task}", run="exp-7",
        outcome="pass" if passed else "fail", seconds=300.0, failure=failure,
        ending="loop_guard" if kind == "ending" else None,
    )  # fmt: skip


@given(parsers.parse("a survey of dev with failures {groups}; and passes at {passes}"))
def survey(ctx: Ctx, groups: str, passes: str) -> None:
    ctx.survey = []
    for group in groups.split("; "):
        kind, _, tasks = group.partition(" at ")
        kind = "ending" if kind == "an ending" else kind
        ctx.survey.extend(_visit(t, kind) for t in _numbers(tasks))
    ctx.survey.extend(_visit(t, None, passed=True) for t in _numbers(passes))


@when(
    parsers.parse("its candidate classes of at least {least:d} are found, task {task} used before")
)
def candidates(ctx: Ctx, least: int, task: str) -> None:
    ctx.result = candidate_classes(ctx.survey, "dev", {task}, least, ctx.partitions)


@then(parsers.parse("they are {a} with {at} and {b} with {bt}, in that order"))
def they_are(ctx: Ctx, a: str, at: str, b: str, bt: str) -> None:
    assert [(c.kind, c.tasks) for c in ctx.result] == [
        (a, tuple(_numbers(at))),
        (b, tuple(_numbers(bt))),
    ], ctx.result


# --- Design note 159, B159.46: one kind of held-out ----------------------------------------------


@given(
    parsers.parse(
        "tasks {learning} in the learning partition and tasks {held} in the held-out partition"
    )
)
def parts(ctx: Ctx, learning: str, held: str) -> None:
    ctx.partitions = {
        **dict.fromkeys(_numbers(learning), "learning"),
        **dict.fromkeys(_numbers(held), "held_out"),
    }


@then(parsers.parse("the only candidate is {kind} with {tasks}"))
def only_candidate(ctx: Ctx, kind: str, tasks: str) -> None:
    assert [(c.kind, c.tasks) for c in ctx.result] == [(kind, tuple(_numbers(tasks)))], ctx.result


@given(parsers.parse("a class of the tasks {tasks}"))
def a_class_of(ctx: Ctx, tasks: str) -> None:
    ctx.tasks = _numbers(tasks)


@when(parsers.parse("it is split by its partitions with at most {learning:d} learning tasks"))
def split_by_partitions(ctx: Ctx, learning: int) -> None:
    ctx.result = class_split(ctx.tasks, learning, 0, 1, ctx.partitions)
    assert class_split(ctx.tasks, learning, 0, 1, ctx.partitions) == ctx.result


@then(
    parsers.parse(
        "its learning tasks are {n:d} of {among} and its held-out tasks are {held}, "
        "the same each time"
    )
)
def split_is(ctx: Ctx, n: int, among: str, held: str) -> None:
    taught, kept = ctx.result
    assert len(taught) == n, taught
    assert set(taught) <= set(_numbers(among)), taught
    assert kept == tuple(_numbers(held)), kept


@given(parsers.parse("a class of {n:d} tasks"))
def a_class(ctx: Ctx, n: int) -> None:
    ctx.tasks = [str(i) for i in range(1, n + 1)]


@when(
    parsers.parse(
        "it is split with at most {learning:d} learning tasks, "
        "{replays:d} replays and {pairs:d} pairs"
    )
)
def split(ctx: Ctx, learning: int, replays: int, pairs: int) -> None:
    taught, held = class_split(ctx.tasks, learning, 0, 1, ctx.partitions)
    ctx.result = (taught, held, held_out_replays(len(held), replays, pairs))
    assert set(taught) | set(held) == set(ctx.tasks)
    assert not set(taught) & set(held)
    assert class_split(ctx.tasks, learning, 0, 1, ctx.partitions) == (taught, held)


@then(
    parsers.parse(
        "it has {learning:d} learning tasks and {held:d} held out, each replayed {k:d} times a side"
    )
)
def has(ctx: Ctx, learning: int, held: int, k: int) -> None:
    taught, kept, replays = ctx.result
    assert (len(taught), len(kept), replays) == (learning, held, k)


@when(parsers.parse("{n:d} canaries are drawn for loop {loop:d}"))
def canaries(ctx: Ctx, n: int, loop: int) -> None:
    passed = [v.task for v in ctx.survey if v.outcome == "pass"]
    ctx.result = class_canaries(passed, n, 0, loop)
    assert class_canaries(passed, n, 0, loop) == ctx.result


@then(parsers.parse("they are {n:d} of {tasks}, the same each time"))
def canaries_are(ctx: Ctx, n: int, tasks: str) -> None:
    assert len(ctx.result) == n, ctx.result
    assert set(ctx.result) <= set(_numbers(tasks)), ctx.result


@given(parsers.parse('task {task} used before, and records of task {other} that say "{said}"'))
def used_and_records(ctx: Ctx, task: str, other: str, said: str) -> None:
    ctx.used = {task}
    ctx.task_records = {other: [said]}


@when(parsers.parse('the planner names the class "{statement}" with tasks {tasks} at the {layer}'))
def planner_names(ctx: Ctx, statement: str, tasks: str, layer: str) -> None:
    leaks = specifics([t for texts in ctx.task_records.values() for t in texts], "")
    ctx.result = checked_class(
        statement, _numbers(tasks), layer, ctx.survey, "dev", ctx.used, 5,
        ("prompt", "harness", "environment"), leaks, ctx.partitions,
    )  # fmt: skip


@then(parsers.parse('it is discarded because "{why}"'))
def discarded(ctx: Ctx, why: str) -> None:
    assert ctx.result == why, ctx.result


@then("it is used")
def used(ctx: Ctx) -> None:
    assert ctx.result is None, ctx.result


@when(parsers.parse("the fixed class of at least {least:d} is taken"))
def fixed(ctx: Ctx, least: int) -> None:
    ctx.result = fixed_class(candidate_classes(ctx.survey, "dev", set(), least))


@then(parsers.parse('it is {kind} with {tasks} at the {layer}, said "{words}"'))
def fixed_is(ctx: Ctx, kind: str, tasks: str, layer: str, words: str) -> None:
    found = ctx.result
    assert found is not None
    assert (found.kind, found.tasks, found.layer, found.statement) == (
        kind,
        tuple(_numbers(tasks)),
        layer,
        words,
    ), found


@given(parsers.parse("the agents {agents}"))
def the_agents(ctx: Ctx, agents: str) -> None:
    ctx.agents = tuple(_numbers(agents))


@then("loop 1 is dev's, loop 2 kai's and loop 3 dev's")
def turns(ctx: Ctx) -> None:
    both = {"dev", "kai"}
    assert [agent_turn(ctx.agents, n, both) for n in (1, 2, 3)] == ["dev", "kai", "dev"]


@then("with only kai holding a class, loop 1 is kai's")
def only_kai(ctx: Ctx) -> None:
    assert agent_turn(ctx.agents, 1, {"kai"}) == "kai"


@then("with no agent holding a class, loop 1 is nobody's")
def nobody(ctx: Ctx) -> None:
    assert agent_turn(ctx.agents, 1, set()) is None


# --- B158.22, B158.23: the canaries' verdict -----------------------------------------------------


@given(
    parsers.parse("canary replays where the change won {won:d} pairs and lost {lost:d} of {n:d}")
)
def canary_replays(ctx: Ctx, won: int, lost: int, n: int) -> None:
    def visit(passed: bool) -> VisitRecord:
        return _visit("16", None, passed=True) if passed else _visit("16", "transfer")

    pairs = [(True, False)] * won + [(False, True)] * lost + [(True, True)] * (n - won - lost)
    ctx.changed = [visit(a) for a, _ in pairs]
    ctx.unchanged = [visit(b) for _, b in pairs]


@when("the canaries are judged")
def judged(ctx: Ctx) -> None:
    ctx.result = canary_verdict(ctx.changed, ctx.unchanged)


@then(parsers.parse('they refuse the change, saying "{words}"'))
def refuse(ctx: Ctx, words: str) -> None:
    refused, text = ctx.result
    assert refused, ctx.result
    assert text == words, ctx.result


@then(parsers.parse('they let the change through, saying "{words}"'))
def through(ctx: Ctx, words: str) -> None:
    refused, text = ctx.result
    assert not refused, ctx.result
    assert text == words, ctx.result
