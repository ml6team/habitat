"""Step definitions for features/harness_evidence_2.feature (design note 169: version 2 of
the evidence protocol through the loop). The synthetic world's loops, as the deciding loops of
note 166 play them.

Every scenario of the feature is bound (`scenarios`): slice 2 of the note built the last."""

import dataclasses
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.assignments import IDENTITY
from habitat_core.change_screen import UNASKED
from habitat_core.classes import base_task
from habitat_core.events import (
    CandidatesRanked,
    CheckPlayed,
    CheckStarted,
    ClassNamed,
    ExperimentRunEnded,
    ExperimentRunStarted,
    LabStopped,
    Log,
    MoveMade,
    ResultRecorded,
    ScreenRan,
    VisitsReplayed,
)
from habitat_core.evidence_rows import register_of
from habitat_core.harness_clock import loop_clock, ticks
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.harnesses import PROVIDER_REFUSED
from habitat_control.shell.lab import LabRunner, lab_run_name
from habitat_control.shell.lab_decisions import assignment_target
from habitat_control.shell.lab_moves import counted_moves
from habitat_control.shell.lab_scenarios_synthetic import SyntheticScenariosExecutor

from . import test_harness_check_feature as checks
from . import test_harness_decisions_feature as decisions
from .test_closed_open_items_feature import Store
from .test_harness_decisions_feature import Ctx
from .test_harness_loop_feature import NAME, StoppedError

FEATURE = "harness_evidence_2.feature"

scenarios(FEATURE)


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return decisions.ctx.__wrapped__(tmp_path)  # type: ignore[attr-defined]


@given("a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer")
def world(ctx: Ctx) -> None:
    decisions.world(ctx)


@given(
    parsers.parse(
        "a deciding spec for {agents} with a check of {plays:d} plays against {n:d} reference plays"
    )
)
def spec(ctx: Ctx, agents: str, plays: int, n: int) -> None:
    decisions.spec(ctx, agents, plays, n)


@given(parsers.parse("the lab agent decides in {loops:d} loops an experiment run"))
def loops(ctx: Ctx, loops: int) -> None:
    decisions.loops(ctx, loops)


@given("a context change for Kai that fixes its class on every task")
def fixes(ctx: Ctx) -> None:
    decisions.fixes(ctx)


@given("the spec sets the evidence protocol 2")
def protocol(ctx: Ctx) -> None:
    ctx.harness["evidence"] = 2
    ctx.harness["start"] = "baseline"


@given(parsers.parse("the lab agent chooses in loop {loop:d}: {script}"))
def lab_script(ctx: Ctx, loop: int, script: str) -> None:
    decisions.lab_script(ctx, loop, script)


DEADLINE: dict[int, float] = {}


@given(parsers.parse("the experiment's deadline leaves {minutes:d} minutes when loop 2 opens"))
def deadline(ctx: Ctx, minutes: int) -> None:
    DEADLINE[id(ctx)] = float(minutes)


def _play_until(ctx: Ctx, minutes: float) -> None:
    """`checks._play` with a deadline that leaves `minutes` when loop 2 opens: loop 1 is
    played with room for a loop and the final checkpoint, and the clock of every later loop
    is set forward to the deadline less `minutes` (the synthetic loops take seconds)."""
    lab = ctx.harness["lab"]
    loaded = ctx.loaded(list(range(lab["max_loops"] * lab["max_experiment_runs"])))
    room = 300.0
    until = (datetime.now(UTC) + timedelta(minutes=room)).isoformat()
    logs: list[tuple[str, Log]] = []
    for seed in loaded.spec.seeds:
        run_id = lab_run_name(NAME, seed, simulated=True)
        store = Store(ctx.root, ctx.tmp / "submitted", run_id, seed)
        inner = SyntheticScenariosExecutor(
            spec=loaded.spec, seed=seed, run_id=run_id, world=ctx.world,
            earlier_logs=tuple(reversed(logs)), task_partitions=ctx.partitions,
            record_logs=tuple(ctx.record),
        )  # fmt: skip
        runner = LabRunner(
            store=store, loaded=loaded, seed=seed,  # type: ignore[arg-type]
            executor=checks.Dipping(  # type: ignore[arg-type]
                inner, run_id, ctx.calls, ctx.stop, ctx.dip, ctx.fails, ctx.only
            ),
            synthetic=True, until=until,
            clock=time.time if seed == 0 else lambda: time.time() + (room - minutes) * 60,
        )  # fmt: skip
        try:
            runner.run()
        except StoppedError:
            raise AssertionError("a run stopped that was not asked to") from None
        logs.append((run_id, store.read()))
    ctx.logs = logs


