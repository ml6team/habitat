"""Step definitions for features/harness_check.feature (design note 162: B162.5, B162.6,
B162.11 to B162.18, B162.20). Offline: the synthetic world's loops of the harness through the
runner under `harness.check`, with what the executor was asked for recorded, a pinned replay
made to dip where a scenario says so, and a run stopped before a named call and run again."""

import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    AgentLoopFinished,
    CheckPlayed,
    CheckStarted,
    ExperimentRunEnded,
    LabStopped,
    Log,
    LoopChecked,
    PlaysRecorded,
    ReferenceRecorded,
    ScenariosRan,
)
from habitat_core.lab import CheckSpec
from habitat_core.lab_types import LabConfig, VisitVerdict
from habitat_core.plays import could_change, visit_verdicts
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    LabRunner,
    LoadedLab,
    lab_run_name,
    load_layers,
    spec_file,
)
from habitat_control.shell.lab_harness import clock_of
from habitat_control.shell.lab_scenarios import _broken_words, reference_of, source_record
from habitat_control.shell.lab_scenarios_synthetic import SyntheticScenariosExecutor

from . import test_harness_loop_feature as step3
from .fake_services import copy_reference, settings_for
from .harness_lab_support import LabSeen
from .test_closed_open_items_feature import Store
from .test_harness_loop_feature import BASE, NAME, QUIET, StoppedError, _names

scenarios("harness_check.feature")

FIX = (12.0, 0.0)
VISITS = {"Telco": "telecom", "Airline": "airline"}


@dataclass
class Dipping(LabSeen):
    """The recorder, with the gate's pinned replay made to dip where the scenario says so:
    one play of the changed arm fails."""

    dip: bool = False
    # B162.21: visits (`scenario`, `store`) that fail in every run of the processes, so a
    # world can hold a scenario with no readable visit; and what each run was asked to play.
    fails: frozenset[tuple[str, str]] = frozenset()
    only: list[tuple[str, tuple[str, ...] | None]] = field(
        default_factory=list[tuple[str, tuple[str, ...] | None]]
    )

    def for_agent(self, agent: str, store: str) -> "Dipping":
        return Dipping(
            self.inner.for_agent(agent, store), self.run, self.calls, self.stop, self.dip,
            self.fails, self.only,
        )  # fmt: skip

    def processes(self, config: Any, layout: str, work: str, *only: Any) -> Any:
        found = super().processes(config, layout, work, *only)
        self.only.append((work, tuple(only[0]) if only and only[0] is not None else None))
        if not self.fails or layout != "scenarios":
            return found
        journeys = tuple(
            journey.model_copy(
                update={
                    "outcome": "fail",
                    "visits": tuple(
                        v.model_copy(update={"outcome": "fail"})
                        if (journey.scenario, v.store) in self.fails else v
                        for v in journey.visits
                    ),
                }
            )
            if any((journey.scenario, v.store) in self.fails for v in journey.visits)
            else journey
            for journey in found.journeys
        )  # fmt: skip
        return replace(found, journeys=journeys)

    def replay_visits(self, *args: Any) -> Any:
        found = super().replay_visits(*args)
        work: str = args[3]
        if not self.dip or not work.startswith("pinned-") or work.count("-") < 2:
            return found
        arms = [list(arm) for arm in found]
        changed = [list(target) for target in arms[0]]
        changed[0][0] = changed[0][0].model_copy(update={"outcome": "fail"})
        arms[0] = [tuple(target) for target in changed]
        return tuple(tuple(arm) for arm in arms)


