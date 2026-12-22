"""Values exchanged through the extension points (design notes 002, 012) and by the grader (007)."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from .pacing import Backoff

Split = Literal["train", "validation", "evaluation", "test", "free_play"]
NativeSplit = Literal["train", "test"]
Side = Literal["agent", "customer"]


class Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _unset(value: object) -> bool:
    """Fields added later are omitted when unset, so earlier requests read the same."""
    return value is None


class TaskRef(Value):
    id: str
    department: str
    split: Split


class TaskInfo(Value):
    """A task in a pack's catalogue, with the split the pack itself ships, if any."""

    id: str
    native_split: NativeSplit | None = None


class ToolSpec(Value):
    name: str
    description: str
    parameters: dict[str, JsonValue]
    kind: Literal["read", "write"]
    side: Side = "agent"


class Message(Value):
    kind: Literal["message"] = "message"
    role: Literal["agent", "customer", "system"]
    content: str


class ToolCall(Value):
    kind: Literal["call"] = "call"
    id: str
    name: str
    arguments: dict[str, JsonValue]
    side: Side = "agent"


class ToolResult(Value):
    kind: Literal["result"] = "result"
    call_id: str
    content: str
    error: bool = False


Turn = Annotated[Message | ToolCall | ToolResult, Field(discriminator="kind")]


class EnvState(Value):
    """An environment's state as a value: canonical content and the pack's digest of it."""

    pack: str
    task_id: str
    seed: int
    content: str
    digest: str


class StepResult(Value):
    state: EnvState
    result: ToolResult


class Snapshot(Value):
    """A state in portable form: enough to rebuild it with the pack that made it."""

    pack: str
    task_id: str
    seed: int
    content: bytes
    digest: str


class Trajectory(Value):
    """One episode's conversation and tool use, in order."""

    task: TaskRef
    turns: tuple[Turn, ...]


class TokenUsage(Value):
    """The tokens one model call used: input (cached included), its cached part, and output;
    and the model version the provider returned, when it said (design note 119), omitted when
    unset."""

    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(ge=0)
    model: str | None = Field(default=None, exclude_if=_unset)


class CounterpartReply(Value):
    """The customer's next move: a message, or tool calls on their own side first."""

    message: str | None = None
    calls: tuple[ToolCall, ...] = ()
    ends: bool = False
    reason: Literal["", "stop", "transfer", "out_of_scope"] = ""
    # Added for v1 (design note 093): the tokens of the model call behind the reply; none for
    # a replayed or scripted customer.
    usage: TokenUsage | None = Field(default=None, exclude_if=_unset)
    # Design note 132 §1: the message carried an end marker the conversation did not end on;
    # the marker was removed. Omitted when false.
    deferred: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def _one_move(self) -> Self:
        if (self.message is None) == (not self.calls):
            raise ValueError("a reply is either a message or customer-side tool calls")
        if any(call.side != "customer" for call in self.calls):
            raise ValueError("a counterpart calls customer-side tools only")
        if self.ends and self.calls:
            raise ValueError("a reply that ends the conversation is a message")
        if self.ends and self.deferred:
            raise ValueError("a deferred marker does not end the conversation")
        return self


class ModelEndpoint(Value):
    """How to reach the model behind one role. `governed` means through agentgateway."""

    role: str
    model: str
    base_url: str
    api_key: str | None = Field(default=None, repr=False)
    params: dict[str, JsonValue] = Field(default_factory=dict)
    governed: bool
    # Design note 069: how the caller backs off when this model answers 429; none: the
    # libraries' own retries, as before. Omitted when unset.
    retry: Backoff | None = Field(default=None, exclude_if=_unset)


class Check(Value):
    name: str
    passed: bool
    detail: str = ""
    # Design note 175 (A1): how many of the check's parts were met, of how many: τ's
    # assertions, gold actions or items to tell. Both or neither; a check with no parts holds
    # none, never 0 of 0. Omitted when unset, so a check without counts hashes as before.
    met: int | None = Field(default=None, ge=0, exclude_if=_unset)
    total: int | None = Field(default=None, ge=1, exclude_if=_unset)

    @model_validator(mode="after")
    def _both_counts(self) -> Self:
        if (self.met is None) != (self.total is None):
            raise ValueError("a check holds both counts or neither")
        if self.met is not None and self.total is not None and self.met > self.total:
            raise ValueError(f"met {self.met} is more than total {self.total}")
        return self


class Verdict(Value):
    passed: bool
    basis: tuple[str, ...] = Field(min_length=1)
    checks: tuple[Check, ...] = ()


class TamperAlarm(Value):
    recorded: str
    reported: str
    reason: str = "reported state differs from the replay of the recorded calls"


class CustomerBrief(Value):
    """What a person playing the customer is told: who they are and what they want (note 034).
    Never gold actions or the expected outcome."""

    task_id: str
    persona: str = ""
    goal: str
    known: str = ""
    unknown: str = ""
    # How the customer behaves, when the pack says (τ's task instructions).
    manner: str = ""