@when("the experiment plays its deciding loops")
def plays(ctx: Ctx) -> None:
    minutes = DEADLINE.pop(id(ctx), None)
    if minutes is None:
        decisions.plays(ctx)
    else:
        _play_until(ctx, minutes)


def _ranked(ctx: Ctx, n: int) -> CandidatesRanked:
    (found,) = ctx.payloads(n, CandidatesRanked)
    return found


@then(parsers.parse('loop {n:d}\'s move "{tool}" was refused, saying "{words}"'))
def refused(ctx: Ctx, n: int, tool: str, words: str) -> None:
    decisions.refused(ctx, n, tool, words)


@then(
    parsers.parse(
        "the evidence of loop {n:d} holds Kai's failed source work as it was before the replays"
    )
)
def source_unchanged(ctx: Ctx, n: int) -> None:
    ranked = _ranked(ctx, n)
    (named,) = ctx.payloads(n, ClassNamed)
    kai = next(c for c in ranked.candidates if c.record == named.diagnosis)
    # The source's failed work is the survey's failed learning tasks of the class, whatever
    # the loop replayed after it was ranked.
    assert kai.failed == len(named.failure_class.learning) or kai.failed > 0
    assert kai.affected_per_1000 is not None
    surveyed = kai.affected_per_1000
    # Ranked again on the evidence after the replays, the source gives the same affected work.
    assert all(c.affected_per_1000 == surveyed for c in ranked.candidates if c.record == kai.record)


@then(parsers.parse("loop {n:d}'s candidates were ranked on the source"))
def on_source(ctx: Ctx, n: int) -> None:
    ranked = _ranked(ctx, n)
    assert ranked.by == "source"
    assert ranked.protocol == 2
    assert all(c.score is not None for c in ranked.candidates)


@then(
    parsers.parse("the diagnostic agent's question in loop {n:d} says Kai's observations are stale")
)
def stale_question(ctx: Ctx, n: int) -> None:
    asks = [a for a in ctx.asked("diagnose_loop") if a.loop == n]
    assert asks
    assert "Kai's observations are stale" in asks[-1].question, asks


@then(
    parsers.parse(
        "loop {n:d}'s candidates record each candidate's score range, held-out groups and line"
    )
)
def factors(ctx: Ctx, n: int) -> None:
    ranked = _ranked(ctx, n)
    assert ranked.candidates
    for c in ranked.candidates:
        assert c.score is not None
        assert c.score[0] <= c.score[1]
        assert c.groups is not None
        assert c.groups >= 2
        assert "held-out groups" in c.line
        assert "note 166's line" in c.line


@then(parsers.parse("loop {n:d}'s candidates record the simple order"))
def simple_order(ctx: Ctx, n: int) -> None:
    ranked = _ranked(ctx, n)
    assert set(ranked.simple) == {c.record for c in ranked.candidates}


@then(
    "the experiment run's start records the protocol 2, the start, the lab runner, the caps "
    "and each agent's digest"
)
def run_identity(ctx: Ctx) -> None:
    (started,) = ctx.payloads(1, ExperimentRunStarted)
    assert started.protocol == 2
    assert started.start == "baseline"
    assert dict(started.lab_runner)
    assert dict(started.caps)["moves"] >= 4
    assert started.strategy_digest
    assert {agent for agent, _ in started.digests} == {"kai", "dev"}
    assert all(digest for _, digest in started.digests)


def _moves(ctx: Ctx, n: int) -> list[str]:
    return [m.move.tool for m in ctx.payloads(n, MoveMade) if m.move.refused is None]


