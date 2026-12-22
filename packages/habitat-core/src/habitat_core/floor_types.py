"""Values the office floor's events carry: bundles, plans, memories, usage (notes 031 to 033).

They sit apart from the engine so the event module can import them without the engine.
"""

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from .canonical import canonical_json, sha256_hex
from .domain import Value
from .harness import ArtefactId, PluginName

Regime = Literal["fixed", "dispatcher", "self_organised"]
ExecutorKind = Literal["synthetic", "matrix", "live"]
MemoryKind = Literal["observation", "plan"]
PlanTrigger = Literal["day_start", "queue_shift"]

_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clock_time(value: str) -> str:
    if not _CLOCK.match(value):
        raise ValueError(f"{value!r} is not a time of day as HH:MM")
    return value


ClockTime = Annotated[str, AfterValidator(_clock_time)]


def _unset(value: object) -> bool:
    """Fields added to a recorded value are omitted when unset, so its hash holds."""
    return value is None or value == {}


def minutes_of(time: str) -> int:
    """Minutes since midnight of a `HH:MM` time."""
    hours, minutes = _clock_time(time).split(":")
    return int(hours) * 60 + int(minutes)


def time_of(minutes: int) -> str:
    """The `HH:MM` time of minutes since midnight, wrapping at a day."""
    total = minutes % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


class UsageTotals(Value):
    """Token usage summed over a step's model calls: input, cached input and output apart."""

    calls: int = Field(default=0, ge=0)
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens


def add_usage(a: UsageTotals | None, b: UsageTotals | None) -> UsageTotals | None:
    if a is None:
        return b
    if b is None:
        return a
    return UsageTotals(
        calls=a.calls + b.calls,
        input_tokens=a.input_tokens + b.input_tokens,
        cached_input_tokens=a.cached_input_tokens + b.cached_input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
    )


class AgentBundle(Value):
    """What an agent works with for a day: read from the workspace run's registry."""

    agent: str
    home: str
    context: str | None = None
    harness: str
    # Module name to the model it is routed to, for example "ollama/gemma4:e2b-16k".
    models: dict[str, str] = Field(default_factory=dict)
    owned: bool = False
    # Design note 066: the harness profile the agent runs that day and the plugins it names,
    # omitted when unset so days recorded before keep their hash.
    profile: ArtefactId | None = Field(default=None, exclude_if=_unset)
    plugins: dict[PluginName, ArtefactId] = Field(
        default_factory=dict[PluginName, ArtefactId], exclude_if=_unset
    )


class PlanBlock(Value):
    """Work in `department` until `until` (local time)."""

    department: str
    until: ClockTime


class Memory(Value):
    """One entry of an agent's memory stream (note 033). The id is the digest of the rest."""

    id: str
    kind: MemoryKind
    text: Annotated[str, Field(min_length=1, max_length=600)]
    minute: int = Field(ge=0)
    importance: int = Field(ge=1, le=10)
    department: str | None = None
    cites: tuple[str, ...] = ()


def memory_id(
    agent: str,
    kind: MemoryKind,
    text: str,
    minute: int,
    importance: int,
    department: str | None,
    cites: tuple[str, ...],
) -> str:
    body = {
        "agent": agent,
        "kind": kind,
        "text": text,
        "minute": minute,
        "importance": importance,
        "department": department,
        "cites": list(cites),
    }
    return "mem:" + sha256_hex(canonical_json(body))[:24]


def make_memory(
    agent: str,
    kind: MemoryKind,
    text: str,
    minute: int,
    importance: int,
    department: str | None = None,
    cites: tuple[str, ...] = (),
) -> Memory:
    clipped = text if len(text) <= 600 else text[:597] + "..."
    return Memory(
        id=memory_id(agent, kind, clipped, minute, importance, department, cites),
        kind=kind,
        text=clipped,
        minute=minute,
        importance=importance,
        department=department,
        cites=cites,
    )


class QueueView(Value):
    """A badge department's queue as a planner sees it."""

    department: str
    waiting: int = Field(ge=0)
    oldest_wait: int = Field(ge=0)


class PlanView(Value):
    """What an agent knows when it plans (note 033): never another agent's memories."""

    agent: str
    name: str
    badges: tuple[str, ...]
    home: str
    now: ClockTime
    opens: ClockTime
    closes: ClockTime
    queues: tuple[QueueView, ...]
    plan: tuple[PlanBlock, ...] = ()
    memories: tuple[str, ...] = ()


class PlanReply(Value):
    """The planner's answer: blocks, or none and why, with the call's usage."""

    blocks: tuple[PlanBlock, ...] = ()
    reason: str = ""
    usage: UsageTotals | None = None
    planner: str = ""
