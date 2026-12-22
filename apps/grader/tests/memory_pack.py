"""A tiny in-memory pack for offline grader tests: orders that can be cancelled."""

import json
from types import ModuleType
from typing import Literal

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import (
    Check,
    EnvState,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
    Trajectory,
)

TASKS = {
    "t1": {"orders": {"o1": "pending", "o2": "pending"}, "gold": ["o1"]},
    "t2": {"orders": {"o3": "delivered"}, "gold": []},
}


def _state(task_id: str, seed: int, orders: dict[str, str]) -> EnvState:
    content = canonical_json({"orders": orders})
    return EnvState(
        pack="memory", task_id=task_id, seed=seed, content=content, digest=sha256_hex(content)
    )


class MemoryEnvironment:
    name = "memory"
    mode: Literal["twin", "shadow"] = "twin"

    def __init__(self, domain: str, retrieval: str = "plain") -> None:
        self.domain = domain
        self.retrieval = retrieval

    def retrievals(self) -> tuple[str, ...]:
        """A search variant with one more read tool (design note 041)."""
        return ("plain", "search")

    def with_retrieval(self, name: str) -> "MemoryEnvironment":
        if name not in self.retrievals():
            raise ValueError(f"no retrieval variant {name!r}")
        return MemoryEnvironment(self.domain, name)

    def catalogue(self) -> tuple[TaskInfo, ...]:
        return (TaskInfo(id="t1", native_split="train"), TaskInfo(id="t2", native_split="test"))

    def policy(self) -> str:
        return "Cancel pending orders only."

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        order = {
            "type": "object",
            "properties": {"order": {"type": "string"}},
            "required": ["order"],
        }
        return (
            ToolSpec(name="look", description="Read an order.", parameters=order, kind="read"),
            ToolSpec(name="cancel", description="Cancel an order.", parameters=order, kind="write"),
            ToolSpec(name="count", description="Count orders.", parameters={}, kind="read"),
            *(
                (ToolSpec(name="search", description="List orders.", parameters={}, kind="read"),)
                if self.retrieval == "search"
                else ()
            ),
        )

    def reset(self, task_id: str, seed: int) -> EnvState:
        return _state(task_id, seed, dict(TASKS[task_id]["orders"]))  # type: ignore[arg-type]

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        orders: dict[str, str] = json.loads(state.content)["orders"]
        # Design note 144 §10.1: a test's gold may name the order by its id argument.
        order = str(call.arguments.get("order", call.arguments.get("order_id", "")))
        if call.name == "count":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=str(len(orders)))
            )
        if call.name == "search" and self.retrieval == "search":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=", ".join(sorted(orders)))
            )
        if call.name not in ("look", "cancel") or order not in orders:
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content="no", error=True)
            )
        if call.name == "look":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content=orders[order])
            )
        if orders[order] != "pending":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content="no", error=True)
            )
        changed = {**orders, order: "cancelled"}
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

    def restore(self, snapshot: Snapshot) -> EnvState:
        orders = json.loads(snapshot.content.decode())["orders"]
        return _state(snapshot.task_id, snapshot.seed, orders)


class PoliteGrader:
    """An output check: the agent said thank you at least once."""

    name = "POLITE"
    kind: Literal["output"] = "output"

    def verify(self, task_id: str, final_state: EnvState, trajectory: Trajectory) -> Check:
        said = any(
            "thank" in getattr(t, "content", "").lower()
            for t in trajectory.turns
            if t.kind == "message"
        )
        return Check(name="POLITE", passed=said)


class ToneJudge:
    name = "TONE"
    kind: Literal["judge"] = "judge"

    def verify(self, task_id: str, final_state: EnvState, trajectory: Trajectory) -> Check:
        return Check(name="TONE", passed=True)


class CommunicateGrader:
    """D10: a COMMUNICATE check: the agent told the customer the order's refund. A replay of
    gold actions carries no message, so it never passes there."""

    name = "COMMUNICATE"
    kind: Literal["output"] = "output"

    def verify(self, task_id: str, final_state: EnvState, trajectory: Trajectory) -> Check:
        said = any(
            "refund" in getattr(t, "content", "").lower()
            for t in trajectory.turns
            if t.kind == "message"
        )
        return Check(name="COMMUNICATE", passed=said)


class MemorySuite:
    name = "memory"

    def __init__(
        self, domain: str, gold: tuple[ToolCall, ...] | None = None, communicate: bool = False
    ) -> None:
        self.domain = domain
        # Design note 144 §10.1: a test may give every task a gold of its own.
        self._gold = gold
        # D10: every task also checks what the agent told the customer.
        self._communicate = communicate

    def basis(self, task_id: str) -> tuple[str, ...]:
        return ("DB", "COMMUNICATE") if self._communicate else ("DB",)

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        if self._gold is not None:
            return self._gold
        orders: list[str] = TASKS[task_id]["gold"]  # type: ignore[assignment]
        return tuple(
            ToolCall(id=f"gold-{i}", name="cancel", arguments={"order": o})
            for i, o in enumerate(orders)
        )

    def graders(self) -> tuple[PoliteGrader | ToneJudge | CommunicateGrader, ...]:
        if self._communicate:
            return (PoliteGrader(), ToneJudge(), CommunicateGrader())
        return (PoliteGrader(), ToneJudge())


def module(gold: tuple[ToolCall, ...] | None = None, communicate: bool = False) -> ModuleType:
    """The shop pack, every task expecting `gold` when one is given (design note 144 §10.1),
    and checking what the agent told the customer when `communicate` (D10)."""
    pack = ModuleType("memory_pack")
    pack.environment = lambda domain, options: MemoryEnvironment(domain)  # type: ignore[attr-defined]
    pack.counterpart = lambda env, task_id, model: None  # type: ignore[attr-defined]
    pack.evaluation = lambda env: MemorySuite(env.domain, gold, communicate)  # type: ignore[attr-defined]
    return pack
