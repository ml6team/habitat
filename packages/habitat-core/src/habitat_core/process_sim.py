"""The process simulation (design note 112). Pure and seeded.

Cases arrive per unit as a Poisson process and flow through the organisation's steps
(note 110): a step starts once the step it follows completes and its condition holds; agent
roles serve as many cases at once as they have agents, person roles as many as their people,
within their calendar; each role keeps one first-in-first-out queue. Every draw is keyed by
what it is about (ADR office-floor), so two designs simulated with one seed meet the same cases:
common random numbers. Every activity carries its queued, started and completed minute, so
waiting is separated from service; the run exports to OCEL 2.0.
"""

import heapq
import itertools
import math
import operator
import statistics
from collections import deque
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from statistics import NormalDist
from typing import Any, Final, Literal

from pydantic import Field

from .domain import Value
from .draws import uniform
from .organisation import ASSUMED_CALENDAR, ASSUMED_MINUTES, Organisation, Step, Unit
from .problems import Problem, Problems

DAY: Final = 24 * 60
WEEK: Final = 7 * DAY
OPEN: Final = 9 * 60
CLOSE: Final = 17 * 60
CALENDARS: Final = ("office_hours", "always")
_NORMAL: Final = NormalDist()
_OPERATORS: Final[Mapping[str, Callable[[float, float], bool]]] = {
    ">": operator.gt, ">=": operator.ge, "<": operator.lt, "<=": operator.le, "==": operator.eq,
}  # fmt: skip


class Distribution(Value):
    """Service minutes: lognormal by mean and coefficient of variation, or exponential."""

    mean_minutes: float = Field(gt=0)
    cv: float = Field(default=1.0, ge=0)
    kind: Literal["lognormal", "exponential"] = "lognormal"


class Uniform(Value):
    low: float
    high: float


class SimSpec(Value):
    """What a simulation assumes: arrivals per unit and hour, case attributes, agent service
    times per role, rework chances per step, the horizon and the SLA."""

    seed: int = 0
    minutes: int = Field(gt=0)
    drain_minutes: int = Field(default=WEEK, ge=0)
    arrivals_per_hour: dict[str, float] = Field(min_length=1)
    attributes: dict[str, Uniform] = Field(default_factory=dict[str, Uniform])
    service: dict[str, Distribution] = Field(default_factory=dict[str, Distribution])
    rework: dict[str, float] = Field(default_factory=dict[str, float])
    sla_minutes: int = Field(default=8 * 60, gt=0)


class SimCase(Value):
    id: str
    unit: str
    arrived: float
    attributes: dict[str, float]
    finished: float | None = None


class Activity(Value):
    """One step's service of one case: queued, started and completed minutes; `rework` when
    its completion sent the case back to the step before."""

    case: str
    unit: str
    step: str
    role: str
    visit: int
    queued: float
    started: float
    completed: float
    rework: bool = False


class Resource(Value):
    servers: int
    calendar: str
    person: bool = False


class SimRun(Value):
    cases: tuple[SimCase, ...]
    activities: tuple[Activity, ...]
    resources: dict[str, Resource]
    end: float


# --- Refusals (B112.1) --------------------------------------------------------------------


def _calendar(unit: Unit, role: str) -> str:
    capacity = unit.capacity.get(role)
    if unit.roles[role].person:
        return capacity.calendar if capacity is not None else ASSUMED_CALENDAR
    return "always"


def spec_problems(document: Organisation, spec: SimSpec) -> Problems:
    found: list[Problem] = []

    def problem(path: str, message: str) -> None:
        found.append(Problem(code="invalid_simulation", message=message, path=path))

    roles = {r for u in document.units.values() for r in u.roles}
    steps = {s.id for u in document.units.values() for s in u.steps}
    for name, rate in spec.arrivals_per_hour.items():
        if name not in document.units:
            problem(f"arrivals_per_hour.{name}", f"no unit {name!r} in the organisation")
        if rate < 0:
            problem(f"arrivals_per_hour.{name}", f"an arrival rate is never negative ({rate})")
    for role in spec.service:
        if role not in roles:
            problem(f"service.{role}", f"no role {role!r} in the organisation")
    for step, chance in spec.rework.items():
        if step not in steps:
            problem(f"rework.{step}", f"no step {step!r} in the organisation")
        if not 0 <= chance < 1:
            problem(f"rework.{step}", f"a rework chance lies in [0, 1); {chance} does not")
    for name, unit in document.units.items():
        for role in unit.roles:
            calendar = _calendar(unit, role)
            if calendar not in CALENDARS:
                problem(
                    f"units.{name}.capacity.{role}.calendar",
                    f"calendar {calendar!r} is not one of {', '.join(CALENDARS)}",
                )
    return tuple(found)


