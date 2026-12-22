"""Step definitions for features/evidence_report.feature (design note 169, parts 5 and 9): the
report of a recorded experiment of the synthetic world, its loops' rows and cards, and the
CLI's lines, each read from the record alone."""

import dataclasses
from collections.abc import Callable, Sequence
from datetime import timedelta
from pathlib import Path
from typing import cast

import pytest
from habitat_core.events import Envelope, Log, MoveMade, ResultRecorded, ScreenRan, VisitsReplayed
from habitat_core.record import experiment_runs
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.evidence_report import (
    CHECK,
    CHOOSING,
    EvidenceReport,
    ModelCall,
    evidence_report,
    report_lines,
)
from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, loop_rows
from habitat_control.core.workbench.reading import read_run
from habitat_control.core.workbench.types import LoopRow
from habitat_control.shell.evidence_reports import experiment_evidence_lines, experiment_logs
from habitat_control.shell.memory import memory_stores

from . import test_harness_check_feature as checks
from . import test_harness_decisions_feature as decisions
from .test_harness_decisions_feature import Ctx

scenarios("evidence_report.feature")

EARLIER = "an-earlier-experiment"


@dataclasses.dataclass
class Report:
    calls: list[ModelCall] = dataclasses.field(default_factory=list[ModelCall])
    earlier: list[tuple[str, VisitsReplayed]] = dataclasses.field(
        default_factory=list[tuple[str, VisitsReplayed]]
    )
    built: EvidenceReport | None = None
    rows: tuple[LoopRow, ...] = ()
    lines: tuple[str, ...] = ()


REPORTS: dict[int, Report] = {}


def _report(ctx: Ctx) -> Report:
    return REPORTS.setdefault(id(ctx), Report())


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    REPORTS.clear()
    return decisions.ctx.__wrapped__(tmp_path)  # type: ignore[attr-defined]


@given("a recorded experiment of two harness loops on a synthetic world, both refused")
def recorded(ctx: Ctx) -> None:
    decisions.world(ctx)
    decisions.spec(ctx, "kai, dev", 5, 10)
    decisions.loops(ctx, 2)
    # Kai's change in loop 1 and Dev's in loop 2 each fix their class, and the lab agent
    # refuses both after their held-out reading.
    checks._fix(ctx, "kai")  # pyright: ignore[reportPrivateUsage]
    checks._fix(ctx, "dev")  # pyright: ignore[reportPrivateUsage]
    measured = "implement; screen; trial; run_loop tasks=4; refuse"
    decisions.lab_script(ctx, 1, f"observe; diagnose; plan; {measured}")
    decisions.lab_script(ctx, 2, f"observe; diagnose; plan diagnoses=$diagnosis:dev; {measured}")
    decisions.plays(ctx)
    assert len(ctx.logs) == 2, [run for run, _ in ctx.logs]
    for n in (1, 2):
        assert any(isinstance(e.payload, ResultRecorded) for e in _log(ctx, n)), n


# --- Reading and changing the recorded logs ----------------------------------------------------


def _log(ctx: Ctx, n: int) -> Log:
    return ctx.logs[n - 1][1]


def _of[T](ctx: Ctx, n: int, kind: type[T]) -> list[T]:
    return [e.payload for e in _log(ctx, n) if isinstance(e.payload, kind)]


def _replace(ctx: Ctx, n: int, change: Callable[[object], object]) -> None:
    """Loop `n`'s log with each payload as `change` gives it back: the record as a test
    wants it, read by the same functions as the record of a run."""
    run, log = ctx.logs[n - 1]
    changed = [e.model_copy(update={"payload": change(e.payload)}) for e in log]
    ctx.logs[n - 1] = (run, cast(Log, changed))


def _screen(ctx: Ctx, n: int) -> ScreenRan:
    (screen,) = [s for s in _of(ctx, n, ScreenRan) if s.change_set]
    return screen


@given(parsers.parse('loop {n:d}\'s screen held guard points at "{tool}" only'))
def guard_at(ctx: Ctx, n: int, tool: str) -> None:
    screen = _screen(ctx, n)
    assert screen.reading is not None
    failures = [p for p in screen.reading.points if not p.guard]
    guard = failures[0].model_copy(
        update={
            "kind": "decisive_write", "tool": tool, "guard": True, "state": "holds",
            "start_right": 10, "start_asks": 10, "right": 10, "asks": 10,
        }
    )  # fmt: skip
    reading = screen.reading.model_copy(update={"points": (*failures, guard)})

    def change(payload: object) -> object:
        return screen.model_copy(update={"reading": reading}) if payload == screen else payload

    _replace(ctx, n, change)