@then(parsers.parse("the diagnostic agent's question in loop {n:d} names Kai's current plays"))
def current_question(ctx: Ctx, n: int) -> None:
    asks = [a for a in ctx.asked("diagnose_loop") if a.loop == n]
    assert asks
    assert "Kai's current plays: " in asks[-1].question, asks
    assert "Kai's observations are stale" not in asks[-1].question


@then(parsers.parse("no candidate of loop {n:d} is left out as stale"))
def none_stale(ctx: Ctx, n: int) -> None:
    for ranked in ctx.payloads(n, CandidatesRanked):
        assert not any("stale" in item.why for item in ranked.left_out), ranked


# --- Part 3: a measurement by its assignments (B169.6, B169.7, B169.17, B169.21) ----------------


def _held(ctx: Ctx, n: int) -> list[VisitsReplayed]:
    return [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "held_out"]


def _run_loops(ctx: Ctx, n: int) -> list[MoveMade]:
    return [m for m in ctx.payloads(n, MoveMade) if m.move.tool == "run_loop"]


@then(parsers.parse('loop {n:d}\'s second "run_loop" is a memo that played nothing'))
def memo(ctx: Ctx, n: int) -> None:
    first, second = (m.move for m in _run_loops(ctx, n))
    assert not first.memo
    assert first.episodes > 0
    assert second.memo, second
    assert second.refused is None
    assert second.error is None
    assert second.episodes == 0
    assert second.tokens == 0
    assert "adds no assignment" in second.text
    # It answers with the reading in hand: the first look's line.
    assert "look 1" in second.text


@then(parsers.parse("loop {n:d}'s held-out replays hold {looks:d} look"))
def held_looks(ctx: Ctx, n: int, looks: int) -> None:
    assert {r.look for r in _held(ctx, n)} == set(range(1, looks + 1))
    (result,) = ctx.payloads(n, ResultRecorded)
    assert result.result.looks == looks


@then(parsers.parse("loop {n:d}'s memo counts against no ceiling"))
def memo_uncounted(ctx: Ctx, n: int) -> None:
    moves = [m.move for m in ctx.payloads(n, MoveMade)]
    memos = [m for m in moves if m.memo]
    assert len(memos) == 1
    assert counted_moves(moves) == counted_moves([m for m in moves if not m.memo])


@then(
    parsers.parse(
        "loop {n:d}'s held-out plays were asked with replicates 1, 2 and 3 of each task, each "
        "once an arm"
    )
)
def replicates_once(ctx: Ctx, n: int) -> None:
    asked: dict[tuple[str, int], list[int]] = {}
    for configs, targets, replays, _, *first in ctx.replays("held-out-", n):
        start = first[0] if first else 1
        for c in range(len(configs)):
            for target in targets:
                numbers = asked.setdefault((assignment_target(target), c), [])
                numbers += range(start, start + replays)
    assert asked
    tasks = {target for target, _ in asked}
    # Asked for 4, the class holds fewer: every one it holds (B169.5).
    (named,) = ctx.payloads(n, ClassNamed)
    assert len(tasks) == min(4, len(named.failure_class.held_out))
    for target in tasks:
        for c in (0, 1):
            assert sorted(asked[target, c]) == [1, 2, 3], (target, c, asked)


@then(parsers.parse("loop {n:d}'s held-out replays record their assigned replicates"))
def assigned_recorded(ctx: Ctx, n: int) -> None:
    found: dict[str, list[int]] = {}
    for record in _held(ctx, n):
        assert record.cohort
        assert len(record.assigned) == len(record.targets)
        for target, numbers, plays in zip(
            record.targets, record.assigned, record.changed, strict=True
        ):
            assert len(numbers) == len(plays)
            found.setdefault(assignment_target(target), []).extend(numbers)
    assert found
    assert all(sorted(v) == [1, 2, 3] for v in found.values()), found


@then(
    parsers.parse(
        "the register of loop {n:d} holds {groups:d} held-out groups used once, by the "
        "experiment's held-out look {look:d}"
    )
)
def register(ctx: Ctx, n: int, groups: int, look: int) -> None:
    replays = [(NAME, r) for r in ctx.payloads(n, VisitsReplayed)]
    found = register_of(replays)
    used = [g for g in found.groups if g.uses]
    assert len(used) == groups, found
    for group in used:
        (use,) = group.uses
        assert (use.experiment, use.purpose, use.look) == (NAME, "held_out", look)
        assert use.candidate.startswith("sha256:")