# --- Calendars and draws --------------------------------------------------------------------


def is_open(calendar: str, minute: float) -> bool:
    if calendar == "always":
        return True
    day, within = divmod(minute % WEEK, DAY)
    return day < 5 and OPEN <= within < CLOSE


def next_open(calendar: str, minute: float) -> float:
    """The first minute at or after `minute` the calendar is open."""
    if is_open(calendar, minute):
        return minute
    week = math.floor(minute / WEEK) * WEEK
    for day in range(15):
        start = week + day * DAY + OPEN
        if start >= minute and is_open(calendar, start):
            return float(start)
    raise ValueError(f"calendar {calendar!r} never opens")


def open_minutes(calendar: str, start: float, end: float) -> float:
    """Minutes in [start, end) the calendar is open."""
    if end <= start:
        return 0.0
    if calendar == "always":
        return end - start
    total = 0.0
    day = math.floor(start / DAY)
    while day * DAY < end:
        if day % 7 < 5:
            low, high = max(start, day * DAY + OPEN), min(end, day * DAY + CLOSE)
            total += max(0.0, high - low)
        day += 1
    return total


def _draw(seed: int, *coordinates: object) -> float:
    return min(max(uniform(seed, *coordinates), 1e-12), 1 - 1e-12)


def _minutes(found: Distribution, u: float) -> float:
    if found.kind == "exponential":
        return -math.log(1 - u) * found.mean_minutes
    if found.cv == 0:
        return found.mean_minutes
    sigma2 = math.log(1 + found.cv**2)
    mu = math.log(found.mean_minutes) - sigma2 / 2
    return math.exp(mu + math.sqrt(sigma2) * _NORMAL.inv_cdf(u))


# --- The engine -----------------------------------------------------------------------------


def _arrivals(spec: SimSpec) -> list[SimCase]:
    cases: list[SimCase] = []
    for unit, rate in sorted(spec.arrivals_per_hour.items()):
        if rate <= 0:
            continue
        t, k = 0.0, 0
        while True:
            t += -math.log(1 - _draw(spec.seed, "arrival", unit, k)) * 60 / rate
            if t >= spec.minutes:
                break
            attributes = {
                name: found.low + (found.high - found.low) * _draw(spec.seed, "attr", unit, k, name)
                for name, found in sorted(spec.attributes.items())
            }
            cases.append(SimCase(id=f"{unit}-{k}", unit=unit, arrived=t, attributes=attributes))
            k += 1
    return sorted(cases, key=lambda c: (c.arrived, c.id))


def _holds(when: str | None, case: SimCase, limits: Mapping[str, float]) -> bool:
    if when is None:
        return True
    field, op, value = when.split(" ")
    if value.startswith("limits."):
        limit = limits.get(value.removeprefix("limits."))
        if limit is None:
            return False
        bound = limit
    else:
        bound = float(value)
    found = case.attributes.get(field)
    return found is not None and _OPERATORS[op](found, bound)


