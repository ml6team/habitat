"""Step definitions for features/harness_ahead.feature (design note 165, B165.1 to B165.8).
Offline: the synthetic world's loops of the harness through the runner, with what the executor
was asked for recorded; and the pairing itself on a stand-in executor."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import VisitsReplayed
from habitat_core.lab import HarnessSpec
from habitat_core.lab_types import LabConfig, VisitTarget
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab_ahead import Ahead, play_ahead, replay_pair

from . import test_harness_loop_feature as step3
from .fake_services import copy_reference
from .test_harness_loop_feature import _names, _play

scenarios("harness_ahead.feature")

START = LabConfig(context="sha256:" + "a" * 64, harness=None)
CHANGED = LabConfig(context="sha256:" + "b" * 64, harness=None)


def targets(named: str) -> tuple[VisitTarget, ...]:
    return tuple(
        VisitTarget(
            scenario="survey", journey="", visit=0, store="telecom", task=task, run="r",
            episode=f"e-{task}", agent="kai",
        )
        for task in _names(named)
    )  # fmt: skip


@dataclass
class Played:
    """A stand-in executor: every replay asked of it, and an arm per configuration that names
    the configuration, the work, the task and the replay."""

    asked: list[tuple[tuple[LabConfig, ...], str]] = field(
        default_factory=list[tuple[tuple[LabConfig, ...], str]]
    )
    fails: str = ""

    def replay_visits(self, configs: Any, targets: Any, replays: int, work: str) -> Any:
        self.asked.append((tuple(configs), work))
        if self.fails and work.startswith("ahead-"):
            raise RuntimeError(self.fails)
        return tuple(
            tuple(
                tuple((config.context, work, t.task, n) for n in range(1, replays + 1))
                for t in targets
            )
            for config in configs
        )


@dataclass
class Ctx(step3.Ctx):
    ahead: Ahead = field(default_factory=Ahead)
    played: Played = field(default_factory=Played)
    pair: Any = None
    raised: str = ""


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


# --- The world and the spec ------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    step3.world(ctx)


@given(parsers.parse("a harness spec for {agents}"))
def spec(ctx: Ctx, agents: str) -> None:
    step3.spec(ctx, agents)


@given("the spec plays the arm without the change ahead")
def ahead(ctx: Ctx) -> None:
    ctx.harness = {**ctx.harness, "ahead": True}


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    step3.fixes(ctx)


@when(parsers.parse("it runs {count:d} harness loop"))
def runs(ctx: Ctx, count: int) -> None:
    _play(ctx, count)


# --- A loop's replays ------------------------------------------------------------------------


def _replays(ctx: Ctx, n: int, prefix: str) -> list[Any]:
    return [a for a in ctx.asked("replay_visits", n) if str(a[3]).startswith(prefix)]


@then(parsers.parse("no replay of loop {n:d} was played ahead"))
def none_ahead(ctx: Ctx, n: int) -> None:
    assert _replays(ctx, n, "ahead-") == []


@then(parsers.parse("loop {n:d}'s trial and held-out replays each played 2 configurations"))
def both_arms(ctx: Ctx, n: int) -> None:
    for prefix in ("trial-", "held-out-"):
        (asked,) = _replays(ctx, n, prefix)
        assert len(asked[0]) == 2


@then(parsers.parse("every replay ahead of loop {n:d} was asked for once"))
def once(ctx: Ctx, n: int) -> None:
    works = [a[3] for a in _replays(ctx, n, "ahead-")]
    assert works
    assert len(works) == len(set(works))


@then(
    parsers.parse(
        "loop {n:d} played ahead the trial's tasks and the held-out tasks with the loop's start "
        "configuration alone"
    )
)
def played_ahead(ctx: Ctx, n: int) -> None:
    records = {r.purpose: r for r in ctx.payloads(n, VisitsReplayed)}
    for prefix, purpose in (("ahead-trial-", "trial"), ("ahead-held-out-", "held_out")):
        (asked,) = _replays(ctx, n, prefix)
        configs, given_targets, replays, _ = asked
        assert len(configs) == 1
        (other,) = _replays(ctx, n, purpose.replace("_", "-") + "-")
        assert configs[0] != other[0][0], "the arm ahead plays the start, not the change"
        assert tuple(given_targets) == records[purpose].targets
        assert replays == len(records[purpose].unchanged[0])


@then("the replays ahead were asked for before the performance agent was asked for a change set")
def before_implement(ctx: Ctx) -> None:
    names = [name for name, _, ask in ctx.calls]
    works = [str(ask[3]) if name == "replay_visits" else "" for name, _, ask in ctx.calls]
    first_change = names.index("implement_change")
    for prefix in ("ahead-trial-", "ahead-held-out-"):
        assert next(i for i, w in enumerate(works) if w.startswith(prefix)) < first_change


@then(
    parsers.parse(
        "loop {n:d}'s trial and held-out replays each played 1 configuration, the changed one"
    )
)
def changed_alone(ctx: Ctx, n: int) -> None:
    records = {r.purpose: r for r in ctx.payloads(n, VisitsReplayed)}
    for prefix, purpose in (("trial-", "trial"), ("held-out-", "held_out")):
        (asked,) = _replays(ctx, n, prefix)
        assert list(asked[0]) == [records[purpose].candidate]


@then(parsers.parse("loop {n:d}'s trial and held-out records hold both arms, as many plays a side"))
def both_recorded(ctx: Ctx, n: int) -> None:
    records = {r.purpose: r for r in ctx.payloads(n, VisitsReplayed)}
    for purpose in ("trial", "held_out"):
        found = records[purpose]
        assert found.unchanged
        assert [len(t) for t in found.changed] == [len(t) for t in found.unchanged]
        assert all("ahead-" in v.episode for t in found.unchanged for v in t)
        assert not any("ahead-" in v.episode for t in found.changed for v in t)


@then(
    parsers.parse(
        "loop {n:d}'s result is \"adopted\" with both arms' counts on the trial and the held-out "
        "tasks, the pinned set's and a gain of 100 points"
    )
)
def result_whole(ctx: Ctx, n: int) -> None:
    step3.result_whole(ctx, n)


# --- The pairing itself ----------------------------------------------------------------------


@given(parsers.parse('replays played ahead for the targets "{named}" twice a side'))
def given_ahead(ctx: Ctx, named: str) -> None:
    play_ahead(ctx.ahead, ctx.played, START, targets(named), 2, "ahead-trial-1-abc")


@given(parsers.parse('replays ahead for the targets "{named}" that fail with "{why}"'))
def failing_ahead(ctx: Ctx, named: str, why: str) -> None:
    ctx.played.fails = why
    play_ahead(ctx.ahead, ctx.played, START, targets(named), 2, "ahead-trial-1-abc")


def _pair(ctx: Ctx, named: str, replays: int) -> None:
    for playing in ctx.ahead.arms:
        playing.arm.exception(timeout=5)
    before = len(ctx.played.asked)
    try:
        ctx.pair = replay_pair(
            ctx.ahead, ctx.played, CHANGED, START, targets(named), replays, "trial-0-xyz"
        )
    except RuntimeError as error:
        ctx.raised = str(error)
    ctx.played.asked = ctx.played.asked[before:]


@when(parsers.parse('a pair is replayed for the targets "{named}" twice a side'))
def pair_twice(ctx: Ctx, named: str) -> None:
    _pair(ctx, named, 2)


@when(parsers.parse('a pair is replayed for the targets "{named}" {replays:d} times a side'))
def pair_times(ctx: Ctx, named: str, replays: int) -> None:
    _pair(ctx, named, replays)


@then(parsers.re(r"the executor played (?P<count>\d+) configurations? for the pair"))
def configurations(ctx: Ctx, count: str) -> None:
    (asked,) = ctx.played.asked
    assert len(asked[0]) == int(count)
    assert asked[0][0] == CHANGED
    assert asked[1] == "trial-0-xyz"


@then("the pair's arm without the change is the replay played ahead")
def reads_ahead(ctx: Ctx) -> None:
    changed, unchanged = ctx.pair
    assert all(v[:2] == (CHANGED.context, "trial-0-xyz") for t in changed for v in t)
    assert all(v[:2] == (START.context, "ahead-trial-1-abc") for t in unchanged for v in t)
    assert [[v[2:] for v in t] for t in changed] == [[v[2:] for v in t] for t in unchanged]


@then(parsers.re(r'the pair\'s arm without the change holds replays? (?P<numbers>[\d, ]+) of '
                 r'"(?P<named>[^"]+)" played ahead'))  # fmt: skip
def reads_part(ctx: Ctx, numbers: str, named: str) -> None:
    _, unchanged = ctx.pair
    wanted = [int(n) for n in _names(numbers)]
    assert [[v[2:] for v in t] for t in unchanged] == [
        [(task, n) for n in wanted] for task in _names(named)
    ]
    assert all(v[:2] == (START.context, "ahead-trial-1-abc") for t in unchanged for v in t)


@then(parsers.parse('the pair fails with "{why}"'))
def pair_fails(ctx: Ctx, why: str) -> None:
    assert ctx.raised == why


# --- The spec --------------------------------------------------------------------------------


@then('a harness spec without ahead is written as it was before, and one with it holds "ahead"')
def digest_kept(ctx: Ctx) -> None:
    del ctx
    assert "ahead" not in HarnessSpec(agents=("kai",)).model_dump(mode="json")
    assert HarnessSpec(agents=("kai",), ahead=True).model_dump(mode="json")["ahead"] is True
