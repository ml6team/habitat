"""Step definitions for features/calibration.feature (design note 058)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.calibration import (
    CalibrationReport,
    CalibrationRow,
    CalibrationSpec,
    Played,
    calibration,
    load_calibration_spec,
    played,
)
from habitat_core.environment import pass_interval
from habitat_core.episodes import CounterpartKind
from habitat_core.events import Log
from habitat_core.gate import paired_interval
from habitat_core.problems import Problems
from tests import layer_logs as lg

scenarios("calibration.feature")

DEPARTMENTS = ("retail", "telecom", "airline", "banking_knowledge")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = lg.started()
        self.counterparts: dict[str, CounterpartKind] = {}
        self.played: tuple[Played, ...] = ()
        self.report: CalibrationReport | None = None
        self.loaded: CalibrationSpec | Problems | None = None
        self.count = 0

    def episode(
        self, task: str, outcome: str, counterpart: CounterpartKind | None, visit: str | None = None
    ) -> None:
        self.count += 1
        episode_id = f"ep-{self.count}"
        self.log = lg.episode(
            self.log, "ava", task, outcome == "pass", graded=episode_id, visit=visit,
            outcome=outcome,
        )  # fmt: skip
        if counterpart is not None:
            self.counterparts[episode_id] = counterpart


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def row(report: CalibrationReport, department: str) -> CalibrationRow:
    return next(r for r in report.rows if r.department == department)


# --- Givens -----------------------------------------------------------------------------------


@given(parsers.parse("{count:d} simulated retail episodes on {tasks:d} tasks, {passing:d} passing"))
def simulated(ctx: Ctx, count: int, tasks: int, passing: int) -> None:
    for i in range(count):
        ctx.episode(f"r-{i % tasks + 1}", "pass" if i < passing else "fail", "simulator")


@given(parsers.parse("{count:d} graded retail episodes with no visit and no archive"))
def unknown(ctx: Ctx, count: int) -> None:
    for i in range(count):
        ctx.episode(f"r-{i}", "pass", None)


@given("a graded retail episode started with a visit")
def visited(ctx: Ctx) -> None:
    ctx.episode("r-1", "pass", None, visit="visit-1")


@given(parsers.parse('a graded retail episode whose archive says "{counterpart}"'))
def archived(ctx: Ctx, counterpart: CounterpartKind) -> None:
    ctx.episode("r-2", "fail", counterpart)


def _per_task(ctx: Ctx, spec: str, counterpart: CounterpartKind) -> None:
    for part in spec.split(", "):
        _, task, _, passes, _, total = part.split(" ")
        for i in range(int(total)):
            ctx.episode(task, "pass" if i < int(passes) else "fail", counterpart)


@given(parsers.parse("simulated retail episodes: {spec}"))
def simulated_per_task(ctx: Ctx, spec: str) -> None:
    _per_task(ctx, spec, "simulator")


@given(parsers.parse("human retail episodes: {spec}"))
def human_per_task(ctx: Ctx, spec: str) -> None:
    _per_task(ctx, spec, "human")


@given("3 simulated retail episodes graded pass, fail and tamper")
def with_tamper(ctx: Ctx) -> None:
    for outcome in ("pass", "fail", "tamper"):
        ctx.episode("r-1", outcome, "simulator")


# --- Whens --------------------------------------------------------------------------------------


@when(
    parsers.parse(
        "the calibration is reported with at least {minimum:d} human episodes per department"
    )
)
def report_with_minimum(ctx: Ctx, minimum: int) -> None:
    ctx.report = calibration(played(ctx.log, ctx.counterparts), DEPARTMENTS, min_human=minimum)


@when("the calibration is reported")
def report(ctx: Ctx) -> None:
    ctx.report = calibration(played(ctx.log, ctx.counterparts), DEPARTMENTS)


@when("the played episodes are folded")
def fold(ctx: Ctx) -> None:
    ctx.played = played(ctx.log, ctx.counterparts)


@when(parsers.parse('a calibration spec with the field "{field}" is loaded'))
def load_with_field(ctx: Ctx, field: str) -> None:
    data = {"version": 0, "kind": "calibration", "departments": ["retail"], field: {}}
    ctx.loaded = load_calibration_spec(data, "principle-3.yaml", DEPARTMENTS)


@when(
    parsers.parse(
        'a calibration spec naming the department "{department}" is loaded for the reference '
        "departments"
    )
)
def load_with_department(ctx: Ctx, department: str) -> None:
    data = {"version": 0, "kind": "calibration", "departments": ["retail", department]}
    ctx.loaded = load_calibration_spec(data, "principle-3.yaml", DEPARTMENTS)


# --- Thens --------------------------------------------------------------------------------------


@then(parsers.parse("the retail row has 0 human episodes and no human rate"))
def no_human(ctx: Ctx) -> None:
    assert ctx.report is not None
    found = row(ctx.report, "retail")
    assert (found.human.episodes, found.human.rate, found.human.low) == (0, None, None)


@then("the retail row claims no gap")
def no_gap(ctx: Ctx) -> None:
    assert ctx.report is not None
    found = row(ctx.report, "retail")
    assert (found.gap, found.gap_low, found.gap_high, found.paired_tasks) == (None, None, None, 0)


@then(parsers.parse("the advice names retail, {minimum:d} episodes and both ways to play"))
def advice(ctx: Ctx, minimum: int) -> None:
    assert ctx.report is not None
    text = "\n".join(ctx.report.advice)
    assert f"retail: 0 human-played episodes; collect at least {minimum} more" in text
    assert "make serve" in text
    assert "make play SEAT=customer" in text


@then(parsers.parse('it is refused naming "{path}"'))
def refused(ctx: Ctx, path: str) -> None:
    assert isinstance(ctx.loaded, tuple)
    assert any(p.path is not None and p.path.startswith(path) for p in ctx.loaded), ctx.loaded


@then("none is simulated or human")
def none_known(ctx: Ctx) -> None:
    assert all(p.counterpart == "unknown" for p in ctx.played)


@then(parsers.parse("{count:d} are counted as unknown"))
def counted_unknown(ctx: Ctx, count: int) -> None:
    found = calibration(ctx.played, DEPARTMENTS)
    assert found.unknown == count
    assert row(found, "retail").simulated.episodes == 0


@then(parsers.parse("{human:d} are human-played and {simulator:d} simulated"))
def human_and_simulated(ctx: Ctx, human: int, simulator: int) -> None:
    kinds = [p.counterpart for p in ctx.played]
    assert (kinds.count("human"), kinds.count("simulator")) == (human, simulator)


@then(
    parsers.parse(
        "the retail {side} rate is {passes:d} of {total:d} with the Beta interval at {mass:f}"
    )
)
def rate_with_interval(ctx: Ctx, side: str, passes: int, total: int, mass: float) -> None:
    assert ctx.report is not None
    found = getattr(row(ctx.report, "retail"), side)
    assert (found.passes, found.episodes) == (passes, total)
    assert found.rate == pytest.approx(passes / total)
    assert (found.low, found.high) == pytest.approx(pass_interval(passes, total, mass=mass))


@then(
    parsers.parse(
        "the retail gap is {gap:f} over {tasks:d} paired tasks with the gate's paired interval"
    )
)
def paired_gap(ctx: Ctx, gap: float, tasks: int) -> None:
    assert ctx.report is not None
    found = row(ctx.report, "retail")
    assert found.paired_tasks == tasks
    assert found.gap == pytest.approx(gap)
    _, low, high = paired_interval([0.5, 0.5], 0.95)
    assert (found.gap_low, found.gap_high) == pytest.approx((low, high))


@then(parsers.parse("the retail simulated rate is {passes:d} of {total:d}"))
def simulated_rate(ctx: Ctx, passes: int, total: int) -> None:
    assert ctx.report is not None
    found = row(ctx.report, "retail").simulated
    assert (found.passes, found.episodes) == (passes, total)


@then(parsers.parse("determinism is {deterministic:d} of {graded:d}"))
def determinism(ctx: Ctx, deterministic: int, graded: int) -> None:
    assert ctx.report is not None
    assert (ctx.report.deterministic, ctx.report.graded) == (deterministic, graded)
    assert ctx.report.determinism == pytest.approx(deterministic / graded)