@dataclass
class Ctx(step3.Ctx):
    reference: int | None = 10
    dip: bool = False
    fails: frozenset[tuple[str, str]] = frozenset()
    only: list[tuple[str, tuple[str, ...] | None]] = field(
        default_factory=list[tuple[str, tuple[str, ...] | None]]
    )
    # The environment's record: other runs' logs, which a start's measurements are copied from.
    record: list[tuple[str, Log]] = field(default_factory=list[tuple[str, Log]])

    def loaded(self, seeds: list[int]) -> LoadedLab:
        data = yaml.safe_load(
            spec_file(self.root, "constitution", BASE).read_text(encoding="utf-8")
        )
        data["seeds"] = seeds
        data["baseline"] = None
        del data["layers"]["model"]
        data["harness"] = self.harness
        data.update({"plays": 3, "reference_plays": self.reference})
        path = spec_file(self.root, "constitution", NAME)
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.tmp / "runs")
        found = load_layers(
            path, NAME, models=settings.workspace.models, profile="workstation_fast"
        )
        assert isinstance(found, LoadedLab), found
        return found

    def check(self, n: int, kind: str) -> CheckPlayed:
        (found,) = [c for c in self.payloads(n, CheckPlayed) if c.kind == kind]
        return found

    def start(self, n: int) -> LabConfig:
        return next(r.config for r in self.payloads(n, ScenariosRan) if r.purpose == "start")

    def ended_on(self, n: int) -> LabConfig:
        found = source_record(self.logs[n - 1][1])
        assert found is not None
        return found.config

    def last_line(self) -> str:
        (ended,) = self.payloads(len(self.logs), LabStopped)
        return str(ended.text)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp=tmp_path, root=copy_reference(tmp_path))


def _play(ctx: Ctx, seeds: int | None = None, again: bool = False) -> None:
    lab = ctx.harness.get("lab")
    count = lab["max_loops"] * lab["max_experiment_runs"] if lab else seeds
    assert count is not None
    loaded = ctx.loaded(list(range(count)))
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        store = Store(ctx.root, ctx.tmp / "submitted", run_id, seed)
        for _ in range(2 if again else 1):
            inner = SyntheticScenariosExecutor(
                spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
                earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
                record_logs=tuple(ctx.record),
            )  # fmt: skip
            runner = LabRunner(
                store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
                executor=Dipping(  # type: ignore[arg-type]
                    inner, run_id, ctx.calls, ctx.stop, ctx.dip, ctx.fails, ctx.only
                ),
                synthetic=True, clock=time.time,
            )  # fmt: skip
            try:
                runner.run()
            except StoppedError:
                assert again, "a run stopped that was not asked to"
        logs.append((run_id, store.read()))
    ctx.logs = logs


def _works(ctx: Ctx, prefix: str, n: int | None = None) -> list[str]:
    return [work for work in ctx.asked("processes", n) if str(work).startswith(prefix)]


# --- The world and the spec ----------------------------------------------------------------------


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    step3.world(ctx)


