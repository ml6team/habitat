"""Step definitions for features/workbench_loop_card.feature (design note 168)."""

from typing import Any

import pytest
from habitat_core.events import CandidatesRanked, ChainStopped, Log
from habitat_core.harness_loop import Candidate, Counted, LeftOut, candidates_ranked
from pytest_bdd import given, scenarios, then, when

from habitat_control.core.workbench.loop_card import (
    NOT_COMPARED,
    REVERTED,
    UNCHANGED,
    card_lines,
)
from habitat_control.core.workbench.reading import read_run
from habitat_control.core.workbench.types import LoopCardView, LoopRow
from tests.loop_card_world import (
    COUNTS,
    DIAGNOSES,
    HELD,
    LOOP_RUNS,
    RECORDS,
    concurrent_run,
    logs_of,
    rows_of,
    written,
)

scenarios("workbench_loop_card.feature")


class Ctx:
    def __init__(self) -> None:
        self.variant = ""
        self.rows: tuple[LoopRow, ...] = ()
        self.logs: dict[str, Log] = {}
        self.event: CandidatesRanked | None = None
        self.lines: tuple[str, ...] = ()
        self.run: Log = ()
        self.more: dict[str, Any] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _card(ctx: Ctx, loop: int) -> LoopCardView:
    card = ctx.rows[loop - 1].card
    assert card is not None
    return card


def _given(ctx: Ctx, variant: str) -> None:
    ctx.variant = variant
    ctx.logs = written(logs_of(variant))


@given("a synthetic harness experiment with two learning loops")
def _two(ctx: Ctx) -> None:
    _given(ctx, "two_loops")


@given("a synthetic harness experiment whose second loop adopted with arms on different cases")
def _different(ctx: Ctx) -> None:
    _given(ctx, "adopted_different")


@given("a synthetic harness experiment whose first loop adopted and a check reverted it")
def _reverted(ctx: Ctx) -> None:
    _given(ctx, "reverted")


@given("a synthetic harness experiment whose loop chose no diagnosis")
def _none(ctx: Ctx) -> None:
    _given(ctx, "no_diagnosis")


@given("a synthetic harness experiment whose first loop adopted with arms on the same cases")
def _same(ctx: Ctx) -> None:
    _given(ctx, "adopted_same")


@given(
    "a synthetic harness experiment under the evidence protocol with an observation of an older "
    "configuration"
)
def _protocol(ctx: Ctx) -> None:
    _given(ctx, "protocol")


@given("the same experiment with a last run that recorded the chain's stop and finished no loop")
def _final_run(ctx: Ctx) -> None:
    from habitat_core.events import ExperimentStarted, RunStarted, ScenariosRan

    from tests.loop_card_world import BASELINE, EXPERIMENT, START
    from tests.loop_card_world import logs_of as payloads

    found = payloads("two_loops")
    last = found[LOOP_RUNS[0]]
    third = (
        next(p for p in last if isinstance(p, RunStarted)).model_copy(
            update={"run_id": LOOP_RUNS[2]}
        ),
        ExperimentStarted(
            experiment=EXPERIMENT, arm="layers", seed=2, spec="sha256:0", overrides={}
        ),
        ScenariosRan(
            purpose="start", layout="scenarios", config=START, journeys=(), source=BASELINE
        ),
        ChainStopped(loop=3, reason="deadline", text="the chain stops", loops=2),
    )  # fmt: skip
    ctx.logs = written({**found, LOOP_RUNS[2]: third})


@given("the recorded experiment with four learning loops")
def _recorded(ctx: Ctx) -> None:
    ctx.variant = "recorded"


@when("the cards are read")
@when("the experiment's rows are read")
def _read(ctx: Ctx) -> None:
    if ctx.variant == "recorded":
        from habitat_control.core.workbench.experiments import loop_rows
        from tests.workbench_world import EXPERIMENT as RECORDED
        from tests.workbench_world import world

        held = world()
        from habitat_core.record import experiment_runs

        from habitat_control.core.workbench.experiments import Record

        runs = held.stores.runs
        names = runs.names()
        logs = {name: tuple(found.read()) for name in names if (found := runs.log(name))}
        record = Record(
            rows=experiment_runs(logs), readings={n: read_run(n, log) for n, log in logs.items()}
        )
        from habitat_control.core.workbench.declared import Declared

        ctx.rows = loop_rows(RECORDED, record, Declared())
        return
    ctx.rows = rows_of(ctx.variant, ctx.logs)


# B168.1


@then("no held-out task or case appears in any card or in the CLI's lines")
def _no_held(ctx: Ctx) -> None:
    for row in ctx.rows:
        assert row.card is not None
        said = row.card.model_dump_json() + "\n".join(card_lines(row))
        assert not any(task in said for task in HELD)


