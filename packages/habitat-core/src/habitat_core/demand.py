"""Floor settings and demand: hours, walking speed, service level, arrival rates, shocks
(design note 031). Demand is environment, so it lives in the workspace's `floor.yaml`. Pure."""

from typing import Literal, Self

from pydantic import Field, model_validator

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .draws import uniform
from .floor_types import ClockTime, minutes_of


class Shock(Value):
    """A burst of demand: `multiplier` times the rate from `start` for `minutes`."""

    department: str
    start: ClockTime
    minutes: int = Field(ge=1)
    multiplier: float = Field(ge=0)


class FloorSettings(Value):
    version: Literal[0] = 0
    opens: ClockTime = "09:00"
    closes: ClockTime = "17:00"
    walk_tiles_per_minute: int = Field(default=8, ge=1, le=64)
    sla_minutes: int = Field(default=30, ge=1)
    # Cases per hour per department.
    rates: dict[str, float] = Field(default_factory=dict)
    shocks: tuple[Shock, ...] = ()

    @model_validator(mode="after")
    def _hours(self) -> Self:
        if minutes_of(self.closes) <= minutes_of(self.opens):
            raise ValueError("the floor closes after it opens")
        if any(rate < 0 for rate in self.rates.values()):
            raise ValueError("arrival rates are cases per hour, at least 0")
        return self


class FloorOverride(Value):
    """What an experiment changes in `floor.yaml` for every arm (note 032)."""

    rates: dict[str, float] | None = None
    shocks: tuple[Shock, ...] | None = None
    opens: ClockTime | None = None
    closes: ClockTime | None = None


def with_override(settings: FloorSettings, override: FloorOverride | None) -> FloorSettings:
    if override is None:
        return settings
    changes = {k: v for k, v in override.model_dump().items() if v is not None}
    return FloorSettings.model_validate({**settings.model_dump(), **changes})


def scaled(settings: FloorSettings, factor: float) -> FloorSettings:
    """Every rate times `factor`: the live floor runs local models far below office demand."""
    return settings.model_copy(update={"rates": {d: r * factor for d, r in settings.rates.items()}})


def settings_digest(settings: FloorSettings) -> str:
    return "sha256:" + sha256_hex(canonical_json(settings.model_dump(mode="json")))


def rate_at(settings: FloorSettings, department: str, local_minute: int) -> float:
    """Cases per hour in `department` at a minute of the day, shocks applied."""
    rate = settings.rates.get(department, 0.0)
    for shock in settings.shocks:
        start = minutes_of(shock.start)
        if shock.department == department and start <= local_minute < start + shock.minutes:
            rate *= shock.multiplier
    return rate


def arrivals(
    settings: FloorSettings,
    seed: int,
    day: int,
    local_minute: int,
    departments: tuple[str, ...],
) -> tuple[str, ...]:
    """The departments that receive a case this minute, in organisation order."""
    if not minutes_of(settings.opens) <= local_minute < minutes_of(settings.closes):
        return ()
    return tuple(
        d
        for d in departments
        if uniform(seed, "arrival", day, local_minute, d) < rate_at(settings, d, local_minute) / 60
    )


def pick_task(
    tasks: tuple[str, ...], seed: int, day: int, local_minute: int, department: str
) -> str:
    if not tasks:
        raise ValueError(f"{department} has no floor tasks")
    index = int(uniform(seed, "task", day, local_minute, department) * len(tasks))
    return tasks[min(index, len(tasks) - 1)]