def simulate(document: Organisation, spec: SimSpec) -> SimRun | Problems:
    """B112.1 to B112.7: the run, or why the spec does not fit the organisation."""
    problems = spec_problems(document, spec)
    if problems:
        return problems
    resources: dict[str, Resource] = {}
    for name, unit in document.units.items():
        for role_name, role in unit.roles.items():
            capacity = unit.capacity.get(role_name)
            servers = (
                (capacity.people if capacity else 1) if role.person else max(1, len(role.agents))
            )
            resources[f"{name}.{role_name}"] = Resource(
                servers=servers, calendar=_calendar(unit, role_name), person=role.person
            )
    cases = {c.id: c for c in _arrivals(spec)}
    horizon = spec.minutes + spec.drain_minutes
    events: list[tuple[float, int, str, Any]] = []
    order = 0

    def push(time: float, kind: str, data: Any) -> None:
        nonlocal order
        heapq.heappush(events, (time, order, kind, data))
        order += 1

    queues: dict[str, deque[tuple[str, Step, int, float]]] = {k: deque() for k in resources}
    busy: dict[str, int] = dict.fromkeys(resources, 0)
    waking: set[str] = set()
    pending: dict[str, int] = {}
    visits: dict[tuple[str, str], int] = {}
    finished: dict[str, float] = {}
    activities: list[Activity] = []

    def unit_of(case: SimCase) -> Unit:
        return document.units[case.unit]

    def limits_before(unit: Unit, step: Step) -> Mapping[str, float]:
        before = next((s for s in unit.steps if s.id == step.after), None)
        return unit.roles[before.role].limits if before is not None else {}

    def dispatch(key: str, now: float) -> None:
        resource = resources[key]
        while busy[key] < resource.servers and queues[key]:
            if not is_open(resource.calendar, now):
                if key not in waking:
                    waking.add(key)
                    push(next_open(resource.calendar, now), "wake", key)
                return
            case_id, step, visit, queued = queues[key].popleft()
            case = cases[case_id]
            unit = unit_of(case)
            role = unit.roles[step.role]
            if role.person:
                capacity = unit.capacity.get(step.role)
                mean = capacity.minutes_per_review if capacity else ASSUMED_MINUTES
                distribution = spec.service.get(step.role, Distribution(mean_minutes=mean))
            else:
                distribution = spec.service.get(step.role, Distribution(mean_minutes=10))
            minutes = _minutes(distribution, _draw(spec.seed, "service", case_id, step.id, visit))
            busy[key] += 1
            push(now + minutes, "done", (key, case_id, step, visit, queued, now))

    def enter(case: SimCase, step: Step, now: float) -> None:
        unit = unit_of(case)
        if not _holds(step.when, case, limits_before(unit, step)):
            complete(case, step, now)
            return
        visit = visits.get((case.id, step.id), 0)
        visits[(case.id, step.id)] = visit + 1
        key = f"{case.unit}.{step.role}"
        queues[key].append((case.id, step, visit, now))
        dispatch(key, now)

    def complete(case: SimCase, step: Step, now: float) -> None:
        unit = unit_of(case)
        pending[case.id] -= 1
        for following in (s for s in unit.steps if s.after == step.id):
            pending[case.id] += 1
            enter(case, following, now)
        if pending[case.id] == 0:
            finished[case.id] = now

    for case in cases.values():
        push(case.arrived, "arrive", case.id)
    while events:
        now, _, kind, data = heapq.heappop(events)
        if now > horizon:
            break
        if kind == "arrive":
            case = cases[data]
            starts = [s for s in unit_of(case).steps if s.after is None]
            pending[case.id] = len(starts)
            for step in starts:
                enter(case, step, now)
        elif kind == "wake":
            waking.discard(data)
            dispatch(data, now)
        else:
            key, case_id, step, visit, queued, started = data
            busy[key] -= 1
            case = cases[case_id]
            chance = spec.rework.get(step.id, 0.0)
            back = (
                step.after is not None
                and chance > 0
                and _draw(spec.seed, "rework", case_id, step.id, visit) < chance
            )
            activities.append(
                Activity(
                    case=case_id,
                    unit=case.unit,
                    step=step.id,
                    role=step.role,
                    visit=visit,
                    queued=queued,
                    started=started,
                    completed=now,
                    rework=back,
                )
            )
            if back:
                previous = next(s for s in unit_of(case).steps if s.id == step.after)
                enter(case, previous, now)
            else:
                complete(case, step, now)
            dispatch(key, now)
    end = max((a.completed for a in activities), default=float(spec.minutes))
    return SimRun(
        cases=tuple(c.model_copy(update={"finished": finished.get(c.id)}) for c in cases.values()),
        activities=tuple(sorted(activities, key=lambda a: (a.started, a.case, a.step))),
        resources=resources,
        end=max(end, float(spec.minutes)),
    )


# --- Measures (B112.6) ----------------------------------------------------------------------


class CaseMeasure(Value):
    id: str
    unit: str
    lead: float
    touch: float
    waiting: float
    handoffs: int
    rework_loops: int