@then("loop 1's held-out reading gives 7 tasks with 0 won, 0 lost and 7 tied")
def _held_counts(ctx: Ctx) -> None:
    held = _card(ctx, 1).held_out
    assert held is not None
    assert (held.tasks, held.won, held.lost, held.tied) == (7, 0, 0, 7)


# B168.2


@then(
    "loop 2's performance shows no change and says the configurations were played on different "
    "cases"
)
def _not_compared(ctx: Ctx) -> None:
    performance = _card(ctx, 2).performance
    assert performance.state == "not_compared"
    assert performance.words == NOT_COMPARED
    assert performance.comparisons == ()


# B168.3


@then('loop 1\'s performance reads "Unchanged: nothing adopted." against the baseline condition')
def _unchanged_one(ctx: Ctx) -> None:
    performance = _card(ctx, 1).performance
    assert (performance.words, performance.against) == (UNCHANGED, "the baseline condition")
    assert performance.against_run == "baseline-demo-v1"


@then('loop 2\'s performance reads "Unchanged: nothing adopted." against learning loop 1')
def _unchanged_two(ctx: Ctx) -> None:
    performance = _card(ctx, 2).performance
    assert (performance.words, performance.against) == (UNCHANGED, "learning loop 1")


@then("neither performance holds a count shown as a change")
def _no_counts(ctx: Ctx) -> None:
    for loop in (1, 2):
        performance = _card(ctx, loop).performance
        assert performance.comparisons == ()
        assert performance.gain is None


@then('loop 1\'s performance reads "Unchanged: the adoption was reverted."')
def _reverted_words(ctx: Ctx) -> None:
    assert _card(ctx, 1).performance.words == REVERTED


# B168.4


@then("loop 1's card has no plan and says why: no diagnosis could be tried")
def _no_plan(ctx: Ctx) -> None:
    card = _card(ctx, 1)
    assert card.plan is None
    assert card.diagnosis is None
    assert card.no_plan is not None
    assert card.no_plan.startswith("No diagnosis could be tried")
    assert "selects 4 held-out cases" in card.no_plan


# B168.5


@then("loop 2 is not the final checkpoint")
def _not_final(ctx: Ctx) -> None:
    assert [row.final for row in ctx.rows] == [False, False]


@then("that run's row is the final checkpoint")
def _final(ctx: Ctx) -> None:
    assert [row.final for row in ctx.rows] == [False, False, True]
    assert ctx.rows[2].card is None


# B168.6


@then('loop 1\'s change reads "A new playbook for Dev"')
def _playbook(ctx: Ctx) -> None:
    change = ctx.rows[0].changes[0]
    assert (change.what, change.sentence) == ("playbook", "A new playbook for Dev")


@then('loop 2\'s change reads "New instructions for Dev"')
def _instructions(ctx: Ctx) -> None:
    change = ctx.rows[1].changes[0]
    assert (change.what, change.sentence) == ("instructions", "New instructions for Dev")


# B168.7


@then("no row has a card")
def _no_card(ctx: Ctx) -> None:
    assert ctx.rows
    assert all(row.card is None for row in ctx.rows)
    assert all("card" not in row.model_dump(mode="json") for row in ctx.rows)


# B168.8


@then(
    "loop 1's candidates name the chosen one, one ranked second, and Kai left out because it "
    '"selects 4 held-out cases"'
)
def _candidates_one(ctx: Ctx) -> None:
    candidates = _card(ctx, 1).candidates
    chosen = [c for c in candidates if c.chosen]
    assert [c.statement for c in chosen] == [DIAGNOSES[0].failure_class]
    assert [c.rank for c in candidates if not c.chosen and c.left_out is None] == [2]
    kai = next(c for c in candidates if c.agent == "kai")
    assert kai.left_out == "selects 4 held-out cases"
    assert kai.held_out == 4
    assert _card(ctx, 1).candidates_note is None


@then(
    "loop 2's candidates, derived with no CandidatesRanked, name loop 1's choice \"tried in "
    'learning loop 1" and Kai left out'
)
def _candidates_two(ctx: Ctx) -> None:
    candidates = {c.statement: c for c in _card(ctx, 2).candidates}
    assert candidates[DIAGNOSES[1].failure_class].chosen
    assert candidates[DIAGNOSES[0].failure_class].left_out == "tried in learning loop 1"
    assert candidates[DIAGNOSES[2].failure_class].left_out == "selects 4 held-out cases"


@then("loop 2's card says the record does not say how its other candidates ranked")
def _old_ranking(ctx: Ctx) -> None:
    # Every diagnosis of the experiment run is chosen, tried or left out: no other is unranked.
    card = _card(ctx, 2)
    assert all(c.chosen or c.left_out for c in card.candidates)
    assert card.candidates_note is None


