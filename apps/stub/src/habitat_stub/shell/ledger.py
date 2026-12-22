"""The stub's only state (design note 068): what it served per model, the calls in flight,
each request's arrivals and the prefix cache. Answers never depend on it; latency and
throttling depend on the arrivals, usage on the cache."""

from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from habitat_stub.core.calibration import StubCalibration, apply
from habitat_stub.core.script import StubScript, Timing, default_script

CACHE_LIMIT = 2_000_000  # prefix digests kept per model before the oldest half is dropped


class ModelStats(BaseModel):
    calls: int = 0
    throttled: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    latency_seconds: float = 0.0


class Stats(BaseModel):
    """The provider-side ledger: what the stub served, per model."""

    models: dict[str, ModelStats]
    in_flight: int
    script_seed: int
    throttle_rate: float


@dataclass
class Ledger:
    stats: dict[str, ModelStats] = field(default_factory=lambda: dict[str, ModelStats]())
    in_flight: int = 0
    arrivals: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    cache: dict[str, dict[str, None]] = field(default_factory=lambda: dict[str, dict[str, None]]())

    def model(self, name: str) -> ModelStats:
        return self.stats.setdefault(name, ModelStats())

    def arrived(self, digest: str) -> int:
        """How many times this request arrived before."""
        before = self.arrivals.get(digest, 0)
        self.arrivals[digest] = before + 1
        return before

    def remember(self, model: str, blocks: tuple[str, ...]) -> None:
        seen = self.cache.setdefault(model, {})
        for block in blocks:
            seen[block] = None
        if len(seen) > CACHE_LIMIT:
            for block in list(seen)[: len(seen) // 2]:
                del seen[block]


def latency_range(text: str) -> Timing:
    """`LOW:HIGH` in seconds, for example `1:3` or `0.2:0.6`."""
    low, _, high = text.partition(":")
    return Timing(low=float(low), high=float(high or low))


def load_calibration(path: Path) -> StubCalibration:
    """A calibration file `habitat-stub calibrate` wrote (design note 088)."""
    return StubCalibration.model_validate_json(path.read_text(encoding="utf-8"))


def load_script(
    path: Path | None,
    *,
    seed: int | None = None,
    throttle: float | None = None,
    latency: str | None = None,
    capacity: int | None = None,
    calibration: StubCalibration | None = None,
) -> StubScript:
    """The script from a file, or the default; the options override what it says. A
    calibration is applied last: its personas replay their samples whatever the latency
    range, which still times the personas it leaves uncalibrated (note 088)."""
    timing = latency_range(latency) if latency else None
    found = (
        StubScript.model_validate_json(path.read_text(encoding="utf-8"))
        if path is not None
        else default_script(timing)
    )
    if timing is not None and path is not None:
        found = found.model_copy(
            update={
                "models": {
                    m: p.model_copy(update={"timing": timing}) for m, p in found.models.items()
                }
            }
        )
    update: dict[str, object] = {}
    if seed is not None:
        update["seed"] = seed
    if throttle is not None:
        update["throttle_rate"] = throttle
    if capacity is not None:
        update["capacity"] = capacity
    script = StubScript.model_validate({**found.model_dump(), **update})
    return apply(script, calibration) if calibration is not None else script
