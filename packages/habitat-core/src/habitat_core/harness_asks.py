"""What control asks of the learn service's agents in a loop of the learning harness, and
what they answer (design note 159 §3 and §4, "How step 3 is built"). Pure values.

Every ask names the agent's two models (the experiment's lab runner model and the second
model for reading in bulk, both already tagged for the meter), the MCP servers whose tools
the agent holds, and its caps. An answer never raises for a failed agent: it then holds an
error text and nothing else, with what the run used.

No ask holds a held-out task, a held-out case or a count per held-out task (B159.56): the
counts of a class on the two partitions (`ClassCounts`) are all an agent learns of the
held-out partition.
"""

from typing import Final, Literal

from pydantic import Field, JsonValue

from .dataset import ClassCounts, Diagnosis
from .domain import ModelEndpoint, Value
from .episodes import Usage
from .harness_loop import LoopState
from .harness_records import AgentCaps, ImprovementPlan, LoopResult, MemoryEntry

# `LegalMove` lives with the records, so that an ask can hold a loop's state; it is an ask's
# value and is imported from here.
from .harness_records import LegalMove as LegalMove
from .learning import AttemptRequest, AttemptResult


def _empty(value: object) -> bool:
    return not value


def _none(value: object) -> bool:
    return value is None


# The question control puts to the diagnostic agent when a `diagnose` names none.
DIAGNOSE_QUESTION: Final = (
    "Where and why does the organisation's work fail, and what is the biggest lever?"
)


class ServerAddress(Value):
    """One MCP server an agent's tools come from, over streamable HTTP. Its name prefixes its
    tools' names (`memory_read`); `key` is the agent's key at the gateway, when the server is
    behind it. `tools` narrows what the agent is given of it (empty: every tool it lists).
    An address with a key is the gateway's (design note 160): its listing holds every target
    the key is granted, each tool prefixed with its target, and the agent is given those of
    this server's target, which is `prefix` where it differs from the name (`memory-tracker`
    for the tracker's `memory`)."""

    name: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    url: str = Field(min_length=1)
    key: str | None = Field(default=None, repr=False)
    tools: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    prefix: str = Field(default="", pattern=r"^([a-z][a-z0-9-]*)?$", exclude_if=_empty)


class AgentRun(Value):
    """What every agent's ask holds: its models, its servers and its caps."""

    model: ModelEndpoint
    second_model: ModelEndpoint
    servers: tuple[ServerAddress, ...] = ()
    caps: AgentCaps = AgentCaps()


class AgentUse(Value):
    """What every agent's answer holds: the steps its main model took, the calls its second
    model answered with what they took, the usage of both, and why it returned nothing when
    it failed."""

    iterations: int = Field(default=0, ge=0)
    second_model_calls: int = Field(default=0, ge=0)
    # Design note 164 (B164.4, B164.6): the seconds from the second model's first ask sent to
    # its last answered, and how many of its answers ended at the output cap.
    second_model_seconds: float = Field(default=0.0, ge=0)
    second_model_cut_off: int = Field(default=0, ge=0)
    usage: tuple[Usage, ...] = ()
    error: str | None = None


class Bench(Value):
    """The workshop's state for one ask (B159.66): the layer learners' requests as control
    builds them for an attempt today, by layer (`prompt`, `harness`), each holding the
    agent's context, harness profile, envelope, tools and the class's learning visits as
    failed episodes; the department's policy; the agent's model in words; and the specifics
    of the class's learning cases a change may not carry (B158.6)."""

    attempts: dict[str, AttemptRequest]
    policy: str = ""
    model: str = ""
    leaks: tuple[str, ...] = ()


class PlanAsk(AgentRun):
    """B159.64: a plan for one diagnosis of one agent."""

    experiment: str
    loop: int = Field(ge=1)
    agent: str
    department: str
    diagnosis: Diagnosis
    record: str
    counts: ClassCounts
    # The class's learning cases (ids of the learning partition), which the agent may read.
    learning_cases: tuple[str, ...] = ()
    bench: Bench
    # The experiment's earlier results, in words, newest last.
    earlier: tuple[str, ...] = ()
    # The lab agent's strategy for this agent (step 5), added to its instructions.
    strategy: str = Field(default="", exclude_if=_empty)
    # A change set the precedents hold as adopted for a like class, to start from (B159.93).
    like: tuple[str, ...] = Field(default=(), exclude_if=_empty)