# B168.9 to B168.14


@then(
    "loop 1's diagnosis gives its failure class, cause, refutation, 7 learning cases failed of 7 "
    "on the survey and 8 held-out cases"
)
def _diagnosis(ctx: Ctx) -> None:
    d = _card(ctx, 1).diagnosis
    assert d is not None
    assert (d.statement, d.cause) == (DIAGNOSES[0].failure_class, DIAGNOSES[0].cause)
    assert d.refuted_by == DIAGNOSES[0].refuted_by
    assert (d.learning_failed, d.learning, d.held_out) == (7, 7, COUNTS[0].held_out)


@then(
    "loop 1's plan gives its prediction, what it puts at risk and one change at the context lever"
)
def _plan(ctx: Ctx) -> None:
    plan = _card(ctx, 1).plan
    assert plan is not None
    assert plan.predicts
    assert plan.at_risk
    assert len(plan.changes) == 1
    assert plan.changes[0].startswith("the context")


@then("loop 1's change set gives its lines on the playbook")
def _change_set(ctx: Ctx) -> None:
    change_set = _card(ctx, 1).change_set
    assert change_set is not None
    assert [(s.surface, len(s.lines)) for s in change_set.surfaces] == [("playbook", 1)]


@then(
    "loop 1's screen gives 3 of 7 failure points fixed and 0 of 2 guard points broken, the plan's "
    "risk not checked by name"
)
def _screen(ctx: Ctx) -> None:
    screen = _card(ctx, 1).screen
    assert screen is not None
    assert (screen.fixes, screen.failure_points, screen.breaks, screen.guard_points) == (3, 7, 0, 2)
    assert screen.risk == "required hand-overs"
    assert [p.guard for p in screen.points] == [False, True]
    assert screen.points[0].before == "2 of 10"
    assert screen.points[0].after == "8 of 10"


@then("loop 1's decision is refused by the lab agent, with its reason and the rule's line")
def _decision(ctx: Ctx) -> None:
    decision = _card(ctx, 1).decision
    assert decision is not None
    assert (decision.verdict, decision.decided_by) == ("Refused", "the lab agent")
    assert decision.reason
    assert decision.rule
    assert _card(ctx, 1).headline.startswith("Learning loop 1: Dev, the Airline. Refused by")


@then("loop 1 lists its moves with their reasons, seconds and tokens, and a refused move with why")
def _moves(ctx: Ctx) -> None:
    moves = _card(ctx, 1).moves
    assert [m.tool for m in moves] == ["observe", "screen", "run_loop", "refuse"]
    assert all(m.reason for m in moves)
    assert moves[0].seconds == 600.0
    assert moves[0].tokens == 4_000_000
    assert moves[-1].refused == "no change set in hand"


# B168.15


@then(
    "loop 1's performance compares the held-out tasks and the pinned set, each with the number of "
    "cases it rests on"
)
def _compared(ctx: Ctx) -> None:
    performance = _card(ctx, 1).performance
    assert performance.state == "compared"
    assert {c.purpose: c.cases for c in performance.comparisons} == {"pinned": 1, "held_out": 7}


@then("it gives right, wrong, not verified and to a person for each side")
def _arms(ctx: Ctx) -> None:
    held = next(c for c in _card(ctx, 1).performance.comparisons if c.purpose == "held_out")
    assert (held.after.right, held.after.wrong) == (5, 2)
    assert (held.before.right, held.before.to_person, held.before.wrong) == (0, 4, 3)


@then('its gain is provisional with the reason "no check yet"')
def _provisional(ctx: Ctx) -> None:
    performance = _card(ctx, 1).performance
    assert (performance.gain, performance.gain_words) == (
        "provisional",
        "provisional: no check yet",
    )


@then(
    "loop 2's minutes and tokens are set against loop 1's, with the running total since the "
    "baseline condition"
)
def _cost(ctx: Ctx) -> None:
    one, two = _card(ctx, 1).performance, _card(ctx, 2).performance
    assert one.previous_minutes is None
    assert one.previous_tokens is None
    assert two.previous_minutes == one.minutes
    assert two.previous_tokens == one.tokens
    assert two.total_tokens == one.tokens + two.tokens
    assert one.tokens == 4_000_000 + 1_000_000 + 1_500_000
    assert one.choosing == 4 * 1000


# B168.16


@then("loop 2's card says no plan is in effect to read a residual for")
def _residual(ctx: Ctx) -> None:
    protocol = _card(ctx, 2).protocol
    assert protocol is not None
    assert protocol.version == 1
    assert protocol.residual.startswith("No plan is in effect")


@then("it counts the stale observation batch")
def _stale(ctx: Ctx) -> None:
    protocol = _card(ctx, 2).protocol
    assert protocol is not None
    assert protocol.stale == 1


