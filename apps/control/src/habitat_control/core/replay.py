"""Replay pacing and paging over an event log (design note 005). Pure."""

from habitat_core.events import ClockAdvanced, Envelope, Log
from pydantic import BaseModel, ConfigDict

SECONDS_PER_SIMULATED_MINUTE = 1.0
MAX_SPEED = 1000.0


class Scheduled(BaseModel):
    model_config = ConfigDict(frozen=True)

    delay: float
    envelope: Envelope


def schedule(log: Log, speed: float) -> tuple[Scheduled, ...]:
    """Delay before each envelope: simulated minutes since the previous tick, divided by speed."""
    if not 0 < speed <= MAX_SPEED:
        raise ValueError(f"speed must be in (0, {MAX_SPEED:g}]")
    scheduled: list[Scheduled] = []
    previous: int | None = None
    for envelope in log:
        delay = 0.0
        if isinstance(envelope.payload, ClockAdvanced):
            minute = envelope.payload.minute
            if previous is not None:
                delay = max(0, minute - previous) * SECONDS_PER_SIMULATED_MINUTE / speed
            previous = minute
        scheduled.append(Scheduled(delay=delay, envelope=envelope))
    return tuple(scheduled)


def page(log: Log, after: int, limit: int) -> tuple[Envelope, ...]:
    return tuple(e for e in log if e.seq > after)[:limit]


def since(log: Log, from_seq: int) -> Log:
    return tuple(e for e in log if e.seq >= from_seq)
