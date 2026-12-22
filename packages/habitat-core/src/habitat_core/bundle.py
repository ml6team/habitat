"""Design note 172, parts 1 and 3: what an export must tell Habitat (the bundle), and the
strongest output its evidence warrants. Pure, and general: the contract names no domain's
words, only work, cases, agents, tools and outcomes.

Times are seconds from the start of the source's window, on the manifest's clock.
"""

from collections.abc import Mapping
from typing import Final, Literal

from pydantic import Field, model_validator

from .domain import Value

LinkKind = Literal["retry", "reopen", "cross_trace", "parent", "causal"]
EventKind = Literal["message", "tool_call", "tool_result", "handover", "action"]
Speaker = Literal["customer", "agent", "person", "tool"]
Authority = Literal["verifier", "person", "judge", "signal", "complaint"]
# What an outcome says: the work succeeded, failed, or was refused as the process permits.
Said = Literal["success", "failure", "refusal"]
Use = Literal["learning", "held_out", "report"]

# B172.6: the authorities, highest first: the highest present decides; the first two are
# trusted.
AUTHORITIES: Final[tuple[Authority, ...]] = ("verifier", "person", "judge", "signal", "complaint")
TRUSTED: Final[frozenset[Authority]] = frozenset({"verifier", "person"})


class Link(Value):
    """A link from an event to another event of the bundle, certain or not."""

    kind: LinkKind
    to: str = Field(min_length=1)
    certain: bool = True


class Event(Value):
    """One event of the work graph: a stable key, its case and grouping keys, its trace and
    parent, its kind, actor and time, and its links. `group` is the source's own grouping
    key (empty: none stated)."""

    key: str = Field(min_length=1)
    case: str = Field(min_length=1)
    group: str = ""
    trace: str = Field(min_length=1)
    parent: str = ""
    kind: EventKind
    actor: str = Field(min_length=1)
    speaker: Speaker = "agent"
    at: float = Field(ge=0)
    text: str = ""
    tool: str = ""
    # A tool result's error code (empty: it succeeded).
    error: str = ""
    # A stated hand-over's receiver.
    to: str = ""
    links: tuple[Link, ...] = ()


class Window(Value):
    start: float = Field(default=0.0, ge=0)
    end: float = Field(gt=0)


class SliceGap(Value):
    """A slice the export does not cover, with why."""

    slice: str = Field(min_length=1)
    why: str = ""


class Manifest(Value):
    """B172.7: what the source says of itself."""

    environment: str = Field(min_length=1)
    window: Window
    sampling: str = "every case in the window"
    exclusions: tuple[str, ...] = ()
    source_keys: tuple[str, ...] = ()
    clock: str = "UTC"
    adapter: str = ""
    adapter_digest: str = ""
    content_digest: str = ""
    export_version: str = "1"
    redaction: str = ""
    allowed_uses: tuple[Use, ...] = ("learning",)
    missing: tuple[SliceGap, ...] = ()


class AgentDefinition(Value):
    """One version of an agent and its effective interval (`until` none: still in effect)."""

    agent: str = Field(min_length=1)
    version: int = Field(ge=1)
    since: float = Field(default=0.0, ge=0)
    until: float | None = None
    department: str = ""
    role: str = ""
    digest: str = ""
    model: str = ""
    tools: tuple[str, ...] = ()
    provenance: str = ""


class ProcessDefinition(Value):
    """One version of a process: its states, permitted transitions, approved writes and
    escalation paths, and its effective interval."""

    process: str = Field(min_length=1)
    version: int = Field(ge=1)
    since: float = Field(default=0.0, ge=0)
    until: float | None = None
    states: tuple[str, ...] = ()
    transitions: tuple[tuple[str, str], ...] = ()
    approved_writes: tuple[str, ...] = ()
    escalation: tuple[str, ...] = ()


class Outcome(Value):
    """A raw judgment of one case: who gave it, what it says, when, and from when it is final
    (`matures`; none: at once)."""

    key: str = Field(min_length=1)
    case: str = Field(min_length=1)
    authority: Authority
    said: Said
    at: float = Field(ge=0)
    matures: float | None = None
    rubric: str = ""
    confidence: float | None = Field(default=None, ge=0, le=1)
    lineage: str = ""


class Capabilities(Value):
    """What can be evaluated from the export: full context at decisions, a reconstructable
    prefix and policy, resettable state, faithful simulators of the tools, a trusted verifier,
    fresh later work, and independently evaluated later deployment data."""

    full_context: bool = False
    prefix_and_policy: bool = False
    resettable: bool = False
    simulators: bool = False
    trusted_verifier: bool = False
    fresh_work: bool = False
    later_deployment: bool = False


class Bundle(Value):
    """B172: the six parts of an export."""

    manifest: Manifest
    events: tuple[Event, ...]
    agents: tuple[AgentDefinition, ...] = ()
    processes: tuple[ProcessDefinition, ...] = ()
    outcomes: tuple[Outcome, ...] = ()
    capabilities: Capabilities = Capabilities()

    @model_validator(mode="after")
    def _versions_apart(self) -> "Bundle":
        for a in self.agents:
            for b in self.agents:
                overlap = a.since < (b.until if b.until is not None else float("inf"))
                if a is not b and a.agent == b.agent and a.version == b.version and overlap:
                    raise ValueError(f"{a.agent} version {a.version} is defined twice")
        return self


# --- Part 3: the evidence the lab may report ----------------------------------------------------

RUNGS: Final = (
    "observed patterns and instrumentation needs; no success rate inferred from silence",
    "a descriptive diagnosis, affected volume, uncertainty, rival explanations and a proposed test",
    "a decision comparison with explicit coverage, stopping at a changed action whose next "
    "tool result or customer reply is unknown",
    "a controlled replay estimate within that environment, after validation",
    "a comparison against the registered target with drift checks; a before-and-after export "
    "stays observational",
)
# A proposal: below this share of reliable labels in every slice, a bundle is read at the
# first rung whatever its capabilities claim.
LEAST_RELIABLE: Final = 0.5


def warranted(capabilities: Capabilities, coverage: Mapping[str, float], versioned: bool) -> str:
    """B172.10: the strongest output the evidence warrants, in words."""
    if not any(share >= LEAST_RELIABLE for share in coverage.values()):
        return RUNGS[0]
    if capabilities.later_deployment:
        return RUNGS[4]
    replay = (
        capabilities.resettable and capabilities.simulators and capabilities.trusted_verifier
        and capabilities.fresh_work
    )  # fmt: skip
    if replay:
        return RUNGS[3]
    if capabilities.prefix_and_policy:
        return RUNGS[2]
    return RUNGS[1] if versioned else RUNGS[0]
