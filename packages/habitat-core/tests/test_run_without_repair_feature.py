"""Step definitions for features/run_without_repair.feature (design note 159 §6, §8)."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.classes import (
    candidate_digest,
    pinned_tasks,
    pinned_verdict,
    replay_episode,
    replay_key,
)
from habitat_core.events import ChainResumed, ChainStopped, LabStopped, Log
from habitat_core.experiment_memory import after_resume, resumed, standing_stop
from habitat_core.lab import LabSpec, lab_state, load_lab_spec
from habitat_core.lab_types import (
    AgentPieces,
    LabConfig,
    LocatedTurn,
    VisitFailure,
    VisitRecord,
)
from habitat_core.scenarios import replay_verdict
from habitat_core.scenarios_report import scenarios_report

from .lab_logs import add

scenarios("../features/run_without_repair.feature")


@dataclass
class Ctx:
    spec: dict[str, Any] = field(default_factory=dict[str, Any])
    loaded: Any = None
    episode: str = ""
    work: str = ""
    configs: list[LabConfig] = field(default_factory=list[LabConfig])
    changed: list[VisitRecord] = field(default_factory=list[VisitRecord])
    unchanged: list[VisitRecord] = field(default_factory=list[VisitRecord])
    plays: list[VisitRecord] = field(default_factory=list[VisitRecord])
    result: Any = None
    log: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


# --- B159.1: the spec ----------------------------------------------------------------------------


def _spec(**classes: Any) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "layers",
        "subject": "scenarios",
        "seeds": [0, 1, 2],
        "chain": True,
        "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        "classes": {"agents": ["kai"], **classes},
    }


@given(parsers.parse("a classes spec for kai whose pinned {name} is {value}"))
def pinned_field(ctx: Ctx, name: str, value: str) -> None:
    ctx.spec = _spec(pinned={name: float(value) if "." in value else int(value)})


@given(parsers.parse("a classes spec for kai with a pinned set and {replays:d} canary replays"))
def pinned_and_canaries(ctx: Ctx, replays: int) -> None:
    ctx.spec = _spec(pinned={}, canary_replays=replays)


@given("a classes spec for kai with a plain pinned set")
def pinned_plain(ctx: Ctx) -> None:
    ctx.spec = _spec(pinned={})


@when("it is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = load_lab_spec(ctx.spec, "classes.yaml")


@then(parsers.parse('it is refused, naming "{name}"'))
def refused(ctx: Ctx, name: str) -> None:
    assert not isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert any(name in p.path for p in ctx.loaded), ctx.loaded


@then(
    parsers.parse(
        "it loads with a pinned set of {plays:d} plays, at least {least:d} passed, {replays:d} "
        "replays and a margin of {margin:f}"
    )
)
def loads_pinned(ctx: Ctx, plays: int, least: int, replays: int, margin: float) -> None:
    assert isinstance(ctx.loaded, LabSpec), ctx.loaded
    assert ctx.loaded.classes is not None
    found = ctx.loaded.classes.pinned
    assert found is not None
    got = (found.plays, found.least, found.replays, found.margin)
    assert got == (plays, least, replays, margin)


# --- B159.6: a replay's episode id ---------------------------------------------------------------


@given(
    parsers.parse(
        'the replay of arm {arm:d}, target "{place}" and number {n:d} under work "{work}"'
    )
)
def a_replay(ctx: Ctx, arm: int, place: str, n: int, work: str) -> None:
    ctx.work = work
    ctx.episode = replay_episode(work, arm, place, n, "0a1b2c")


@then(
    parsers.parse(
        'its episode id read back under that work gives arm {arm:d}, target "{place}" and '
        "number {n:d}"
    )
)
def read_back(ctx: Ctx, arm: int, place: str, n: int) -> None:
    assert replay_key(ctx.episode, ctx.work) == (arm, place, n)


@then(parsers.parse('read back under work "{work}" it gives nothing'))
def other_work(ctx: Ctx, work: str) -> None:
    assert replay_key(ctx.episode, work) is None


@then(parsers.parse('the episode id "{episode}" read back under that work gives nothing'))
def other_episode(ctx: Ctx, episode: str) -> None:
    assert replay_key(episode, ctx.work) is None


@given("two configurations that differ in one agent's context")
def two_configs(ctx: Ctx) -> None:
    def config(context: str) -> LabConfig:
        return LabConfig(agents={"kai": AgentPieces(context=context, harness="h")})

    ctx.configs = [config("sha256:" + "a" * 64), config("sha256:" + "b" * 64)]


@then("their digests differ, and each is 8 hex characters the same every time")
def digests(ctx: Ctx) -> None:
    first, second = (candidate_digest(c) for c in ctx.configs)
    assert first != second
    assert first == candidate_digest(ctx.configs[0])
    assert len(first) == 8
    assert all(c in "0123456789abcdef" for c in first)


# --- B159.4, B159.5, B159.10, B159.11: the verdict ------------------------------------------------


def _visit(outcome: str, seconds: float, n: int, *, to_person: bool = False) -> VisitRecord:
    failure = (
        VisitFailure(agent="kai", turn=LocatedTurn(kind="transfer", action=3, turn=7))
        if to_person
        else None
    )
    return VisitRecord(
        store="telecom", task="t", agent="kai", episode=f"e{n}-{outcome}", run="r",
        outcome=outcome, seconds=seconds, failure=failure,  # type: ignore[arg-type]
    )  # fmt: skip


def _pairs(
    ctx: Ctx, n: int, won: int, lost: int, both: int, mine: float, theirs: float,
    other_mine: float, other_theirs: float,
) -> None:  # fmt: skip
    shapes = ["PF"] * won + ["FP"] * lost + ["PP"] * both + ["FF"] * (n - won - lost - both)
    ctx.changed = [
        _visit("pass" if s[0] == "P" else "fail", mine if s == "PP" else other_mine, i)
        for i, s in enumerate(shapes)
    ]
    ctx.unchanged = [
        _visit("pass" if s[1] == "P" else "fail", theirs if s == "PP" else other_theirs, i)
        for i, s in enumerate(shapes)
    ]


@given(
    parsers.parse(
        "replays of {n:d} where the change won {won:d} pairs, lost {lost:d} and both passed "
        "{both:d}, the pairs both passed at {mine:d} s with the change and {theirs:d} s without"
    )
)
def pairs_plain(ctx: Ctx, n: int, won: int, lost: int, both: int, mine: int, theirs: int) -> None:
    _pairs(ctx, n, won, lost, both, mine, theirs, mine, theirs)


@given(
    parsers.parse(
        "replays of {n:d} where the change won {won:d} pairs, lost {lost:d} and both passed "
        "{both:d}, the pairs both passed at {mine:d} s with the change and {theirs:d} s without, "
        "and every other replay with the change at {other_mine:d} s against {other_theirs:d} s"
    )
)
def pairs_other(
    ctx: Ctx, n: int, won: int, lost: int, both: int, mine: int, theirs: int, other_mine: int,
    other_theirs: int,
) -> None:  # fmt: skip
    _pairs(ctx, n, won, lost, both, mine, theirs, other_mine, other_theirs)


@given(
    parsers.parse(
        "replays of {n:d} where the change won {won:d} pairs, lost {lost:d} and both passed "
        "{both:d}, every replay with the change at {mine:d} s against {theirs:d} s"
    )
)
def pairs_every(ctx: Ctx, n: int, won: int, lost: int, both: int, mine: int, theirs: int) -> None:
    _pairs(ctx, n, won, lost, both, mine, theirs, mine, theirs)


@given(
    parsers.parse(
        "{mine:d} failed replays with the change and {theirs:d} without ended with the case "
        "handed to a person"
    )
)
def handed(ctx: Ctx, mine: int, theirs: int) -> None:
    def mark(visits: list[VisitRecord], count: int) -> list[VisitRecord]:
        left = count
        marked: list[VisitRecord] = []
        for n, v in enumerate(visits):
            if v.outcome != "pass" and left:
                marked.append(_visit("fail", v.seconds or 0, n, to_person=True))
                left -= 1
            else:
                marked.append(v)
        assert left == 0
        return marked

    ctx.changed = mark(ctx.changed, mine)
    ctx.unchanged = mark(ctx.unchanged, theirs)


@when(parsers.parse("they are judged for the {route} route with a margin of {margin:f}"))
def judged(ctx: Ctx, route: str, margin: float) -> None:
    ctx.result = replay_verdict(ctx.changed, ctx.unchanged, route, margin=margin)  # type: ignore[arg-type]


@then(parsers.parse('the change is not adopted, and the words read "{words}"'))
def not_adopted(ctx: Ctx, words: str) -> None:
    assert not ctx.result.adopted
    assert ctx.result.text == words


@then(parsers.parse('the change is adopted, and the words read "{words}"'))
def adopted(ctx: Ctx, words: str) -> None:
    assert ctx.result.text == words
    assert ctx.result.adopted


@then(
    parsers.parse(
        "the verdict counts {both:d} pairs both passed, at {mine:d} s with the change and "
        "{theirs:d} s without"
    )
)
def counts_both(ctx: Ctx, both: int, mine: int, theirs: int) -> None:
    assert ctx.result.both_passed == both
    assert (ctx.result.seconds_with, ctx.result.seconds_without) == (mine, theirs)


@then(
    parsers.parse(
        "the verdict counts {mine:d} hand-overs to a person with the change and {theirs:d} without"
    )
)
def counts_people(ctx: Ctx, mine: int, theirs: int) -> None:
    assert (ctx.result.to_person_with, ctx.result.to_person_without) == (mine, theirs)


# --- B159.3, B159.12, B159.13, B159.15: the pinned set --------------------------------------------


@given("plays where task a passed 4 of 4, task b 3 of 4, task c 2 of 4 and task d 0 of 4")
def plays(ctx: Ctx) -> None:
    for task, passed in (("a", 4), ("b", 3), ("c", 2), ("d", 0)):
        for n in range(4):
            ctx.plays.append(
                VisitRecord(
                    store="telecom",
                    task=task,
                    agent="kai",
                    episode=f"{task}{n}",
                    run="r",
                    outcome="pass" if n < passed else "fail",
                )
            )


@when(parsers.parse("the pinned set of at least {least:d} passes is read"))
def pinned_read(ctx: Ctx, least: int) -> None:
    ctx.result = pinned_tasks(ctx.plays, least)


@then("tasks a and b are pinned")
def pinned_ab(ctx: Ctx) -> None:
    assert ctx.result == ("a", "b")


@given(
    parsers.parse(
        "pinned replays that passed {mine:d} of {n:d} with the change and {theirs:d} of {m:d} "
        "without"
    )
)
def pinned_replays(ctx: Ctx, mine: int, n: int, theirs: int, m: int) -> None:
    ctx.changed = [_visit("pass" if i < mine else "fail", 300, i) for i in range(n)]
    ctx.unchanged = [_visit("pass" if i < theirs else "fail", 300, i) for i in range(m)]


@when(parsers.parse("the pinned set is judged with a margin of {margin:f}"))
def pinned_judged(ctx: Ctx, margin: float) -> None:
    ctx.result = pinned_verdict(ctx.changed, ctx.unchanged, margin)


@then(parsers.parse('it refuses the change, saying "{words}"'))
def pinned_refuses(ctx: Ctx, words: str) -> None:
    assert ctx.result == (True, words)


@then(parsers.parse('it lets the change through, saying "{words}"'))
def pinned_lets(ctx: Ctx, words: str) -> None:
    assert ctx.result == (False, words)


# --- B159.47: a later deadline continues a chain -------------------------------------------------


def _ended(log: Log, text: str) -> Log:
    return add(log, LabStopped(layer=None, reason="done", step=0, text=text))


@given("a run that recorded the chain's stop for its deadline, and ended")
def stopped_run(ctx: Ctx) -> None:
    text = "the chain stops for the deadline (2026-12-11T06:00:00Z): 10 minutes are left"
    log = add((), ChainStopped(loop=3, reason="deadline", text=text, loops=2, minutes_left=10.0))
    ctx.log = _ended(log, text)


@when(parsers.parse('the run records that the chain is resumed under the deadline "{until}"'))
def resume(ctx: Ctx, until: str) -> None:
    ctx.log = add(
        ctx.log,
        ChainResumed(loop=3, until=until, text=f"learning loop 3 fits under the deadline {until}"),
    )


@when("the run records that the chain stops because no agent is open, and ends")
def stops_again(ctx: Ctx) -> None:
    text = "the chain stops: no agent is open"
    log = add(ctx.log, ChainStopped(loop=3, reason="no_open_agent", text=text, loops=2))
    ctx.log = _ended(log, text)


@then("the run is finished, and its standing stop is the deadline's")
def finished_deadline(ctx: Ctx) -> None:
    assert lab_state(ctx.log).finished is not None
    stop = standing_stop(ctx.log)
    assert stop is not None
    assert stop.reason == "deadline"
    assert resumed(ctx.log) is None
    assert after_resume(ctx.log) == ctx.log


@then("the run is not finished, it has no standing stop, and its report names no stop")
def not_finished(ctx: Ctx) -> None:
    assert lab_state(ctx.log).finished is None
    assert standing_stop(ctx.log) is None
    assert scenarios_report(ctx.log).chain is None


@then(parsers.parse('the deadline in force is "{until}"'))
def in_force(ctx: Ctx, until: str) -> None:
    found = resumed(ctx.log)
    assert found is not None
    assert found.until == until
    assert scenarios_report(ctx.log).until == until


@then("what it records after the resume is counted from the resume")
def counted(ctx: Ctx) -> None:
    assert after_resume(ctx.log) == ()
    # The stop and the end it recorded before stay in its log, as a record.
    assert [e.payload.type for e in ctx.log] == ["ChainStopped", "LabStopped", "ChainResumed"]


@then("the run is finished, and its standing stop is the one after the resume")
def finished_again(ctx: Ctx) -> None:
    assert lab_state(ctx.log).finished is not None
    stop = standing_stop(ctx.log)
    assert stop is not None
    assert stop.reason == "no_open_agent"
    assert len(after_resume(ctx.log)) == 2