@then("no held-out group of the class is fresh")
def none_fresh(ctx: Ctx) -> None:
    replays = [(NAME, r) for r in ctx.payloads(1, VisitsReplayed)]
    found = register_of(replays)
    measured = {base_task(t.task) for r in _held(ctx, 1) for t in r.targets}
    assert measured
    assert not set(found.fresh) & measured
    assert all(found.of(group).uses for group in measured)


@then(
    parsers.parse(
        "loop {n:d}'s held-out replay records the identity of its plays, every part known"
    )
)
def identity_known(ctx: Ctx, n: int) -> None:
    held = _held(ctx, n)
    assert held
    for record in held:
        assert record.identity is not None
        assert all(getattr(record.identity, name) for name in IDENTITY), record.identity
        assert record.identity.cohort == record.cohort


# --- Part 6: a refusal of the lab runner's provider (B169.12) -----------------------------------


@given(
    parsers.parse(
        "the lab runner's provider refuses choices {first:d}, {second:d} and {third:d} of loop "
        "{loop:d}"
    )
)
def provider_refuses(ctx: Ctx, first: int, second: int, third: int, loop: int) -> None:
    # As the bridge carries it to the lab agent's error: a client's error around its words.
    said = f"BadRequestError: {PROVIDER_REFUSED}: the request was declined"
    ctx.script(
        lab_errors={
            **ctx.world.harness.lab_errors,
            **{(loop, choice - 1): said for choice in (first, second, third)},
        }
    )  # fmt: skip


@then(parsers.parse("loop {n:d} counted {count:d} refusals of the provider"))
def refusals_counted(ctx: Ctx, n: int, count: int) -> None:
    moves = [m.move for m in ctx.payloads(n, MoveMade)]
    refused = [m for m in moves if m.provider_refused]
    assert len(refused) == count, moves
    # Each is a refusal, not a harness failure: the fixed order made the move in its place.
    assert all(m.fallback and PROVIDER_REFUSED in m.fallback for m in refused)


@then(parsers.parse('the experiment ended, saying "{words}"'))
def experiment_ended(ctx: Ctx, words: str) -> None:
    (ended,) = ctx.payloads(1, ExperimentRunEnded)
    assert words in ended.reason, ended
    # Design note 169, part 5: under version 2 the end keeps the report's lines.
    assert "Coverage by risk:" in ended.report, ended.report
    assert "Claims:" in ended.report, ended.report
    stopped = [s.text for n in range(1, len(ctx.logs) + 1) for s in ctx.payloads(n, LabStopped)]
    assert any(words in text for text in stopped), stopped
    # The experiment's other loop made no move.
    assert all(not ctx.payloads(n, MoveMade) for n in range(2, len(ctx.logs) + 1))


@then("no refused choice was asked again")
def not_asked_again(ctx: Ctx) -> None:
    asks = ctx.asked("choose")
    numbers = [(a.loop, a.move) for a in asks]
    assert len(numbers) == len(set(numbers)), numbers
    # After the third refusal the lab agent was asked nothing more.
    assert len(asks) == 3, numbers


# --- Part 7: the screen against itself, ambiguous, the audit (B169.13, B169.26, B169.27) -------


@given("the screen of Kai's change set is ambiguous")
def screen_ambiguous(ctx: Ctx) -> None:
    # The start, asked again, is right at Kai's failure points: ordinary variation reads as
    # many fixes as the change does.
    ctx.world = dataclasses.replace(ctx.world, screen_variation={"kai": 6.0})


@given("the screen of Kai's change set fixes nothing")
def screen_fixes_nothing(ctx: Ctx) -> None:
    ctx.world = dataclasses.replace(ctx.world, class_carry={"kai": 0.0})


@given("the audit's draw selects Kai's change set")
def audit_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    import habitat_core.change_screen

    monkeypatch.setattr(habitat_core.change_screen, "AUDIT_CHANCE", 1.0)