@given(parsers.parse('the changed agent\'s source cases used "{first}", "{second}" and "{third}"'))
def source_tools(ctx: Ctx, first: str, second: str, third: str) -> None:
    """An older log records no `risks`: the report reads the write tools of the screen's
    points, as experiment 10's report must."""
    screen = _screen(ctx, 1)
    assert not screen.risks
    model = screen.points[0]
    points = tuple(
        model.model_copy(
            update={
                "failure": False,
                "turn": model.turn.model_copy(update={"kind": "decisive_write", "tool": tool}),
            }
        )
        for tool in (first, second, third)
    )
    failures = tuple(p for p in screen.points if p.failure)
    answers = screen.answers[: len(failures)] + screen.answers[:1] * len(points)

    def change(payload: object) -> object:
        if payload != screen:
            return payload
        return screen.model_copy(update={"points": (*failures, *points), "answers": answers})

    _replace(ctx, 1, change)


@given("model calls of every move, of the lab agent's choosing, of a check and one of no move")
def calls(ctx: Ctx) -> None:
    found = _report(ctx).calls
    for run, log in ctx.logs:
        for e in log:
            if not isinstance(e.payload, MoveMade) or e.payload.move.refused is not None:
                continue
            move, loop = e.payload.move, e.payload.loop
            ended = int((e.at - timedelta(seconds=1)).timestamp() * 1e9)

            def call(
                work: str, role: str, tokens: int, at: int = ended, run: str = run
            ) -> ModelCall:
                return ModelCall(
                    run=run, work=work, role=role, input_tokens=tokens, output_tokens=7,
                    ended_ns=at,
                )  # fmt: skip

            found.append(call(f"lab-{loop}-m{move.number}", "reflect.gepa", 100))
            if move.tool in ("diagnose", "plan", "implement", "track"):
                found.append(call(f"{move.tool}-{loop}-m{move.number}", "reflect.gepa", 300))
            works = {
                "observe": "survey-kai", "screen": f"screen-{loop}", "trial": f"trial-{loop}-ab12",
                "run_loop": f"held-out-{loop}-ab12-look1",
            }  # fmt: skip
            if move.tool in works:
                for role in ("agent.kai.resolve", "customer.telecom", "judge.grade"):
                    found.append(call(works[move.tool], role, 1000))
    run = ctx.logs[-1][0]
    found.append(ModelCall(run=run, work="processes-check-end-2-play1", role="agent.kai.resolve",
                           input_tokens=50))  # fmt: skip
    found.append(ModelCall(run=run, work="reference-2-play1", role="customer.telecom",
                           input_tokens=40))  # fmt: skip
    # A call of a run the experiment does not hold is no call of the experiment.
    found.append(ModelCall(run="exp-another-layers-s0", work="survey-kai", input_tokens=9))


@given("loop 1's held-out groups were used by an earlier experiment")
def used_before(ctx: Ctx) -> None:
    held = [r for r in _of(ctx, 1, VisitsReplayed) if r.purpose == "held_out"]
    assert held
    _report(ctx).earlier.extend((EARLIER, r) for r in held)


@given(
    parsers.parse("loop {n:d}'s screen was favourable and its held-out reading lost {k:d} tasks")
)
def harm(ctx: Ctx, n: int, k: int) -> None:
    screen = _screen(ctx, n)
    assert screen.reading is not None
    assert screen.reading.fixes > 0
    assert screen.reading.breaks == 0

    def change(payload: object) -> object:
        if isinstance(payload, ResultRecorded):
            result = payload.result.model_copy(update={"tasks_lost": k})
            return payload.model_copy(update={"result": result})
        return payload

    _replace(ctx, n, change)


# --- Building --------------------------------------------------------------------------------


def _logs(ctx: Ctx) -> list[tuple[str, Sequence[Envelope]]]:
    return [(run, tuple(log)) for run, log in ctx.logs]


@when("the report is built")
def build(ctx: Ctx) -> None:
    found = _report(ctx)
    found.built = evidence_report(decisions.NAME, _logs(ctx), found.calls or None, found.earlier)
    found.lines = report_lines(found.built)


@when("the experiment's rows are built")
def rows(ctx: Ctx) -> None:
    logs = {run: tuple(log) for run, log in ctx.logs}
    record = Record(
        rows=experiment_runs(logs),
        readings={name: read_run(name, log) for name, log in logs.items()},
    )
    _report(ctx).rows = loop_rows(decisions.NAME, record, Declared())


@when('"habitat experiment" prints the report and the evidence')
def cli(ctx: Ctx) -> None:
    stores = memory_stores({run: tuple(log) for run, log in ctx.logs})
    found = experiment_evidence_lines(stores, decisions.NAME, report=True, evidence=True)
    assert found is not None
    assert (
        experiment_evidence_lines(stores, "no-such-experiment", report=True, evidence=True) is None
    )
    assert experiment_logs({run: tuple(log) for run, log in ctx.logs}, decisions.NAME) is not None
    _report(ctx).lines = found