@given(
    parsers.parse(
        "a harness spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    ctx.harness = {"agents": _names(agents), "check": {"plays": plays}}
    ctx.reference = n


@given("the spec has no check")
def no_check(ctx: Ctx) -> None:
    del ctx.harness["check"]
    ctx.reference = 3


@given(
    parsers.parse(
        "the lab agent chooses the moves, {loops:d} loops an experiment run and {runs:d} "
        "experiment runs"
    )
)
def lab(ctx: Ctx, loops: int, runs: int) -> None:
    ctx.harness["lab"] = {"max_loops": loops, "max_experiment_runs": runs}


def _fix(ctx: Ctx, agent: str, breaks: tuple[str, str] | None = None) -> None:
    ctx.world = replace(
        ctx.world,
        attempts={**QUIET, **ctx.world.attempts, (agent, "prompt"): FIX, (agent, "harness"): FIX},
        carried_breaks={**ctx.world.carried_breaks, **({agent: breaks} if breaks else {})},
    )


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    _fix(ctx, "kai")


@given(
    parsers.parse(
        "a context change for {agent} that fixes its class and breaks the {store}'s visit of "
        "the travel abroad"
    )
)
def fixes_and_breaks(ctx: Ctx, agent: str, store: str) -> None:
    _fix(ctx, agent.lower(), ("travel_abroad", VISITS[store]))


@given("the changed arm's pinned set dips within the margin")
def dips(ctx: Ctx) -> None:
    ctx.dip = True
    ctx.harness["pinned"] = {"margin": 0.5}


# --- Runs ----------------------------------------------------------------------------------------


@when(parsers.parse("it runs {count:d} checked harness loop"))
@when(parsers.parse("it runs {count:d} checked harness loops"))
def runs(ctx: Ctx, count: int) -> None:
    _play(ctx, count)


@when("the checked experiment plays its loops")
def plays(ctx: Ctx) -> None:
    _play(ctx)


@when(
    parsers.parse(
        "it runs {count:d} checked harness loops, stopped before the end check's second batch "
        "and run again"
    )
)
def stopped_in_check(ctx: Ctx, count: int) -> None:
    ctx.stop.append(("processes", f"processes-check-end-{count}-play4"))
    _play(ctx, count, again=True)
    assert not ctx.stop, "the run was never stopped"


@when(
    parsers.parse(
        "it runs {count:d} checked harness loops, stopped before the withdrawal's plays and "
        "run again"
    )
)
def stopped_in_revert(ctx: Ctx, count: int) -> None:
    ctx.stop.append(("processes", f"processes-check-end-{count}-without"))
    _play(ctx, count, again=True)
    assert not ctx.stop, "the run was never stopped"


# --- B162.5, B162.6, B162.20 ---------------------------------------------------------------------


@then(
    parsers.parse(
        "loop {n:d} played no run of the processes after its adoption and recorded no reference"
    )
)
def no_run_after(ctx: Ctx, n: int) -> None:
    assert not _works(ctx, "processes-after", n)
    assert not _works(ctx, "processes-check", n)
    assert not _works(ctx, "processes-baseline", n)
    assert not [r for r in ctx.payloads(n, ScenariosRan) if r.purpose in ("after", "repeat")]
    assert not ctx.payloads(n, ReferenceRecorded)
    assert not ctx.payloads(n, LoopChecked)


@then(
    parsers.parse(
        'loop {n:d}\'s result is "adopted", provisional, with every signal recorded and none fired'
    )
)
def provisional(ctx: Ctx, n: int) -> None:
    result = ctx.result(n).result
    assert (result.verdict, result.provisional) == ("adopted", True)
    assert [s.name for s in result.signals] == ["pinned", "lost", "handed", "stacked"]
    assert not any(s.fired for s in result.signals)
    assert all(s.read for s in result.signals)


@then(parsers.parse('loop {n:d}\'s result is "adopted" and not provisional'))
def not_provisional(ctx: Ctx, n: int) -> None:
    result = ctx.result(n).result
    assert (result.verdict, result.provisional) == ("adopted", False)
    assert result.gain_points == 100


@then(parsers.parse("loop {n:d}'s finding says {quotes}"))
def finding_says(ctx: Ctx, n: int, quotes: str) -> None:
    step3.finding_says(ctx, n, quotes)


@then(parsers.parse("loop {n:d} started from the configuration loop {m:d} adopted"))
def started_from(ctx: Ctx, n: int, m: int) -> None:
    assert ctx.start(n) == ctx.ended_on(m)
    assert ctx.start(n) != ctx.start(m)


@then(parsers.parse("loop {n:d} started from the experiment's start"))
def started_from_start(ctx: Ctx, n: int) -> None:
    assert ctx.start(n) == ctx.start(1)


@then("no check of the processes was played")
def no_check_played(ctx: Ctx) -> None:
    for n in range(1, len(ctx.logs) + 1):
        assert not ctx.payloads(n, CheckPlayed)
        assert not ctx.payloads(n, CheckStarted)
    assert not _works(ctx, "processes-check")


@then(parsers.parse("the last run's end says {quotes}"))
def last_says(ctx: Ctx, quotes: str) -> None:
    said, _, unsaid = quotes.partition(" and not ")
    line = ctx.last_line()
    for words in said.split('"')[1::2]:
        assert words in line, (words, line)
    for words in unsaid.split('"')[1::2]:
        assert words not in line, (words, line)


@then(
    parsers.parse(
        "loop {n:d} played a run of the processes after its adoption and was checked against "
        "the reference"
    )
)
def ran_after(ctx: Ctx, n: int) -> None:
    assert [r for r in ctx.payloads(n, ScenariosRan) if r.purpose == "after"]
    (checked,) = ctx.payloads(n, LoopChecked)
    assert not checked.reverted


def _earlier(ctx: Ctx, plays: int) -> None:
    # An experiment of before the note: its first adoption played the reference.
    earlier = Ctx(tmp=ctx.tmp / "earlier", root=ctx.root, reference=plays, fails=ctx.fails)
    earlier.tmp.mkdir()
    earlier.harness = {"agents": ["kai", "dev"]}
    earlier.world = ctx.world
    _fix(earlier, "kai")
    _play(earlier, 1)
    ((_, log),) = earlier.logs
    assert len(reference_of(log)) == plays
    ctx.record = [("exp-an-earlier-experiment-layers-s0", log)]


@given("the record holds a run of the same start with a reference of 3 plays")
def record_holds(ctx: Ctx) -> None:
    _earlier(ctx, 3)


@given("the record holds a run of the same start with a reference of 10 plays")
def record_holds_whole(ctx: Ctx) -> None:
    _earlier(ctx, 10)


@then(
    parsers.parse(
        "the end check played {played:d} more plays of the reference and copied {copied:d} "
        "from the record"
    )
)
def reference_topped_up(ctx: Ctx, played: int, copied: int) -> None:
    n = len(ctx.logs)
    assert len(_works(ctx, "processes-baseline", n)) == played
    assert len(reference_of(ctx.logs[n - 1][1])) == 1 + copied + played == 10
    copies = [p for p in ctx.payloads(n, PlaysRecorded) if p.source and "earlier" in p.source]
    assert [len(p.plays) for p in copies] == [copied]


# --- B162.12 to B162.16 --------------------------------------------------------------------------


@then(
    parsers.parse(
        "loop {n:d} played the end check on the configuration in effect, covering loop {m:d}"
    )
)
def end_check_played(ctx: Ctx, n: int, m: int) -> None:
    (started,) = ctx.payloads(n, CheckStarted)
    played = ctx.check(n, "end")
    assert (started.kind, started.covers, played.covers) == ("end", (m,), (m,))
    assert played.config == ctx.ended_on(m)
    assert not ctx.payloads(m, CheckPlayed)


@then(
    parsers.parse(
        "the reference's missing plays were played at once with the end check, {plays:d} in all"
    )
)
def reference_played(ctx: Ctx, plays: int) -> None:
    n = len(ctx.logs)
    works = [str(w) for w in ctx.asked("processes", n)]
    first = next(i for i, w in enumerate(works) if w.startswith("processes-baseline"))
    check = [i for i, w in enumerate(works) if w.startswith("processes-check-end")]
    # In flight together: no other run of the processes between the reference's and the
    # check's first batch.
    assert set(range(first, check[2] + 1)) <= {
        i for i, w in enumerate(works)
        if w.startswith(("processes-baseline", "processes-check-end"))
    }  # fmt: skip
    assert len(reference_of(ctx.logs[n - 1][1])) == plays
    assert ctx.check(n, "end").reference_plays == plays


@then(parsers.parse("the end check made loop {n:d} checked and reverted none"))
def made_checked(ctx: Ctx, n: int) -> None:
    played = ctx.check(len(ctx.logs), "end")
    assert (played.checked, played.reverted, played.broken) == ((n,), (), ())
    assert played.in_effect == played.config


@then(parsers.parse("loop {n:d}'s clock has a stage check"))
def clock_has_check(ctx: Ctx, n: int) -> None:
    clock = clock_of(ctx.logs[n - 1][1])
    assert clock is not None
    assert "check" in dict(clock.stages)
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert "check" in ended.finding.split("Minutes by stage:")[1]


def _final(ctx: Ctx) -> LabConfig:
    n = len(ctx.logs)
    (final,) = [r for r in ctx.payloads(n, ScenariosRan) if r.purpose == "checkpoint"]
    return final.config


@then("the chain's end played the final checkpoint on the adopted configuration")
def final_on_adopted(ctx: Ctx) -> None:
    assert _final(ctx) == ctx.ended_on(1)
    assert _final(ctx) != ctx.start(1)


@then(parsers.parse("the chain's end played the final checkpoint on loop {n:d}'s start"))
def final_on_start(ctx: Ctx, n: int) -> None:
    assert _final(ctx) == ctx.start(n)


@then(parsers.parse('a broken {store} visit of the process {scenario} reads "{words}"'))
def broken_line(ctx: Ctx, store: str, scenario: str, words: str) -> None:
    del ctx
    verdict = VisitVerdict(
        visit=f"{scenario}/{store}", before=8, before_plays=10, after=1, after_plays=5,
        p_lower=0.05, p_higher=1.0, verdict="broken",
    )  # fmt: skip
    line = _broken_words([verdict])
    assert line.startswith(f"{words.strip()}, 1 of 5 against 8 of 10"), line


@given("the spec's check plays its plays at once")
def at_once(ctx: Ctx) -> None:
    ctx.harness["check"] = {**ctx.harness["check"], "at_once": True}


@then("the end check played every journey 5 times in one batch")
def one_batch(ctx: Ctx) -> None:
    played = ctx.check(len(ctx.logs), "end")
    assert played.batches == (5,)
    assert len(played.plays) == 5
    assert all(len(play) == 3 for play in played.plays)
    assert all(v.after_plays == 5 for v in played.verdicts)


@then('a check spec without at once is written as it was before, and one with it holds "at_once"')
def check_digest_kept(ctx: Ctx) -> None:
    del ctx
    assert "at_once" not in CheckSpec().model_dump(mode="json")
    assert CheckSpec(at_once=True).model_dump(mode="json")["at_once"] is True


@then("the end check's first batch played every journey 3 times")
def first_batch(ctx: Ctx) -> None:
    played = ctx.check(len(ctx.logs), "end")
    assert played.batches[0] == 3
    assert all(len(play) == 3 for play in played.plays[:3])


@then("its second batch played only journeys with a visit whose verdict could still change")
def second_batch(ctx: Ctx) -> None:
    n = len(ctx.logs)
    played = ctx.check(n, "end")
    reference = reference_of(ctx.logs[n - 1][1])
    so_far = visit_verdicts(reference, played.plays[:3])
    again = {
        v.visit.partition("/")[0] for v in so_far
        if could_change(v.before, v.before_plays, v.after, v.after_plays, 5)
    }  # fmt: skip
    later = played.plays[3:]
    assert played.batches == ((3, 2) if again else (3,))
    assert all({j.scenario for j in play} == again for play in later)
    assert len(again) < 3, "the world's check was to leave a journey out"


@then("each visit's verdict holds the plays it had")
def plays_held(ctx: Ctx) -> None:
    played = ctx.check(len(ctx.logs), "end")
    counts: dict[str, int] = {}
    for play in played.plays:
        for journey in play:
            for visit in journey.visits:
                key = f"{journey.scenario}/{visit.store}"
                counts[key] = counts.get(key, 0) + 1
    assert {v.visit: v.after_plays for v in played.verdicts} == counts
    assert set(counts.values()) <= {3, 5}


def _numbers(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in _names(text))


@then(
    parsers.parse(
        "the end check in loop {n:d} covered loops {covers} and read the travel abroad's "
        "{store} visit broken"
    )
)
def end_broken(ctx: Ctx, n: int, covers: str, store: str) -> None:
    played = ctx.check(n, "end")
    assert played.covers == _numbers(covers)
    assert [v.visit for v in played.broken] == [f"travel_abroad/{VISITS[store]}"]
    assert (played.checked, played.reverted) == ((), ())


@then(
    parsers.parse(
        "loop {k:d} was withdrawn, and the broken visit's journey played again {plays:d} times "
        "without it"
    )
)
def withdrawn(ctx: Ctx, k: int, plays: int) -> None:
    n = len(ctx.logs)
    (repeat,) = [c for c in ctx.payloads(n, CheckPlayed) if c.kind == "repeat"]
    assert (repeat.withdrawn, repeat.reverted) == (k, (k,))
    assert repeat.config == ctx.start(k)
    assert repeat.batches == (plays,)
    assert all([j.scenario for j in play] == ["travel_abroad"] for play in repeat.plays)
    assert not repeat.broken


@then(
    parsers.parse(
        "loop {a:d} is checked, loop {b:d} reverted, and the configuration in effect is loop "
        "{c:d}'s start"
    )
)
def checked_and_reverted(ctx: Ctx, a: int, b: int, c: int) -> None:
    n = len(ctx.logs)
    checks = [p for p in ctx.payloads(n, CheckPlayed) if p.kind in ("end", "repeat")]
    assert {m for p in checks for m in p.checked} == {a}
    assert {m for p in checks for m in p.reverted} == {b}
    assert ctx.ended_on(n) == ctx.start(c)
    assert ctx.ended_on(n) != ctx.start(1)


@then("loop 1 is reverted and the configuration in effect is the experiment's start")
def all_reverted(ctx: Ctx) -> None:
    n = len(ctx.logs)
    checks = [p for p in ctx.payloads(n, CheckPlayed) if p.kind in ("end", "repeat")]
    assert {m for p in checks for m in p.reverted} == {1}
    assert not {m for p in checks for m in p.checked}
    assert ctx.ended_on(n) == ctx.start(1)
    assert not [r for r in ctx.payloads(n, ScenariosRan) if r.purpose == "checkpoint"]


@then(parsers.parse('the tracker agent was asked with the check\'s result, "{words}"'))
def tracker_told(ctx: Ctx, words: str) -> None:
    n = len(ctx.logs)
    asks = [a for a in ctx.asked("track_loop", n) if "check" in a.figures]
    (ask,) = asks
    assert words in str(ask.figures["check"])
    assert ask.result.verdict == "reverted"
    assert [entry["loop"] for entry in ask.figures["reverted_loops"]] == [1]


# --- B162.11 -------------------------------------------------------------------------------------


@then(parsers.parse('loop {n:d}\'s signals that fired are "{names}"'))
def signals_fired(ctx: Ctx, n: int, names: str) -> None:
    result = ctx.result(n).result
    assert ", ".join(s.name for s in result.signals if s.fired) == names
    assert result.pinned_with is not None
    assert result.pinned_without is not None
    assert result.pinned_with.passed < result.pinned_without.passed


@then(
    parsers.parse(
        "loop {n:d} played an early check on its configuration, covering loop {m:d}, and it "
        "reads none broken"
    )
)
def early_holds(ctx: Ctx, n: int, m: int) -> None:
    played = ctx.check(n, "early")
    assert (played.covers, played.checked, played.reverted, played.broken) == ((m,), (m,), (), ())
    assert [s.name for s in played.signals if s.fired] == ["pinned"]
    assert played.config == ctx.ended_on(n) != ctx.start(n)
    assert played.reference_plays == 10
    assert not ctx.payloads(n, LoopChecked)


@then(parsers.parse("loop {n:d} played no end check"))
def no_end_check(ctx: Ctx, n: int) -> None:
    assert not [c for c in ctx.payloads(n, CheckPlayed) if c.kind != "early"]
    assert not _works(ctx, "processes-check-end", n)


@then(
    parsers.parse(
        "loop {n:d} played an early check that read the travel abroad's {store} visit broken"
    )
)
def early_broken(ctx: Ctx, n: int, store: str) -> None:
    played = ctx.check(n, "early")
    assert [v.visit for v in played.broken] == [f"travel_abroad/{VISITS[store]}"]
    assert (played.checked, played.reverted) == ((), (n,))
    assert played.in_effect == ctx.start(n)
    (checked,) = ctx.payloads(n, LoopChecked)
    assert checked.reverted


@then(parsers.parse('loop {n:d}\'s result is "reverted" with no gain'))
def reverted(ctx: Ctx, n: int) -> None:
    result = ctx.result(n).result
    assert (result.verdict, result.gain_points, result.provisional) == ("reverted", 0.0, False)
    assert "reverted by an early check" in result.text
    (ended,) = ctx.payloads(n, AgentLoopFinished)
    assert ended.nothing_adopted


# --- B162.18 -------------------------------------------------------------------------------------


@then(parsers.parse("loop {n:d} recorded one start and one record of the end check"))
def once(ctx: Ctx, n: int) -> None:
    assert len(ctx.payloads(n, CheckStarted)) == 1
    assert len([c for c in ctx.payloads(n, CheckPlayed) if c.kind == "end"]) == 1
    assert len(ctx.payloads(n, AgentLoopFinished)) == 1


@then("the end check's plays were played once")
def end_plays_once(ctx: Ctx) -> None:
    n = len(ctx.logs)
    works = [str(w) for w in _works(ctx, f"processes-check-end-{n}-play", n)]
    assert works
    assert len(works) == len(set(works))


# --- Under the lab agent -------------------------------------------------------------------------


@then(
    parsers.parse(
        "experiment run {run:d} ended in loop {n:d} with a check that reads none broken, "
        "{checked:g} checked points and {provisional:g} provisional"
    )
)
def run_ended(ctx: Ctx, run: int, n: int, checked: float, provisional: float) -> None:
    (ended,) = [e for e in ctx.payloads(n, ExperimentRunEnded) if e.experiment_run == run]
    assert "none broken" in ended.check
    assert (ended.gain_points, ended.provisional_points, ended.reverted) == (
        checked, provisional, (),
    )  # fmt: skip
    assert "provisional" not in ended.rate
    played = ctx.check(n, "end")
    assert played.experiment_run == run


@then(
    parsers.parse(
        "loop {n:d}'s ask of the lab agent for a later move names no check to play, skip or size"
    )
)
def no_check_move(ctx: Ctx, n: int) -> None:
    asks = ctx.asked("choose", n)
    assert asks
    for ask in asks:
        assert not any("check" in move.move for move in ask.legal)


@then(
    parsers.parse(
        "loop {n:d}'s first ask of the lab agent says loop {m:d}'s adoption has no check yet"
    )
)
def ask_says_unchecked(ctx: Ctx, n: int, m: int) -> None:
    ask = ctx.asked("choose", n)[0]
    said = " ".join(ask.position)
    want = "no check of the processes has covered yet (their gains are provisional)"
    assert f"{want}: learning loops {m}" in said


@then(parsers.parse("experiment run {run:d}'s end says no adoption was left uncovered"))
def nothing_uncovered(ctx: Ctx, run: int) -> None:
    ended = next(
        e for n in range(1, len(ctx.logs) + 1) for e in ctx.payloads(n, ExperimentRunEnded)
        if e.experiment_run == run
    )  # fmt: skip
    assert ended.check == "no end check: no adoption was left uncovered"


# --- B162.21 to B162.24: only the scenarios that hold a readable visit ---------------------------

CANCELLED = "cancelled_trip"
RELIABLE = frozenset(
    {
        ("shopping_trip", "airline"),
        (CANCELLED, "banking_knowledge"),
        ("travel_abroad", "airline"),
        ("travel_abroad", "telecom"),
    }
)


@given("the start fails the cancelled trip's Bank visit in every run of the processes")
def bank_fails(ctx: Ctx) -> None:
    ctx.fails = frozenset({(CANCELLED, "banking_knowledge")})


@given("the start fails every visit it passes reliably in every run of the processes")
def reliable_fail(ctx: Ctx) -> None:
    ctx.fails = RELIABLE


def _asked_only(ctx: Ctx, prefix: str) -> list[tuple[str, ...] | None]:
    return [only for work, only in ctx.only if work.startswith(prefix)]


def _scenarios_played(played: CheckPlayed, since: int = 0) -> set[str]:
    return {j.scenario for play in played.plays[since:] for j in play}


@then("the end check played no reference and no journey of the cancelled trip")
def end_leaves_out(ctx: Ctx) -> None:
    n = len(ctx.logs)
    assert not _works(ctx, "processes-baseline", n)
    played = ctx.check(n, "end")
    assert played.plays
    assert CANCELLED not in _scenarios_played(played)
    asked = _asked_only(ctx, f"processes-check-end-{n}")
    assert asked
    assert all(only is not None and CANCELLED not in only for only in asked), asked


@then(parsers.parse("the early check of loop {n:d} played no journey of the cancelled trip"))
def early_leaves_out(ctx: Ctx, n: int) -> None:
    played = ctx.check(n, "early")
    assert played.plays
    assert CANCELLED not in _scenarios_played(played)
    asked = _asked_only(ctx, f"processes-check-early-{n}")
    assert asked
    assert all(only is not None and CANCELLED not in only for only in asked), asked
    assert not _works(ctx, "processes-baseline", n)


@then(
    parsers.parse(
        'the cancelled trip\'s visits read "not readable" in the end check, with {plays} plays'
    )
)
@then(
    parsers.parse(
        'the cancelled trip\'s visits read "not readable" in the end check, with {plays} play'
    )
)
def cancelled_not_readable(ctx: Ctx, plays: str) -> None:
    played = ctx.check(len(ctx.logs), "end")
    mine = [v for v in played.verdicts if v.visit.startswith(f"{CANCELLED}/")]
    assert len(mine) == 3, played.verdicts
    want = 0 if plays == "no" else int(plays)
    assert [(v.verdict, v.readable, v.after_plays) for v in mine] == [
        ("not_readable", False, want)
    ] * 3
    assert len(played.verdicts) == 7


@then(parsers.parse('the end check\'s line says "{words}"'))
def end_line_says(ctx: Ctx, words: str) -> None:
    assert words in ctx.check(len(ctx.logs), "end").text


@then(parsers.parse('the end check played no run of the processes and reads "{line}"'))
def end_plays_nothing(ctx: Ctx, line: str) -> None:
    n = len(ctx.logs)
    assert not _works(ctx, "processes-check", n)
    assert not _works(ctx, "processes-baseline", n)
    played = ctx.check(n, "end")
    assert (played.plays, played.batches, played.text) == ((), (), line)
    assert len(played.verdicts) == 7
    assert not any(v.readable for v in played.verdicts)


@then("the end check made no loop checked and reverted none")
def none_checked(ctx: Ctx) -> None:
    played = ctx.check(len(ctx.logs), "end")
    assert (played.covers, played.checked, played.reverted, played.broken) == ((1,), (), (), ())
    assert played.in_effect == played.config
    assert not [c for c in ctx.payloads(len(ctx.logs), CheckPlayed) if c.kind == "repeat"]


@then(parsers.parse("loop {n:d}'s early check played no run of the processes"))
def early_plays_nothing(ctx: Ctx, n: int) -> None:
    assert not _works(ctx, "processes-check", n)
    played = ctx.check(n, "early")
    assert (played.plays, played.checked, played.reverted, played.broken) == ((), (), (), ())
    assert [s.name for s in played.signals if s.fired] == ["pinned"]
    assert not ctx.payloads(n, LoopChecked)


@then(parsers.parse('loop {n:d}\'s result is "adopted" and still provisional'))
def still_provisional(ctx: Ctx, n: int) -> None:
    result = ctx.result(n).result
    assert (result.verdict, result.provisional) == ("adopted", True)
    assert result.gain_points == 100


@then("the reference's missing plays held every scenario")
def reference_whole(ctx: Ctx) -> None:
    n = len(ctx.logs)
    asked = _asked_only(ctx, "processes-baseline")
    assert len(asked) == 9
    assert all(only is None for only in asked)
    assert all(len(play) == 3 for play in reference_of(ctx.logs[n - 1][1]))


@then("no later play of the end check holds a journey of the cancelled trip")
def later_leave_out(ctx: Ctx) -> None:
    played = ctx.check(len(ctx.logs), "end")
    assert CANCELLED not in _scenarios_played(played, 3)


@then("the repeat's verdicts name only the visits of the travel abroad")
def repeat_names(ctx: Ctx) -> None:
    (played,) = [c for c in ctx.payloads(len(ctx.logs), CheckPlayed) if c.kind == "repeat"]
    assert played.verdicts
    assert all(v.visit.startswith("travel_abroad/") for v in played.verdicts)
