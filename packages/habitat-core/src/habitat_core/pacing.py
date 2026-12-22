"""Episodes in parallel against one backend: slots, a ramp, a halving on sustained
throttling, and the wait before a throttled call tries again (design note 069). Pure.

A backend's `Pacing` comes from `models.yaml`. A process that runs episodes keeps one
`Slots` value per backend: `admit` takes a slot, `finish` returns it with the episode's
calls and throttled answers, and the limit ramps up by one per clean episode and halves when
the throttled share over a window of episodes is above the ceiling. A throttled call waits a
truncated exponential backoff with jitter; the jitter's draw is passed in, never taken here.
"""

import math
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

DEFAULT_RAMP_FROM: Final = 4


class _Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Backoff(_Value):
    """How a throttled call (HTTP 429) waits: `min(cap, base * factor**(n - 1) + jitter * u)`
    seconds before retry n, for at most `attempts` attempts in all."""

    attempts: int = Field(default=6, ge=1, le=20)
    base: float = Field(default=1.0, ge=0, le=600)
    factor: float = Field(default=2.0, ge=1, le=10)
    cap: float = Field(default=32.0, ge=0, le=3600)
    jitter: float = Field(default=1.0, ge=0, le=600)


class Pacing(_Value):
    """A backend's parallelism: `slots` episodes in flight per process at most, starting at
    `ramp_from`; the slots halve when more than `throttle_ceiling` of the calls of the last
    `window` finished episodes were throttled."""

    slots: int = Field(ge=1, le=256)
    ramp_from: int | None = Field(default=None, ge=1, le=256)
    throttle_ceiling: float = Field(default=0.2, ge=0, le=1)
    window: int = Field(default=8, ge=1, le=256)
    backoff: Backoff = Backoff()

    @property
    def start(self) -> int:
        return min(self.slots, self.ramp_from or DEFAULT_RAMP_FROM)


# A backend without pacing runs one episode at a time, as before parallel episodes.
UNPACED: Final = Pacing(slots=1, ramp_from=1)


class Slots(_Value):
    """One backend's slots in one process: the limit now, the episodes in flight, and the
    finished episodes' (calls, throttled answers) since the limit last halved."""

    ceiling: int = Field(ge=1)
    limit: int = Field(ge=1)
    in_flight: int = Field(default=0, ge=0)
    window: tuple[tuple[int, int], ...] = ()


def wait(backoff: Backoff, retry: int, draw: float) -> float:
    """Seconds to wait before retry `retry` (1 is the first retry); `draw` in [0, 1)."""
    if retry < 1:
        raise ValueError("retries count from 1")
    try:
        exponential = backoff.base * backoff.factor ** (retry - 1)
    except OverflowError:
        return backoff.cap
    return min(backoff.cap, exponential + backoff.jitter * min(max(draw, 0.0), 1.0))


def opened(pacing: Pacing | None) -> Slots:
    """A backend's slots when a run starts: its ramp's first step."""
    found = pacing or UNPACED
    return Slots(ceiling=found.slots, limit=found.start)


def admit(slots: Slots) -> Slots | None:
    """One more episode in flight, or none when every slot is taken."""
    if slots.in_flight >= slots.limit:
        return None
    return slots.model_copy(update={"in_flight": slots.in_flight + 1})


def _share(entries: tuple[tuple[int, int], ...]) -> float:
    calls = sum(c for c, _ in entries)
    return sum(t for _, t in entries) / calls if calls else 0.0


def finish(slots: Slots, pacing: Pacing | None, calls: int, throttled: int) -> Slots:
    """An episode is done with its slot. A full window above the ceiling halves the limit and
    starts the window over; otherwise an episode at or below the ceiling adds one slot."""
    found = pacing or UNPACED
    in_flight = max(0, slots.in_flight - 1)
    window = (*slots.window, (max(0, calls), max(0, min(throttled, calls))))[-found.window :]
    if len(window) >= found.window and _share(window) > found.throttle_ceiling:
        return slots.model_copy(
            update={"in_flight": in_flight, "limit": max(1, slots.limit // 2), "window": ()}
        )
    clean = _share(window[-1:]) <= found.throttle_ceiling
    limit = min(slots.ceiling, slots.limit + 1) if clean else slots.limit
    return slots.model_copy(update={"in_flight": in_flight, "limit": limit, "window": window})


def plain_waves(episodes: int, slots: int) -> int:
    """the speed arithmetic: episodes ÷ slots, rounded up."""
    return math.ceil(max(0, episodes) / max(1, slots))


def ramped_waves(episodes: int, pacing: Pacing | None) -> int:
    """Waves of equally long, unthrottled episodes under the ramp: each wave runs as many
    episodes as the limit allows, and each finished episode adds a slot."""
    found = pacing or UNPACED
    remaining, limit, waves = max(0, episodes), found.start, 0
    while remaining > 0:
        ran = min(limit, remaining)
        remaining -= ran
        limit = min(found.slots, limit + ran)
        waves += 1
    return waves


def expected_wait(backoff: Backoff, rate: float) -> float:
    """Seconds a call is expected to wait in backoff when each attempt is throttled with
    probability `rate`: the n-th retry happens with probability rate**n."""
    found = 0.0
    for retry in range(1, backoff.attempts):
        try:
            exponential = backoff.base * backoff.factor ** (retry - 1)
        except OverflowError:
            exponential = backoff.cap
        found += rate**retry * min(backoff.cap, exponential + backoff.jitter / 2)
    return found