def _built(ctx: Ctx) -> EvidenceReport:
    found = _report(ctx).built
    assert found is not None
    return found


# --- Coverage (B169.16) ------------------------------------------------------------------------


def _names(text: str) -> list[str]:
    return [part.strip().strip('"') for part in text.replace(" and ", ", ").split(",")]


@then(parsers.parse("loop {n:d}'s coverage names {risks} as not covered"))
def not_covered(ctx: Ctx, n: int, risks: str) -> None:
    (found,) = [c for c in _built(ctx).coverage if c.loop == n]
    for risk in _names(risks):
        assert risk in found.not_covered, (risk, found)
    assert "update_reservation_passengers" in found.covered, found
    assert any(found.words in line for line in _report(ctx).lines)


@then(parsers.parse("loop {n:d}'s coverage does not read as preserved"))
def not_preserved(ctx: Ctx, n: int) -> None:
    (found,) = [c for c in _built(ctx).coverage if c.loop == n]
    assert not found.found.preserved
    assert "not covered, and not shown preserved: " in found.words, found.words
    assert "every named risk guarded" not in found.words
    assert found.words in [line.strip() for line in _report(ctx).lines]


# --- The reconciliation (B169.23) ----------------------------------------------------------------


@then("every call is assigned to exactly one of a move, the choosing, a check or no move")
def every_call(ctx: Ctx) -> None:
    found = _built(ctx).reconciliation
    assert found is not None
    made = [c for c in _report(ctx).calls if c.run != "exp-another-layers-s0"]
    assert found.calls == len(made)
    assert found.assigned_calls == found.calls
    assert found.choosing.calls == sum(c.work.startswith("lab-") for c in made)
    assert found.check.calls == 1
    assert {b.name for b in found.no_move} == {"reference"}


@then("the four totals add up to the calls' total")
def totals(ctx: Ctx) -> None:
    found = _built(ctx).reconciliation
    assert found is not None
    made = [c for c in _report(ctx).calls if c.run != "exp-another-layers-s0"]
    assert found.tokens == sum(c.tokens for c in made)
    assert found.assigned == found.tokens
    assert any(f"in all: {found.calls} calls" in line for line in _report(ctx).lines)
    # Note 167's totals: the difference from the moves is named by where it is, and its
    # parts add up to it.
    (said,) = [line for line in _report(ctx).lines if "the moves recorded " in line]
    recorded = sum(m.recorded for m in found.moves)
    beyond = sum(m.tokens for m in found.moves) - (recorded - min(found.reused, recorded))
    parts = beyond + found.choosing.tokens + found.check.tokens
    parts += sum(b.tokens for b in found.no_move)
    assert parts == found.tokens - (recorded - min(found.reused, recorded))
    assert f"the choosing {found.choosing.tokens:,}" in said, said


@then("the call of no move is named by its work")
def named_by_work(ctx: Ctx) -> None:
    assert any(line.strip().startswith("no move, reference:") for line in _report(ctx).lines)
    assert any(line.strip().startswith(f"{CHOOSING}:") for line in _report(ctx).lines)
    assert any(line.strip().startswith(f"{CHECK}:") for line in _report(ctx).lines)


@then(
    parsers.parse(
        "loop {n:d}'s run_loop gives its recorded tokens beside its calls' tokens of the "
        "agent, the customer and the judge"
    )
)
def run_loop_tokens(ctx: Ctx, n: int) -> None:
    found = _built(ctx).reconciliation
    assert found is not None
    (move,) = [m for m in found.moves if m.loop == n and m.tool == "run_loop"]
    recorded = sum(m.move.tokens for m in _of(ctx, n, MoveMade) if m.move.tool == "run_loop")
    assert move.recorded == recorded
    assert dict(move.by_role) == {"agent": 1007, "customer": 1007, "judge": 1007}
    assert any(
        f"learning loop {n}, run_loop: recorded {recorded:,}" in line for line in _report(ctx).lines
    )


# --- The rows and the card (B169.31, B169.32) ----------------------------------------------------


def _row(ctx: Ctx, n: int) -> LoopRow:
    (row,) = [r for r in _report(ctx).rows if r.loop == n]
    return row


@then(parsers.parse('loop {n:d}\'s row verdict is "{verdict}" with the decision "{decision}"'))
def row_verdict(ctx: Ctx, n: int, verdict: str, decision: str) -> None:
    row = _row(ctx, n)
    assert row.verdict == verdict, row.verdict
    assert row.decision is not None
    assert row.decision.startswith(decision), row.decision