class PlanAnswer(AgentUse):
    plan: ImprovementPlan | None = None


class ImplementAsk(PlanAsk):
    """B159.65: a change set that carries out a plan. `refused` is why control refused the
    change set this agent returned before, when it is asked once more (B159.54)."""

    plan: ImprovementPlan | None = None
    plan_record: str | None = None
    refused: str = ""


class ImplementAnswer(AgentUse):
    """The change set: one learner-shaped change a surface (`AttemptResult.surface` set),
    which control registers one after another, and the agent's summary of it."""

    changes: tuple[AttemptResult, ...] = ()
    summary: str = ""


class TrackAsk(AgentRun):
    """B159.70: what a loop showed, for the tracker agent to remember. `figures` are
    control's, computed by the functions the gate uses; the tracker computes none."""

    experiment: str
    experiment_run: int = Field(ge=1)
    loop: int = Field(ge=1)
    agent: str
    department: str
    diagnosis: Diagnosis | None = None
    record: str | None = None
    plan: ImprovementPlan | None = None
    change_lines: tuple[str, ...] = ()
    result: LoopResult
    figures: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    strategy: str = Field(default="", exclude_if=_empty)


class TrackAnswer(AgentUse):
    """The entries the `memory` server acknowledged, in the order written, and the tracker's
    one-paragraph account of the loop."""

    entries: tuple[MemoryEntry, ...] = ()
    summary: str = ""


# Steps 4 and 5 of note 159: the lab agent chooses the next move; a review is the diagnostic
# agent's second contract; the strategy's part for an agent is added to its instructions.

Reviewed = Literal["supported", "not_supported", "duplicate"]


class LabAsk(AgentRun):
    """B159.90: the next move of a loop. Everything is in words or in record ids control
    holds; no held-out task appears (B159.84). `refused` is why control refused the move this
    agent chose before, when it is asked again (B159.81)."""

    experiment: str
    experiment_run: int = Field(ge=1)
    loop: int = Field(ge=1)
    goals: str
    strategy: str = ""
    strategy_version: int = Field(default=1, ge=1)
    # Where the experiment is: experiment runs, loops, moves, minutes, tokens, held-out uses.
    position: tuple[str, ...] = ()
    # The experiment run's moves so far, each with its result in a line, oldest first.
    moves: tuple[str, ...] = ()
    # The records in hand (diagnoses, plans, change sets, results), each "<id>: <line>".
    records: tuple[str, ...] = ()
    legal: tuple[LegalMove, ...] = Field(min_length=1)
    refused: str = ""
    # B159.98: the entries of the lab agent's own bank this experiment wrote, oldest first,
    # each "<entry> v<version>: <content>"; omitted when empty.
    bank: tuple[str, ...] = Field(default=(), exclude_if=_empty)
    # Design note 160, stage C: what the lab server checks a proposal against. `state` is
    # the loop's state `legal` was computed from (none: the names in `legal` alone). `asks`
    # holds, by move, what control posts with the ask that move leads to beside the move's
    # own arguments and the two models, with no key in it (`diagnose`: the diagnostic
    # agent's servers and caps). Both omitted when unset.
    state: LoopState | None = Field(default=None, exclude_if=_none)
    asks: dict[str, dict[str, JsonValue]] = Field(
        default_factory=dict[str, dict[str, JsonValue]], exclude_if=_empty
    )


class LabAnswer(AgentUse):
    """The move the lab agent chose, with its arguments and its reason; none when it failed.
    `refused_proposals` are the proposals the lab server refused in the run, each "<move>:
    <reason>", in order (design note 160, stage C); omitted when empty."""

    move: str | None = None
    arguments: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])
    reason: str = ""
    refused_proposals: tuple[str, ...] = Field(default=(), exclude_if=_empty)


class ReviewAsk(AgentRun):
    """B159.92: one diagnosis or plan for the diagnostic agent to review against the data.
    `content` is the record as recorded; its author's trajectory is never sent."""

    experiment: str
    loop: int = Field(ge=1)
    record: str
    kind: Literal["diagnosis", "plan"]
    content: dict[str, JsonValue]
    # The other diagnoses of the experiment, "<id>: <class in words>", to name a duplicate.
    others: tuple[str, ...] = ()
    strategy: str = ""


class ReviewAnswer(AgentUse):
    verdict: Reviewed | None = None
    duplicate_of: str | None = None
    reasons: str = ""
