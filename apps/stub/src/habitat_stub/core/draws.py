"""Seeded draws for latency and throttling (design note 068). Pure.

A draw is a function of the script's seed, the request's digest, how many times that
digest arrived before, and what the draw is for: a retried call gets a fresh draw, and the
same requests get the same draws in any order.
"""

import hashlib
import json
from collections.abc import Mapping

from habitat_stub.core.script import Persona, Sample, StubScript, Timing

SCALE = float(16**13)


def request_digest(model: str, body: Mapping[str, object]) -> str:
    """What decides an answer: the model, the messages and the tools offered."""
    key = {"model": model, "messages": body.get("messages"), "tools": body.get("tools")}
    return hashlib.sha256(json.dumps(key, sort_keys=True, default=str).encode()).hexdigest()


def uniform(seed: int, digest: str, occurrence: int, purpose: str) -> float:
    """A number in [0, 1)."""
    text = f"{seed}:{digest}:{occurrence}:{purpose}"
    return int(hashlib.sha256(text.encode()).hexdigest()[:13], 16) / SCALE


def sample(persona: Persona, draw: float) -> Sample | None:
    """A calibrated persona's recorded call for this draw (note 088); none uncalibrated."""
    if not persona.samples:
        return None
    return persona.samples[min(int(draw * len(persona.samples)), len(persona.samples) - 1)]


def latency(timing: Timing, draw: float) -> float:
    if timing.recorded:
        return timing.recorded[min(int(draw * len(timing.recorded)), len(timing.recorded) - 1)]
    return timing.low + draw * (timing.high - timing.low)


def throttled(script: StubScript, draw: float, in_flight: int) -> bool:
    """Throttled at the script's rate, and whenever the calls already in flight fill the
    capacity."""
    full = script.capacity is not None and in_flight >= script.capacity
    return full or draw < script.throttle_rate
