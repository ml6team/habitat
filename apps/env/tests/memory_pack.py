"""A tiny in-memory pack for offline runtime tests: orders, and a customer who confirms."""

import json
from types import ModuleType
from typing import Literal

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import (
    CounterpartReply,
    EnvState,
    Message,
    ModelEndpoint,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
)

ORDER = {"type": "object", "properties": {"order": {"type": "string"}}, "required": ["order"]}
SCRIPT: dict[str, tuple[str | ToolCall, ...]] = {
    "t1": (
        "Please cancel order o1.",
        ToolCall(id="k1", name="confirm", arguments={}, side="customer"),
        "Confirmed on my phone. Thanks! ###STOP###",
    ),
    "t2": ("Cancel o3.", "Bye. ###STOP###"),
    "t3": ("Hello?", "Transfer me. ###TRANSFER###"),
    # A customer who never stops: thanks and goodbye, word for word (note 013, B013.17).
    "t4": ("Please cancel order o1.", *("Thanks, goodbye!",) * 5),
    # A customer who rephrases every answer, as a model simulator does (note 130, B130.5).
    "t5": (
        "Please cancel order o1.",
        "Could you cancel it?",
        "I still need o1 cancelled.",
        "Is o1 cancelled yet?",
        "Please, cancel o1.",
        "Any news on o1?",
    ),
    # A customer whose marker the simulator deferred once (note 132, B132.1).
    "t6": ("Please cancel order o1.", "[deferred] Yes, please go ahead.", "Bye. ###STOP###"),
}
DEFERRED = "[deferred] "


def _state(task_id: str, seed: int, data: dict[str, object]) -> EnvState:
    content = canonical_json(data)
    return EnvState(
        pack="memory", task_id=task_id, seed=seed, content=content, digest=sha256_hex(content)
    )


class MemoryEnvironment:
    name = "memory"
    mode: Literal["twin", "shadow"] = "twin"

    def __init__(self, domain: str, retrieval: str = "plain") -> None:
        self.domain = domain
        self.retrieval = retrieval
        self.folded: list[tuple[str, int, tuple[ToolCall, ...]]] = []

    def fold(self, task_id: str, seed: int, calls: tuple[ToolCall, ...]) -> str:
        """Design note 090: the digest the calls reach from reset; each fold is recorded."""
        self.folded.append((task_id, seed, tuple(calls)))
        state = self.reset(task_id, seed)
        for call in calls:
            state = self.step(state, call).state
        return state.digest

    def retrievals(self) -> tuple[str, ...]:
        """The shop offers a search variant (design note 041); the depot offers none."""
        return ("plain", "search") if self.domain == "shop" else ()

    def with_retrieval(self, name: str) -> "MemoryEnvironment":
        if name not in self.retrievals():
            raise ValueError(f"{self.domain} offers no retrieval variant {name!r}")
        return MemoryEnvironment(self.domain, name)

    def catalogue(self) -> tuple[TaskInfo, ...]:
        return (
            TaskInfo(id="t1", native_split="train"),
            TaskInfo(id="t2", native_split="test"),
            TaskInfo(id="t3", native_split="train"),
            TaskInfo(id="t4"),
            TaskInfo(id="t5"),
            TaskInfo(id="t6"),
        )

    def policy(self) -> str:
        return "Cancel pending orders after the customer confirms."

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        search = (
            (ToolSpec(name="search", description="List the orders.", parameters={}, kind="read"),)
            if self.retrieval == "search"
            else ()
        )
        return (
            *search,
            ToolSpec(name="look", description="Read an order.", parameters=ORDER, kind="read"),
            ToolSpec(name="cancel", description="Cancel an order.", parameters=ORDER, kind="write"),
            ToolSpec(
                name="confirm",
                description="Confirm on your phone.",
                parameters={},
                kind="write",
                side="customer",
            ),
        )

    def reset(self, task_id: str, seed: int) -> EnvState:
        return _state(
            task_id, seed, {"orders": {"o1": "pending", "o3": "pending"}, "confirmed": False}
        )

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        data = json.loads(state.content)

        def fail(text: str) -> StepResult:
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=text, error=True)
            )

        if call.name == "confirm" and call.side == "customer":
            changed = {**data, "confirmed": True}
            return StepResult(
                state=_state(state.task_id, state.seed, changed),
                result=ToolResult(call_id=call.id, content="ok"),
            )
        if call.side == "agent" and call.name == "search" and self.retrieval == "search":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=", ".join(data["orders"]))
            )
        if call.side != "agent" or call.name not in ("look", "cancel"):
            return fail("no such tool")
        order = str(call.arguments.get("order", ""))
        if order not in data["orders"]:
            return fail("no such order")
        if call.name == "look":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=data["orders"][order])
            )
        changed = {**data, "orders": {**data["orders"], order: "cancelled"}}
        return StepResult(
            state=_state(state.task_id, state.seed, changed),
            result=ToolResult(call_id=call.id, content="cancelled"),
        )

    def snapshot(self, state: EnvState) -> Snapshot:
        return Snapshot(
            pack="memory",
            task_id=state.task_id,
            seed=state.seed,
            content=state.content.encode(),
            digest=state.digest,
        )

    def overwrite(self, state: EnvState, content: str) -> EnvState:
        return _state(state.task_id, state.seed, json.loads(content))

    def restore(self, snapshot: Snapshot) -> EnvState:
        return _state(snapshot.task_id, snapshot.seed, json.loads(snapshot.content.decode()))


class ScriptedCustomer:
    """Replays a task's script; a pure function of the transcript."""

    kind: Literal["replay"] = "replay"

    def __init__(self, task_id: str) -> None:
        self.script = SCRIPT[task_id]

    def respond(self, transcript: tuple[Turn, ...]) -> CounterpartReply:
        done = sum(
            1
            for t in transcript
            if (isinstance(t, Message) and t.role == "customer")
            or (isinstance(t, ToolCall) and t.side == "customer")
        )
        step = self.script[done]
        if isinstance(step, ToolCall):
            return CounterpartReply(calls=(step,))
        if step.startswith(DEFERRED):
            return CounterpartReply(message=step.removeprefix(DEFERRED), deferred=True)
        reason = "stop" if "###STOP###" in step else "transfer" if "###TRANSFER###" in step else ""
        return CounterpartReply(message=step, ends=bool(reason), reason=reason)  # type: ignore[arg-type]


def module() -> ModuleType:
    pack = ModuleType("memory_pack")
    pack.environment = lambda domain, options: MemoryEnvironment(domain)  # type: ignore[attr-defined]

    def counterpart(
        env: MemoryEnvironment, task_id: str, model: ModelEndpoint | None
    ) -> ScriptedCustomer:
        return ScriptedCustomer(task_id)

    pack.counterpart = counterpart  # type: ignore[attr-defined]
    pack.evaluation = lambda env: None  # type: ignore[attr-defined]
    return pack
