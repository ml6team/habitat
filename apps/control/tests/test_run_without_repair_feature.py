"""Step definitions for features/run_without_repair.feature (design note 159 §6, §8). Offline:
the synthetic world's class loops through the runner, stopped and run again on one store."""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from habitat_core.classes import candidate_digest
from habitat_core.events import (
    AttemptProposed,
    ClassNamed,
    LabStepped,
    LoopPlanned,
    PinnedSetRecorded,
    ScreenRan,
    SurveyRecorded,
    VisitsReplayed,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import LabRunner, StepFailedError, lab_run_name
from habitat_control.shell.lab_scenarios_synthetic import (
    ScenarioWorld,
    SyntheticScenariosExecutor,
)

from .fake_services import copy_reference
from .test_class_loops_feature import NAME, QUIET, Ctx, Seen, Store, _run, _survey_log

scenarios("run_without_repair.feature")


class StoppedError(RuntimeError):
    """The stand-in for a service that stops mid-replays."""


@dataclass
class Flaky(Seen):
    """`Seen`, with replays that stop once and a screen that is counted."""

    stops: list[int] = field(default_factory=lambda: [0])

    def for_agent(self, agent: str, store: str) -> "Flaky":
        return Flaky(self.inner.for_agent(agent, store), self.calls, self.leaky, agent, self.stops)

    def replay_visits(self, *args: Any) -> Any:
        work = args[3]
        if self.stops[0] and work.startswith("held-out-"):
            self.stops[0] -= 1
            raise StoppedError(work)
        return super().replay_visits(*args)

    def screen(self, ask: Any) -> Any:
        self.calls.setdefault("screens", []).append(ask)
        return self.inner.screen(ask)


@dataclass
class More:
    stops: int = 0
    seen: Flaky | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


@pytest.fixture
def more() -> More:
    return More()


def _once(ctx: Ctx, more: More, data: Path) -> None:
    """One loop of the spec's first seed on the store at `data`, with the flaky executor."""
    loaded = ctx.loaded(1)
    seed = loaded.spec.seeds[0]
    run_id = lab_run_name(NAME, seed, simulated=True)
    inner = SyntheticScenariosExecutor(
        spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world, named_logs=ctx.named_logs
    )
    if more.seen is None:
        more.seen = Flaky(inner, ctx.calls, ctx.leaky, None, [more.stops])
    store = Store(ctx.root, data, run_id, seed)
    runner = LabRunner(
        store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
        executor=more.seen,  # type: ignore[arg-type]
        synthetic=True,
    )  # fmt: skip
    try:
        runner.run()
    finally:
        ctx.logs = [(run_id, store.read())]


# --- The worlds and specs ------------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts=QUIET)


@given("a context change for Dev that fixes its class on every task")
def fixes_class(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts={**QUIET, ("dev", "prompt"): (12.0, 0.0)})


@given("a context change for Dev that fixes its class and breaks the tasks it passed")
def breaks_pinned(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(attempts={**QUIET, ("dev", "prompt"): (12.0, -12.0)})


@given(
    "a world where the tasks Dev's survey passed fail when played again, and a context change "
    "fixes its class"
)
def nothing_pinned(ctx: Ctx) -> None:
    ctx.world = ScenarioWorld(
        attempts={**QUIET, ("dev", "prompt"): (12.0, 0.0)}, pinned_lean={"dev": -6.0}
    )


def _agents(text: str) -> list[str]:
    return [a.strip() for a in text.split(",")]


@given(parsers.parse("a class spec for {agents} with a pinned set"))
def pinned_spec(ctx: Ctx, agents: str) -> None:
    ctx.classes = {"agents": _agents(agents), "pinned": {}}


@given(
    parsers.parse(
        'a class spec for {agents} with a pinned set that measures the change of "{name}" again'
    )
)
def change_from(ctx: Ctx, agents: str, name: str) -> None:
    ctx.classes = {
        "agents": _agents(agents), "pinned": {}, "change_from": name, "survey_from": name,
    }  # fmt: skip


@given("a service that stops at the step's first replays")
def stops(more: More) -> None:
    more.stops = 1


@given(parsers.parse('a run that surveyed dev and kai, named "{name}"'))
def named_survey(ctx: Ctx, name: str) -> None:
    ctx.named_logs[name] = _survey_log(ctx, ["dev", "kai"])
    ctx.classes = {}


@given(parsers.parse('a run that named Dev\'s class and proposed a change for it, named "{name}"'))
def named_change(ctx: Ctx, name: str) -> None:
    """An earlier class loop for Dev under note 158's spec, whose log is the named run's."""
    ctx.classes = {"agents": ["dev"]}
    _run(ctx, 1)
    log = ctx.logs[0][1]
    assert any(isinstance(e.payload, ClassNamed) for e in log)
    assert any(
        isinstance(e.payload, AttemptProposed) and e.payload.candidate is not None for e in log
    )
    ctx.named_logs[name] = log
    ctx.calls.clear()
    ctx.classes = {}


# --- Running -------------------------------------------------------------------------------------


@when("the loop runs, stops, and is run again")
def runs_twice(ctx: Ctx, more: More) -> None:
    data = ctx.tmp / "runs-stopped"
    with pytest.raises(StoppedError):
        _once(ctx, more, data)
    assert not [p for p in ctx.payloads(1, LabStepped) if p.layer == "prompt"]
    _once(ctx, more, data)


@when(parsers.parse("it runs {count:d} class loop"))
@when(parsers.parse("it runs {count:d} class loops"))
def runs(ctx: Ctx, count: int) -> None:
    _run(ctx, count)


@when("it runs 1 class loop and fails")
def runs_failing(ctx: Ctx) -> None:
    with pytest.raises(StepFailedError) as raised:
        _run(ctx, 1)
    ctx.failed = raised.value.text


# --- B159.9, B159.7 ------------------------------------------------------------------------------


@then("the learners were asked once and the screen once")
def asked_once(ctx: Ctx) -> None:
    assert len(ctx.calls["asks"]) == 1, ctx.calls["asks"]
    assert len(ctx.calls["screens"]) == 1


def _context_step(ctx: Ctx, loop: int = 1) -> LabStepped:
    stepped = [s for s in ctx.payloads(loop, LabStepped) if s.layer == "prompt"]
    assert len(stepped) == 1, stepped
    return stepped[0]


@then("the context step was adopted, its screen's verdict the recorded one")
def adopted_from_record(ctx: Ctx) -> None:
    step = _context_step(ctx)
    assert step.outcome == "promoted", step.reasons
    screens = [s for s in ctx.payloads(1, ScreenRan) if s.chosen]
    assert len(screens) == 1
    recorded = screens[0].verdict
    assert recorded is not None
    assert step.screen is not None
    assert step.screen.reason == recorded.reason
    assert (step.screen.wins, step.screen.losses, step.screen.route) == (
        recorded.wins, recorded.losses, recorded.route,
    )  # fmt: skip
    assert step.screen.points == screens[0].points
    assert len([p for p in ctx.payloads(1, AttemptProposed) if p.candidate is not None]) == 1


@then("the held-out and pinned replays were asked under works that end in the candidate's digest")
def works_named(ctx: Ctx) -> None:
    held = next(r for r in ctx.payloads(1, VisitsReplayed) if r.purpose == "held_out")
    digest = candidate_digest(held.candidate)
    works = sorted(args[3] for args in ctx.calls["replays"] if len(args[0]) == 2)
    assert works == [f"held-out-{held.step}-{digest}", f"pinned-{held.step}-{digest}"], works
    assert re.fullmatch(r"[0-9a-f]{8}", digest)


# --- B159.12 to B159.15, B159.3: the pinned set ---------------------------------------------------


@then(
    "Dev's survey-passed tasks 10, 11 and 12 were each played 4 times on the start's configuration"
)
def pinned_played(ctx: Ctx) -> None:
    plays = [args for args in ctx.calls["replays"] if args[3] == "pinned-dev"]
    assert len(plays) == 1
    configs, targets, replays, _ = plays[0]
    assert len(configs) == 1
    assert replays == 4
    assert [t.task for t in targets] == ["10", "11", "12"]
    survey = next(s for s in ctx.payloads(1, SurveyRecorded) if s.agent == "dev")
    assert {v.task for v in survey.visits if v.outcome == "pass"} == {"10", "11", "12"}


@then("Dev's pinned set is tasks 10, 11 and 12, recorded once with every play")
def pinned_recorded(ctx: Ctx) -> None:
    found = [p for p in ctx.payloads(1, PinnedSetRecorded) if p.agent == "dev"]
    assert len(found) == 1
    assert found[0].pinned == ("10", "11", "12")
    assert found[0].tasks == ("10", "11", "12")
    assert [len(plays) for plays in found[0].plays] == [4, 4, 4]
    assert found[0].source is None


@then("loop 2 recorded each agent's pinned set from loop 1's run and played none")
def pinned_copied(ctx: Ctx) -> None:
    first = {p.agent: p for p in ctx.payloads(1, PinnedSetRecorded)}
    second = {p.agent: p for p in ctx.payloads(2, PinnedSetRecorded)}
    assert set(first) == set(second) == {"dev", "kai"}
    for agent, record in second.items():
        assert record.pinned == first[agent].pinned
        assert record.source == ctx.logs[0][0]
    played = [a for a in ctx.calls["replays"] if a[3].startswith("pinned-") and len(a[0]) == 1]
    assert len(played) == 2


@then(
    "loop 1 replayed its held-out tasks and its three pinned tasks 2 times a side, and no "
    "canary task"
)
def pinned_replayed(ctx: Ctx) -> None:
    replayed = {r.purpose: r for r in ctx.payloads(1, VisitsReplayed)}
    assert set(replayed) == {"held_out", "pinned"}
    pinned = replayed["pinned"]
    assert [t.task for t in pinned.targets] == ["10", "11", "12"]
    assert [len(t) for t in pinned.changed] == [2, 2, 2]
    assert [len(t) for t in pinned.unchanged] == [2, 2, 2]


@then("the screen's canary decisions were at pinned tasks")
def canaries_pinned(ctx: Ctx) -> None:
    named = ctx.payloads(1, ClassNamed)[-1].failure_class
    assert named.canaries
    assert set(named.canaries) <= {"10", "11", "12"}


@then("the context step was adopted, its reasons giving the pinned set's passes")
def adopted_pinned(ctx: Ctx) -> None:
    step = _context_step(ctx)
    assert step.outcome == "promoted", step.reasons
    said = " ".join(step.reasons)
    assert "on its held-out tasks:" in said
    assert "on its pinned set: passed 6 of 6 with the change, 6 of 6 without" in said, said
    assert "canaries" not in said


@then(
    "the context step was not adopted, its reasons saying its pinned set fell more than the margin"
)
def pinned_refused(ctx: Ctx) -> None:
    step = _context_step(ctx)
    assert step.outcome == "not_confirmed", step.outcome
    said = " ".join(step.reasons)
    assert "on its pinned set: passed 0 of 6 with the change, 6 of 6 without" in said, said
    assert "more than 0.15 lower: not adopted" in said


@then(parsers.parse("Dev's pinned set is empty, and the context step's reasons say \"{words}\""))
def pinned_empty(ctx: Ctx, words: str) -> None:
    found = [p for p in ctx.payloads(1, PinnedSetRecorded) if p.agent == "dev"]
    assert len(found) == 1
    assert found[0].pinned == ()
    assert found[0].tasks == ("10", "11", "12")
    assert ctx.payloads(1, ClassNamed)[-1].failure_class.canaries
    step = _context_step(ctx)
    assert words in " ".join(step.reasons), step.reasons
    assert step.outcome == "promoted", step.reasons
    assert [r.purpose for r in ctx.payloads(1, VisitsReplayed)] == ["held_out"]


# --- B159.16, B159.2: a recorded change measured again --------------------------------------------


@then("no planner, learner or screen was asked")
def nobody_asked(ctx: Ctx) -> None:
    assert not ctx.calls.get("plans")
    assert not ctx.calls.get("asks")
    assert not ctx.payloads(1, ScreenRan)


@then(parsers.parse('the loop recorded the class and the change of "{name}", each with its source'))
def copied(ctx: Ctx, name: str) -> None:
    theirs = ctx.named_logs[name]
    their_class = next(e.payload for e in theirs if isinstance(e.payload, ClassNamed))
    their_change = [
        e.payload for e in theirs
        if isinstance(e.payload, AttemptProposed) and e.payload.candidate is not None
    ][-1]  # fmt: skip
    mine = ctx.payloads(1, ClassNamed)
    assert len(mine) == 1
    assert mine[0].source == name
    assert mine[0].failure_class.held_out == their_class.failure_class.held_out
    assert mine[0].failure_class.statement == their_class.failure_class.statement
    proposed = ctx.payloads(1, AttemptProposed)
    assert len(proposed) == 1
    assert proposed[0].source == name
    assert proposed[0].candidate == their_change.candidate
    assert ctx.payloads(1, LoopPlanned)


@then(
    "the context step was adopted on its held-out replays, its reasons saying the change was copied"
)
def adopted_copied(ctx: Ctx) -> None:
    step = _context_step(ctx)
    assert step.outcome == "promoted", step.reasons
    said = " ".join(step.reasons)
    assert "the change of sim-earlier, measured again" in said, said
    assert "on its held-out tasks:" in said
    assert "on its pinned set:" in said
    assert step.screen is None


@then(
    parsers.parse('it failed saying "{name}" recorded no class for Dev, and nothing was replayed')
)
def no_class(ctx: Ctx, name: str) -> None:
    assert f'"{name}" recorded no class for Dev' in ctx.failed, ctx.failed
    assert not ctx.calls.get("replays")