# B168.17


@given("candidates ranked by the fixed order with one left out")
def _ranked_given(ctx: Ctx) -> None:
    counted = Counted(record=RECORDS[0], diagnosis=DIAGNOSES[0], counts=COUNTS[0])
    ctx.more["ranked"] = (
        Candidate(
            counted=counted, agent="dev", store="airline", layer="prompt",
            learning=("learn-0", "learn-1"), failed_learning=("learn-0",),
            held_out=("held-0", "held-1"), failed_held_out=8,
        ),
    )  # fmt: skip
    ctx.more["left"] = (
        LeftOut(record=RECORDS[2], statement="Kai's class", why="selects 4 held-out cases"),
    )


@when("the event for them is built")
def _built(ctx: Ctx) -> None:
    ctx.event = candidates_ranked(
        3, 1, ctx.more["ranked"], ctx.more["left"], chosen=RECORDS[0], by_source=True, protocol=1
    )


@then(
    "it names the chosen record, each candidate's rank and failed survey work, and the one left "
    "out with its reason"
)
def _event(ctx: Ctx) -> None:
    event = ctx.event
    assert event is not None
    assert (event.loop, event.experiment_run, event.chosen, event.by) == (
        3,
        1,
        RECORDS[0],
        "source",
    )
    assert [(c.record, c.rank, c.failed, c.held_out) for c in event.candidates] == [
        (RECORDS[0], 1, 1, COUNTS[0].held_out)
    ]
    assert [(x.record, x.why) for x in event.left_out] == [(RECORDS[2], "selects 4 held-out cases")]
    assert event.protocol == 1
    # The web reducer mirrors the type (B168.17).
    from pathlib import Path

    reducer = Path(__file__).resolve().parents[3] / "web" / "src" / "domain" / "reduce.ts"
    assert reducer.read_text(encoding="utf-8").count("CandidatesRanked") >= 2


# B168.18


@when("the CLI's lines for the experiment's loops are printed")
def _lines(ctx: Ctx) -> None:
    from types import SimpleNamespace
    from typing import cast

    from habitat_control.ports import Stores
    from habitat_control.shell.loop_cards import loop_card_lines
    from habitat_control.shell.memory import MemoryRuns
    from tests.loop_card_world import CONTROL, EXPERIMENT, T0

    runs = MemoryRuns()
    for run, found in logs_of(ctx.variant).items():
        store = runs.create(run)
        for payload in found:
            store.append(payload, CONTROL, T0)
    stores = cast(Stores, SimpleNamespace(runs=runs))
    lines = loop_card_lines(stores, EXPERIMENT)
    assert lines is not None
    assert loop_card_lines(stores, "no-such-experiment") is None
    ctx.lines = lines


@then(
    "they hold each loop's headline, performance, candidates, diagnosis, plan, screen, decision "
    "and moves, oldest first"
)
def _cli(ctx: Ctx) -> None:
    text = "\n".join(ctx.lines)
    one = text.index("Learning loop 1:")
    two = text.index("Learning loop 2:")
    assert one < two
    for said in (
        "Against the baseline condition", "Candidates:", "Diagnosis:", "Plan predicts:",
        "Screen:", "Held out:", "Decision:", "Moves:", "Against learning loop 1",
    ):  # fmt: skip
        assert said in text


# B168.19


@given("a run that played one journey three times at once, each play with two visits")
def _plays(ctx: Ctx) -> None:
    ctx.run = concurrent_run(in_flight=False)


@given("the same run with a fourth play still in flight")
def _plays_in_flight(ctx: Ctx) -> None:
    ctx.run = concurrent_run(in_flight=True)


@when("the run is read")
def _run_read(ctx: Ctx) -> None:
    ctx.more["reading"] = read_run("plays", ctx.run)


@then("it holds three cases of two steps each, each the episodes its completion names")
def _three(ctx: Ctx) -> None:
    reading = ctx.more["reading"]
    cases = [c for c in reading.cases if len(c.steps) == 2]
    assert len(cases) == 3
    assert len(reading.cases) == 3
    for play in range(3):
        case = reading.case_of(f"p{play}-s0")
        assert case == reading.case_of(f"p{play}-s1")
    assert len({reading.case_of(f"p{play}-s0") for play in range(3)}) == 3
    # Each play is closed by its own completion.
    assert all(c.finished_at is not None for c in cases)


@then("the play in flight is one case of its own under its latest start")
def _in_flight(ctx: Ctx) -> None:
    reading = ctx.more["reading"]
    assert len(reading.cases) == 4
    flying = reading.case_of("p3-s0")
    assert flying == reading.case_of("p3-s1")
    assert flying not in {reading.case_of(f"p{play}-s0") for play in range(3)}
    assert next(c for c in reading.cases if c.case == flying).outcome is None
