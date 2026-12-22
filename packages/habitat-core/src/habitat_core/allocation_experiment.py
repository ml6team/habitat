"""The allocation experiment: its spec, the measures of one simulated day, and the report
over seeds (design note 032). Pure."""

import statistics
from collections.abc import Mapping, Sequence
from typing import Literal, Self

from pydantic import Field, ValidationError, model_validator

from .demand import FloorOverride
from .domain import Value
from .events import (
    AgentMoved,
    CaseHandedOff,
    DayEnded,
    DayStarted,
    EpisodeCompleted,
    EpisodeStarted,
    ExperimentStarted,
    Log,
    PlanMade,
)
from .floor_types import Regime
from .floor_view import floor_view
from .problems import Problem, Problems
from .town import walk_minutes

# Two-sided 95% t quantiles by degrees of freedom; 1.96 beyond the table.
_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306,
        9: 2.262, 10: 2.228, 15: 2.131, 20: 2.086, 30: 2.042}  # fmt: skip


class AllocationArm(Value):
    regime: Regime


class MatrixSpec(Value):
    tasks: int = Field(default=3, ge=1, le=20)
    k: int = Field(default=2, ge=1, le=8)
    by: Literal["behaviour", "agent"] = "behaviour"


class AllocationBudget(Value):
    plans: int = Field(default=4, ge=1, le=12)


class AllocationSpec(Value):
    """`constitution/experiments/allocation.yaml`."""

    version: Literal[0]
    kind: Literal["allocation"]
    departments: tuple[str, ...] = Field(min_length=1)
    seeds: tuple[int, ...] = Field(min_length=1)
    days: int = Field(default=1, ge=1, le=5)
    matrix: MatrixSpec = MatrixSpec()
    floor: FloorOverride | None = None
    budget: AllocationBudget = AllocationBudget()
    arms: dict[str, AllocationArm] = Field(min_length=1)

    @model_validator(mode="after")
    def _distinct_seeds(self) -> Self:
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("seeds must be distinct")
        return self


def spec_kind(data: object) -> str:
    """The experiment kind a spec file declares, before it is validated."""
    if isinstance(data, Mapping):
        kind = data.get("kind", "context")  # type: ignore[union-attr]
        return kind if isinstance(kind, str) else "context"
    return "context"


def load_allocation_spec(
    data: object, file: str, departments: tuple[str, ...]
) -> AllocationSpec | Problems:
    """The spec, or every problem naming its arm or field (B032.8)."""

    def problem(message: str, path: str | None) -> Problem:
        return Problem(code="invalid_experiment", message=message, file=file, path=path)

    try:
        spec = AllocationSpec.model_validate(data)
    except ValidationError as error:
        return tuple(
            problem(item["msg"], ".".join(str(part) for part in item["loc"]) or None)
            for item in error.errors(include_input=False, include_url=False)
        )
    unknown = sorted(set(spec.departments) - set(departments))
    if unknown:
        return (problem(f"departments not in the workspace: {', '.join(unknown)}", "departments"),)
    return spec


class DayMeasures(Value):
    """What one arm's run produced, folded from its log (B032.9)."""

    completed: int
    verified: int
    tokens: int
    verified_per_1k_tokens: float | None
    backlog: int
    sla_misses: int
    handoffs: int
    cache_proxy: float | None
    walking_minutes: int
    planning_share: float | None


def day_measures(log: Log) -> DayMeasures:
    payloads = [e.payload for e in log]
    done = [p for p in payloads if isinstance(p, EpisodeCompleted)]
    plans = [p for p in payloads if isinstance(p, PlanMade)]
    work_tokens = sum(p.usage.tokens for p in done if p.usage)
    plan_tokens = sum(p.usage.tokens for p in plans if p.usage)
    tokens = work_tokens + plan_tokens
    verified = sum(1 for p in done if p.passed)
    speed = next((p.walk_tiles_per_minute for p in payloads if isinstance(p, DayStarted)), 8)
    previous: dict[str, str] = {}
    stayed: list[bool] = []
    for payload in payloads:
        if isinstance(payload, DayStarted):
            previous = {}
        elif isinstance(payload, EpisodeStarted):
            if payload.agent in previous:
                stayed.append(previous[payload.agent] == payload.department)
            previous[payload.agent] = payload.department
    view = floor_view(log)
    return DayMeasures(
        completed=len(done),
        verified=verified,
        tokens=tokens,
        verified_per_1k_tokens=verified / tokens * 1000 if tokens else None,
        backlog=sum(sum(p.backlog.values()) for p in payloads if isinstance(p, DayEnded)),
        sla_misses=sum(d.sla_misses for d in view.departments),
        handoffs=sum(1 for p in payloads if isinstance(p, CaseHandedOff)),
        cache_proxy=sum(stayed) / len(stayed) if stayed else None,
        walking_minutes=sum(
            walk_minutes(p.path, speed) for p in payloads if isinstance(p, AgentMoved)
        ),
        planning_share=plan_tokens / tokens if tokens else None,
    )


class Interval(Value):
    mean: float
    low: float
    high: float
    n: int


def interval(values: Sequence[float]) -> Interval | None:
    """Mean with a 95% t interval over seeds; a single run has a zero-width interval."""
    if not values:
        return None
    mean = statistics.fmean(values)
    if len(values) < 2:
        return Interval(mean=mean, low=mean, high=mean, n=1)
    df = len(values) - 1
    t = next((_T95[k] for k in sorted(_T95) if k >= df), 1.96)
    half = t * statistics.stdev(values) / len(values) ** 0.5
    return Interval(mean=mean, low=mean - half, high=mean + half, n=len(values))


MEASURES = (
    "verified",
    "completed",
    "verified_per_1k_tokens",
    "backlog",
    "sla_misses",
    "handoffs",
    "cache_proxy",
    "walking_minutes",
    "planning_share",
)


class AllocationArmReport(Value):
    arm: str
    regime: str
    runs: tuple[DayMeasures, ...]
    summary: dict[str, Interval | None]


def allocation_report(arm: str, regime: str, logs: Sequence[Log]) -> AllocationArmReport:
    """Fold the arm's runs (one per seed) into its measures with intervals."""
    mine = [
        log
        for log in logs
        if any(isinstance(e.payload, ExperimentStarted) and e.payload.arm == arm for e in log)
    ]
    runs = tuple(day_measures(log) for log in mine)
    summary: dict[str, Interval | None] = {}
    for name in MEASURES:
        values = [float(v) for run in runs if (v := getattr(run, name)) is not None]
        summary[name] = interval(values)
    return AllocationArmReport(arm=arm, regime=regime, runs=runs, summary=summary)
