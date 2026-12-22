"""Extension protocols: what a user's pack provides (design notes 002 and 012).

Objects conform structurally; nothing inherits from Habitat. `missing_members`
names what a non-conforming object lacks.
"""

from collections.abc import Mapping, Sequence
from typing import Literal, Protocol, runtime_checkable

from habitat_core.domain import (
    Check,
    CounterpartReply,
    CustomerBrief,
    EnvState,
    ModelEndpoint,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolSpec,
    Trajectory,
    Turn,
)
from habitat_core.journeys import Journey
from habitat_core.triage import Process
from pydantic import JsonValue

GraderKind = Literal["state", "trajectory", "output", "judge", "human"]


class EnvironmentPack(Protocol):
    """One domain's environment: its catalogue, tools and state transitions."""

    name: str
    domain: str
    mode: Literal["twin", "shadow"]

    def catalogue(self) -> tuple[TaskInfo, ...]: ...
    def policy(self) -> str: ...
    def tools(self, task_id: str) -> tuple[ToolSpec, ...]: ...
    def reset(self, task_id: str, seed: int) -> EnvState: ...
    def step(self, state: EnvState, call: ToolCall) -> StepResult: ...
    def snapshot(self, state: EnvState) -> Snapshot: ...
    def restore(self, snapshot: Snapshot) -> EnvState: ...


@runtime_checkable
class Overwritable(Protocol):
    """Optional on an `EnvironmentPack`: a state whose content was replaced outside the tools.
    Only principle 2's exposed arm uses it (design note 026); a pack without it cannot run that
    arm, which is itself the point of the principle."""

    def overwrite(self, state: EnvState, content: str) -> EnvState: ...


@runtime_checkable
class Folding(Protocol):
    """Optional on an `EnvironmentPack`: the digest a task's start state reaches through a run
    of calls, with no state in between (design note 090). It must equal what stepping the calls
    one by one from `reset(task_id, seed)` reaches; the env runtime's self-check at close uses
    it, and folds step by step on a pack without it."""

    def fold(self, task_id: str, seed: int, calls: tuple[ToolCall, ...]) -> str: ...


@runtime_checkable
class Briefed(Protocol):
    """Optional on an `EnvironmentPack`: what a person playing the customer is told for a task,
    never its gold actions (design note 034). Packs without it give task cards with ids only."""

    def brief(self, task_id: str) -> CustomerBrief: ...


@runtime_checkable
class Retrievable(Protocol):
    """Optional on an `EnvironmentPack`: retrieval methods a session may choose (design note
    041), such as τ's banking variants. A variant changes the search tools and the policy the
    agent reads, never the state the verifier compares. `retrievals()` is empty when the
    domain has none; `with_retrieval` raises `ValueError` for a name it does not offer."""

    def retrievals(self) -> tuple[str, ...]: ...
    def with_retrieval(self, name: str) -> EnvironmentPack: ...


@runtime_checkable
class Processes(Protocol):
    """Optional on an `EnvironmentPack`: the department's processes, the labels triage chooses
    from, and the pure rule naming a task's process from its gold calls (design note 044).
    The env runtime serves `processes()`; only the grader calls `process_of`, because only
    the grader holds gold calls. Packs without it have no model layer."""

    def processes(self) -> tuple[Process, ...]: ...
    def process_of(self, gold: tuple[ToolCall, ...]) -> str: ...


@runtime_checkable
class Roles(Protocol):
    """Optional on an `EnvironmentPack` with `Processes`: what one role of a company's team
    sees (design notes 133, 143). `role_tools` names the agent-side tools of a role owning
    `processes`: the pack's reads, the defining calls of those processes and the handoff
    tools, which every seat holds. `role_policy` is the policy's shared part and the sections
    of those processes, with what the role can and cannot do, each `colleagues`' processes
    named as theirs."""

    def role_tools(self, task_id: str, processes: Sequence[str]) -> tuple[str, ...]: ...
    def role_policy(
        self, processes: Sequence[str], colleagues: Mapping[str, Sequence[str]] | None = None
    ) -> str: ...


@runtime_checkable
class Journeys(Protocol):
    """Optional on an `EnvironmentPack`: a domain whose tasks are journeys, a customer's agent
    visiting other departments, the companies, in turn (design notes 111 and 127). Each visit is
    a task of its company's department; a company is named by its department's id."""

    def companies(self) -> tuple[str, ...]: ...
    def journey(self, task_id: str) -> Journey: ...


@runtime_checkable
class Layouts(Protocol):
    """Optional on a journeys pack (design note 143 §2): its scenarios laid out as fixed
    journeys, one per scenario, under a layout's name (`scenarios`, `evaluation`)."""

    def layout(self, name: str) -> tuple[Journey, ...]: ...


class Counterpart(Protocol):
    """The customer side of one task's conversation."""

    kind: Literal["simulator", "human", "replay"]

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply: ...


class Harness(Protocol):
    """A user's agent loop, in any framework. `model` is a role name, never a provider.

    The Habitat DSPy harness (design note 015) runs as a rollout-worker service today; adapters
    for other agent SDKs implement this protocol (Phase 10).
    """

    name: str

    def parameters_schema(self) -> dict[str, JsonValue]: ...
    def run(
        self, context: dict[str, JsonValue], tools: tuple[ToolSpec, ...], model: str
    ) -> Trajectory: ...


class Grader(Protocol):
    """Produces one named check; only kinds the constitution allows can gate."""

    name: str
    kind: GraderKind

    def verify(self, task_id: str, final_state: EnvState, trajectory: Trajectory) -> Check: ...


class EvaluationSuite(Protocol):
    """Reward basis, gold actions and graders per task. Loaded by the grader only."""

    name: str
    domain: str

    def basis(self, task_id: str) -> tuple[str, ...]: ...
    def gold(self, task_id: str) -> tuple[ToolCall, ...]: ...
    def graders(self) -> tuple[Grader, ...]: ...


class PackModule(Protocol):
    """The module a pack manifest names: three factories."""

    def environment(self, domain: str, options: Mapping[str, JsonValue]) -> EnvironmentPack: ...
    def counterpart(
        self, pack: EnvironmentPack, task_id: str, model: ModelEndpoint | None
    ) -> Counterpart:
        """The task's counterpart. A pack whose model-played customer can take a variant's
        style (note 122 §4) also accepts `style: str | None = None`; the runtime passes it
        only when a variant sets one."""
        ...

    def evaluation(self, pack: EnvironmentPack) -> EvaluationSuite: ...


def protocol_members(protocol: type) -> tuple[str, ...]:
    attributes = set(getattr(protocol, "__annotations__", {}))
    methods = {
        name
        for name, value in vars(protocol).items()
        if callable(value) and not name.startswith("_")
    }
    return tuple(sorted(attributes | methods))


def missing_members(obj: object, protocol: type) -> tuple[str, ...]:
    return tuple(name for name in protocol_members(protocol) if not hasattr(obj, name))