class ProcessMeasures(Value):
    cases: tuple[CaseMeasure, ...]
    lead_mean: float
    lead_median: float
    lead_p90: float
    touch_mean: float
    waiting_mean: float
    waiting_by_step: dict[str, float]
    utilisation: dict[str, float]
    overtime_minutes: dict[str, float]
    handoffs_mean: float
    rework_mean: float
    approval_delay_mean: float
    # The share of finished cases a person decided on (a step on a person role): a
    # counter-measure for changes that route cases away from people (note 113).
    person_share: float
    sla_attainment: float
    unfinished: int


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def _mean(values: list[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def process_measures(run: SimRun, spec: SimSpec) -> ProcessMeasures:
    by_case: dict[str, list[Activity]] = {}
    for activity in run.activities:
        by_case.setdefault(activity.case, []).append(activity)
    measures: list[CaseMeasure] = []
    for case in run.cases:
        if case.finished is None:
            continue
        mine = sorted(by_case.get(case.id, []), key=lambda a: a.started)
        roles = [a.role for a in mine]
        measures.append(
            CaseMeasure(
                id=case.id,
                unit=case.unit,
                lead=case.finished - case.arrived,
                touch=sum(a.completed - a.started for a in mine),
                waiting=sum(a.started - a.queued for a in mine),
                handoffs=sum(1 for x, y in itertools.pairwise(roles) if x != y),
                rework_loops=sum(1 for a in mine if a.rework),
            )
        )
    utilisation: dict[str, float] = {}
    overtime: dict[str, float] = {}
    for key, resource in sorted(run.resources.items()):
        unit, role = key.split(".", 1)
        mine = [a for a in run.activities if a.unit == unit and a.role == role]
        if not mine:
            continue
        inside = sum(open_minutes(resource.calendar, a.started, a.completed) for a in mine)
        total = sum(a.completed - a.started for a in mine)
        available = resource.servers * open_minutes(resource.calendar, 0.0, run.end)
        utilisation[key] = min(1.0, inside / available) if available else 0.0
        overtime[key] = total - inside
    steps: dict[str, list[float]] = {}
    for activity in run.activities:
        steps.setdefault(f"{activity.unit}.{activity.step}", []).append(
            activity.started - activity.queued
        )
    people = {k for k, r in run.resources.items() if r.person}
    leads = [m.lead for m in measures]
    return ProcessMeasures(
        cases=tuple(measures),
        lead_mean=_mean(leads),
        lead_median=statistics.median(leads) if leads else 0.0,
        lead_p90=_quantile(leads, 0.9),
        touch_mean=_mean([m.touch for m in measures]),
        waiting_mean=_mean([m.waiting for m in measures]),
        waiting_by_step={k: _mean(v) for k, v in sorted(steps.items())},
        utilisation=utilisation,
        overtime_minutes=overtime,
        handoffs_mean=_mean([float(m.handoffs) for m in measures]),
        rework_mean=_mean([float(m.rework_loops) for m in measures]),
        approval_delay_mean=_mean(
            [a.started - a.queued for a in run.activities if f"{a.unit}.{a.role}" in people]
        ),
        sla_attainment=_mean([1.0 if m.lead <= spec.sla_minutes else 0.0 for m in measures]),
        unfinished=sum(1 for c in run.cases if c.finished is None),
        person_share=_mean(
            [
                1.0 if any(f"{a.unit}.{a.role}" in people for a in by_case.get(m.id, [])) else 0.0
                for m in measures
            ]
        ),
    )


# --- OCEL 2.0 (B112.8) ----------------------------------------------------------------------


def to_ocel(run: SimRun, start: datetime) -> dict[str, Any]:
    """The run as OCEL 2.0 JSON: objects `case` and `role`, a start and a complete event per
    activity related to its case (qualifier `case`) and its role (`resource`)."""

    def at(minute: float) -> str:
        return (start + timedelta(minutes=minute)).isoformat()

    raw: list[tuple[float, int, dict[str, Any]]] = []
    for index, activity in enumerate(run.activities):
        relationships = [
            {"objectId": activity.case, "qualifier": "case"},
            {"objectId": f"{activity.unit}.{activity.role}", "qualifier": "resource"},
        ]
        for phase, minute in (("start", activity.started), ("complete", activity.completed)):
            raw.append(
                (
                    minute,
                    2 * index + (phase == "complete"),
                    {
                        "id": f"e{index}-{phase}",
                        "type": f"{phase} {activity.step}",
                        "time": at(minute),
                        "attributes": [],
                        "relationships": relationships,
                    },
                )
            )
    events = [e for _, _, e in sorted(raw, key=lambda r: (r[0], r[1]))]
    types = sorted({e["type"] for e in events})
    return {
        "objectTypes": [{"name": "case", "attributes": []}, {"name": "role", "attributes": []}],
        "eventTypes": [{"name": t, "attributes": []} for t in types],
        "objects": [
            *({"id": c.id, "type": "case", "attributes": []} for c in run.cases),
            *({"id": k, "type": "role", "attributes": []} for k in sorted(run.resources)),
        ],
        "events": events,
    }


# --- Paired designs (note 112 §5) -----------------------------------------------------------


class DesignComparison(Value):
    """Design b minus design a on one seed: per finished case its lead time, and the means."""

    lead_differences: dict[str, float]
    lead_mean_difference: float
    waiting_mean_difference: float


def compare_designs(a: Organisation, b: Organisation, spec: SimSpec) -> DesignComparison | Problems:
    first, second = simulate(a, spec), simulate(b, spec)
    if isinstance(first, tuple):
        return first
    if isinstance(second, tuple):
        return second
    leads = {c.id: c.finished - c.arrived for c in first.cases if c.finished is not None}
    differences = {
        c.id: (c.finished - c.arrived) - leads[c.id]
        for c in second.cases
        if c.finished is not None and c.id in leads
    }
    mine, theirs = process_measures(first, spec), process_measures(second, spec)
    return DesignComparison(
        lead_differences=differences,
        lead_mean_difference=_mean(list(differences.values())),
        waiting_mean_difference=theirs.waiting_mean - mine.waiting_mean,
    )