@then(parsers.parse("loop {n:d}'s row gives no screen count as its reason"))
def no_screen_reason(ctx: Ctx, n: int) -> None:
    assert _row(ctx, n).reason is None


@then(
    parsers.parse(
        "loop {n:d}'s card gives the class's learning tasks of the survey and the diagnosis's "
        "count across the record"
    )
)
def both_counts(ctx: Ctx, n: int) -> None:
    card = _row(ctx, n).card
    assert card is not None
    assert card.diagnosis is not None
    assert card.diagnosis.learning > 0
    assert card.diagnosis.recorded_learning is not None


@then(
    parsers.parse(
        "loop {n:d}'s card says the experiment's log holds no mark of the evidence protocol"
    )
)
def no_mark(ctx: Ctx, n: int) -> None:
    card = _row(ctx, n).card
    assert card is not None
    assert card.protocol is None
    assert card.no_protocol == "The experiment's log holds no mark of the evidence protocol."


# --- Claims (B169.24) ------------------------------------------------------------------------


@then(parsers.parse('loop {n:d}\'s claim is "{kind}", saying "{why}"'))
def claim(ctx: Ctx, n: int, kind: str, why: str) -> None:
    (found,) = [c for c in _built(ctx).claims if c.loop == n]
    assert found.kind == kind, found
    assert why in found.why, found


@then(parsers.parse('an experiment run that measured nothing has the claim "{kind}"'))
def measured_nothing(ctx: Ctx, kind: str) -> None:
    def unread(payload: object) -> object:
        if isinstance(payload, ResultRecorded):
            result = payload.result.model_copy(update={"held_with": None, "held_without": None})
            return payload.model_copy(update={"result": result})
        return payload

    for n in (1, 2):
        _replace(ctx, n, unread)
    found = evidence_report(decisions.NAME, _logs(ctx), None, _report(ctx).earlier)
    runs = [c for c in found.claims if c.loop is None]
    assert runs, found.claims
    assert all(c.kind == kind for c in runs), runs


# --- The screen's record (B169.28) ---------------------------------------------------------------


@then("the screen's record counts 1 harm missed, with its minutes to the reading that showed it")
def harm_missed(ctx: Ctx) -> None:
    found = _built(ctx).screen
    assert found.harm_missed == 1, found
    assert len(found.minutes_to_harm) == 1
    assert found.minutes_to_harm[0] >= 0


@then("the screen's record gives its precision and the tokens avoided net of its own")
def precision(ctx: Ctx) -> None:
    found = _built(ctx).screen
    assert found.precision is not None
    assert found.net_tokens is not None
    assert "net of its own" in found.words
    assert found.words in _report(ctx).lines


# --- The CLI (B169.33) ---------------------------------------------------------------------------


@then("the lines give coverage, the reconciliation, the claims and the register's held-out uses")
def cli_lines(ctx: Ctx) -> None:
    lines = _report(ctx).lines
    for heading in ("Coverage by risk:", "Tokens reconciled:", "Claims:"):
        assert heading in lines, lines
    assert any(line.strip().startswith("Evaluation register:") for line in lines), lines


def _renamed(value: object, held: set[str]) -> object:
    """A payload's JSON with every held-out task, wherever it is named, as a marker."""
    if isinstance(value, dict):
        found = cast(dict[str, object], value)
        return {
            k: (
                MARK + v
                if k in ("task", "task_id") and isinstance(v, str) and v in held
                else _renamed(v, held)
            )
            for k, v in found.items()
        }
    if isinstance(value, list):
        return [MARK + v if isinstance(v, str) and v in held else _renamed(v, held)
                for v in cast(list[object], value)]  # fmt: skip
    return value


MARK = "HELD-OUT-TASK-"


@then("no held-out task is named in them")
def no_task(ctx: Ctx) -> None:
    held = {
        t.task for n in (1, 2) for r in _of(ctx, n, VisitsReplayed) if r.purpose == "held_out"
        for t in r.targets
    }  # fmt: skip
    assert held
    logs: dict[str, Log] = {}
    for run, log in ctx.logs:
        logs[run] = cast(
            Log,
            tuple(
                Envelope.model_validate(
                    {**e.model_dump(mode="json"),
                     "payload": _renamed(e.payload.model_dump(mode="json"), held)}
                )
                for e in log
            ),
        )  # fmt: skip
    found = experiment_evidence_lines(
        memory_stores(logs), decisions.NAME, report=True, evidence=True
    )
    assert found is not None
    assert any(MARK in e.model_dump_json() for log in logs.values() for e in log)
    assert not any(MARK in line for line in found), [line for line in found if MARK in line]
