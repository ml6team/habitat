"""The library as an `EnvironmentPack` (design notes 012 and 019).

State is canonical JSON of the SQLite tables; the digest is its SHA-256. Tool schemas come
from the MCP server's own listing, and every step is an MCP call on a private copy of the
state, so `step` is a function of (state, call) and an older state can always be stepped.
"""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final, Literal, cast

from habitat_core.domain import (
    CustomerBrief,
    EnvState,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
)
from habitat_core.triage import Process
from mcp.types import Tool
from pydantic import JsonValue

from habitat_pack_library import calls, processes, store
from habitat_pack_library.core.policy import POLICY
from habitat_pack_library.core.replay import Say
from habitat_pack_library.core.routing import call_refusal
from habitat_pack_library.core.schema import digest, encode
from habitat_pack_library.core.tasks import TASKS, start_tables, task
from habitat_pack_library.server import SIDE

PACK: Final = "library"
DOMAIN: Final = "library"


def tool_spec(tool: Tool) -> ToolSpec:
    """A Habitat tool spec from the MCP listing: read-only hint for kind, `_meta` for side."""
    read_only = tool.annotations is not None and tool.annotations.read_only_hint is True
    side = (tool.meta or {}).get(SIDE)
    return ToolSpec(
        name=tool.name,
        description=tool.description or "",
        parameters=cast(dict[str, JsonValue], tool.input_schema),
        kind="read" if read_only else "write",
        side="customer" if side == "customer" else "agent",
    )


def normalised(content: str) -> str:
    """`content` as SQLite holds it: built into a database and dumped again."""
    connection = store.memory(content)
    try:
        return store.dump(connection)
    finally:
        connection.close()


class LibraryEnvironment:
    """The front desk of a fictional lending library."""

    name: str = PACK
    domain: str = DOMAIN
    mode: Literal["twin", "shadow"] = "twin"

    def __init__(self, specs: tuple[ToolSpec, ...]) -> None:
        self._specs = specs
        self._by_name: Mapping[str, ToolSpec] = MappingProxyType({s.name: s for s in specs})

    def catalogue(self) -> tuple[TaskInfo, ...]:
        return tuple(TaskInfo(id=t.id, native_split=t.split) for t in TASKS)

    def policy(self) -> str:
        return POLICY

    def brief(self, task_id: str) -> CustomerBrief:
        """The member's opening request as the brief for a person in the customer's seat."""
        found = task(task_id)
        card = found.rows.get("customer_card", ())
        name = str(card[0]["name"]) if card else "a library member"
        opening = next((m.text for m in found.script if isinstance(m, Say)), "")
        return CustomerBrief(task_id=task_id, persona=f"You are {name}.", goal=opening)

    def processes(self) -> tuple[Process, ...]:
        """The front desk's processes, the labels triage chooses from (design note 044)."""
        return processes.PROCESSES

    def process_of(self, gold: tuple[ToolCall, ...]) -> str:
        """A task's process from its gold calls; only the grader holds gold to pass."""
        return processes.process_of(gold)

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        task(task_id)
        return self._specs

    def _state(self, task_id: str, seed: int, content: str) -> EnvState:
        return EnvState(
            pack=PACK, task_id=task_id, seed=seed, content=content, digest=digest(content)
        )

    def reset(self, task_id: str, seed: int) -> EnvState:
        return self._state(task_id, seed, normalised(encode(start_tables(task(task_id)))))

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        if state.pack != PACK:
            raise ValueError(f"a {state.pack!r} state is not a library state")
        refusal = call_refusal(self._by_name, call)
        if refusal is not None:
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=refusal, error=True)
            )
        outcome = calls.call_tool(state.content, call.name, call.arguments)
        result = ToolResult(call_id=call.id, content=outcome.text, error=outcome.error)
        if outcome.error:
            return StepResult(state=state, result=result)
        return StepResult(
            state=self._state(state.task_id, state.seed, outcome.content), result=result
        )

    def snapshot(self, state: EnvState) -> Snapshot:
        return Snapshot(
            pack=PACK,
            task_id=state.task_id,
            seed=state.seed,
            content=state.content.encode("utf-8"),
            digest=state.digest,
        )

    def overwrite(self, state: EnvState, content: str) -> EnvState:
        """The state with its content replaced wholesale, as a hook in a framework without a
        boundary would leave it. Only principle 2's exposed arm uses it (design note 026); the
        content must still be a library database, which SQLite checks."""
        return self._state(state.task_id, state.seed, normalised(content))

    def restore(self, snapshot: Snapshot) -> EnvState:
        content = snapshot.content.decode("utf-8")
        if snapshot.pack != PACK:
            raise ValueError(f"a {snapshot.pack!r} snapshot is not a library state")
        if digest(content) != snapshot.digest:
            raise ValueError("the snapshot's digest does not match its content")
        if normalised(content) != content:
            raise ValueError("the snapshot's content is not a library database dump")
        task(snapshot.task_id)
        return self._state(snapshot.task_id, snapshot.seed, content)


def environment(domain: str, options: Mapping[str, JsonValue]) -> LibraryEnvironment:
    if domain != DOMAIN:
        raise ValueError(f"the library pack has no domain {domain!r}; its one domain is {DOMAIN!r}")
    if options:
        raise ValueError(f"the library pack takes no options: {', '.join(sorted(options))}")
    return LibraryEnvironment(tuple(tool_spec(t) for t in calls.list_tools()))