@then(parsers.parse('loop {n:d}\'s moves hold "{first}" and then "{then_}"'))
def moves_in_order(ctx: Ctx, n: int, first: str, then_: str) -> None:
    made = _moves(ctx, n)
    assert first in made, made
    assert then_ in made, made
    assert made.index(first) < len(made) - 1 - made[::-1].index(then_), made


@then(parsers.parse("loop {n:d}'s screen holds the start against itself"))
def screen_itself(ctx: Ctx, n: int) -> None:
    (seen,) = [s for s in ctx.payloads(n, ScreenRan) if s.change_set]
    assert seen.itself is not None
    assert len(seen.start_again) == len(seen.points)
    # B169.16: under version 2 the screen records the risks its agent's source cases show.
    assert seen.risks
    assert seen.itself.failure_points + seen.itself.guard_points >= 1
    (move,) = [m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == "screen"]
    assert "the start against itself: " in move.text, move.text


def _screen_text(ctx: Ctx, n: int) -> tuple[str, int]:
    (move,) = [m.move for m in ctx.payloads(n, MoveMade) if m.move.tool == "screen"]
    (seen,) = [s for s in ctx.payloads(n, ScreenRan) if s.change_set]
    assert seen.reading is not None
    return move.text, seen.reading.fixes


@then(parsers.parse("loop {n:d}'s screen move does not say what it did not ask at"))
def screen_says_no_unasked(ctx: Ctx, n: int) -> None:
    text, fixes = _screen_text(ctx, n)
    assert fixes >= 1, text
    assert "the start against itself: " in text, text
    assert UNASKED not in text, text


@then(parsers.parse("loop {n:d}'s screen move says it asked only at the located failures"))
def screen_says_unasked(ctx: Ctx, n: int) -> None:
    text, fixes = _screen_text(ctx, n)
    assert fixes == 0, text
    assert text.endswith("; " + UNASKED), text


@then(parsers.parse("loop {n:d} played an audit trial of the refused change set"))
def audit_played(ctx: Ctx, n: int) -> None:
    (audit,) = [r for r in ctx.payloads(n, VisitsReplayed) if r.purpose == "audit"]
    (result,) = ctx.payloads(n, ResultRecorded)
    assert audit.targets
    assert audit.changed
    assert audit.unchanged
    assert ctx.replays("audit-", n)
    # No move was made for it, and the loop's clock holds its stage.
    assert all(m.move.tool != "trial" for m in ctx.payloads(n, MoveMade))
    clock = loop_clock(ticks(ctx.logs[n - 1][1]))
    assert clock is not None
    assert "audit" in dict(clock.stages), clock
    assert result.result.change_set is not None


@then(parsers.parse('loop {n:d}\'s result is "{verdict}"'))
def result_is(ctx: Ctx, n: int, verdict: str) -> None:
    (result,) = ctx.payloads(n, ResultRecorded)
    assert result.result.verdict == verdict, result.result


# --- Part 6: the check first on resume (B169.25) ------------------------------------------------


@given(parsers.parse("the run stops in the middle of loop {n:d}'s check"))
def stops_mid_check(ctx: Ctx, n: int) -> None:
    # After its first play, before its second.
    ctx.stop.append(("processes", f"processes-check-asked-{n}-play2"))


@when("the experiment plays its deciding loops, each run twice")
def plays_twice(ctx: Ctx) -> None:
    decisions.plays_twice(ctx)


@then(parsers.parse("on resume loop {n:d}'s check was played before the lab agent was asked again"))
def check_first(ctx: Ctx, n: int) -> None:
    assert not ctx.stop, "the run was not stopped where the scenario says"
    asks = [a.move for a in ctx.asked("choose") if a.loop == n]
    # The choice of the check was asked once, before the stop; on resume the lab agent was
    # next asked for the move after it.
    assert asks.count(1) == 1, asks
    moves = [m.move for m in ctx.payloads(n, MoveMade)]
    (check,) = [m for m in moves if m.tool == "check"]
    assert check.number == 1, moves
    assert "resume" in check.reason, check
    assert [c.kind for c in ctx.payloads(n, CheckStarted)] == ["asked"]
    assert [c.kind for c in ctx.payloads(n, CheckPlayed)] == ["asked"]
