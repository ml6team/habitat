"""A desk with one pending order per task: three sealed tasks, one train task (note 021)."""

import json
from pathlib import Path
from types import ModuleType
from typing import Literal

import yaml
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import (
    EnvState,
    Snapshot,
    StepResult,
    TaskInfo,
    ToolCall,
    ToolResult,
    ToolSpec,
)

SEALED = ("s1", "s2", "s3")
TRAIN = ("v1", "v2", "v3", "v4", "v5")


def _state(task_id: str, seed: int, status: str) -> EnvState:
    content = canonical_json({"order": status})
    return EnvState(
        pack="desk", task_id=task_id, seed=seed, content=content, digest=sha256_hex(content)
    )


class DeskEnvironment:
    name = "desk"
    domain = "desk"
    mode: Literal["twin", "shadow"] = "twin"

    def catalogue(self) -> tuple[TaskInfo, ...]:
        return (
            *(TaskInfo(id=t, native_split="test") for t in SEALED),
            *(TaskInfo(id=t, native_split="train") for t in TRAIN),
        )

    def policy(self) -> str:
        return "Cancel the pending order."

    def tools(self, task_id: str) -> tuple[ToolSpec, ...]:
        return (
            ToolSpec(name="cancel", description="Cancel the order.", parameters={}, kind="write"),
            ToolSpec(
                name="transfer_to_human_agents",
                description="Hand the customer to a person.",
                parameters={},
                kind="write",
            ),
        )

    def reset(self, task_id: str, seed: int) -> EnvState:
        return _state(task_id, seed, "pending")

    def step(self, state: EnvState, call: ToolCall) -> StepResult:
        status = json.loads(state.content)["order"]
        if call.name == "cancel" and status == "pending":
            return StepResult(
                state=_state(state.task_id, state.seed, "cancelled"),
                result=ToolResult(call_id=call.id, content="cancelled"),
            )
        if call.name == "transfer_to_human_agents":
            return StepResult(
                state=state, result=ToolResult(call_id=call.id, content="transferred")
            )
        return StepResult(state=state, result=ToolResult(call_id=call.id, content="no", error=True))

    def snapshot(self, state: EnvState) -> Snapshot:
        return Snapshot(
            pack="desk",
            task_id=state.task_id,
            seed=state.seed,
            content=state.content.encode(),
            digest=state.digest,
        )

    def restore(self, snapshot: Snapshot) -> EnvState:
        return _state(snapshot.task_id, snapshot.seed, json.loads(snapshot.content)["order"])


class DeskSuite:
    name = "desk"
    domain = "desk"

    _gold: tuple[ToolCall, ...] = (ToolCall(id="gold-0", name="cancel", arguments={}),)

    def __init__(self, gold: tuple[ToolCall, ...] | None = None) -> None:
        # Design note 144 §4a: a test may give every task a gold with arguments.
        if gold is not None:
            self._gold = gold

    def basis(self, task_id: str) -> tuple[str, ...]:
        return ("DB",)

    def gold(self, task_id: str) -> tuple[ToolCall, ...]:
        return self._gold

    def graders(self) -> tuple[()]:
        return ()


def module() -> ModuleType:
    return module_with_gold(None)


def module_with_gold(gold: tuple[ToolCall, ...] | None) -> ModuleType:
    """The desk pack, every task expecting `gold` when one is given (design note 144 §4a)."""
    pack = ModuleType("desk_pack")
    pack.environment = lambda domain, options: DeskEnvironment()  # type: ignore[attr-defined]
    pack.counterpart = lambda env, task_id, model: None  # type: ignore[attr-defined]
    pack.evaluation = lambda env: DeskSuite(gold)  # type: ignore[attr-defined]
    return pack


def make_desk_workspace(
    root: Path, *, repeats: int = 3, reward: dict[str, object] | None = None
) -> Path:
    files: dict[str, object] = {
        "habitat.yaml": {"version": 0, "name": "desk_town", "packs": {"desk": {"source": "pack"}}},
        "org.yaml": {
            "version": 0,
            "departments": [{"id": "desk", "name": "Desk", "pack": "desk", "domain": "desk"}],
        },
        "agents/robin.yaml": {
            "version": 0,
            "id": "robin",
            "name": "Robin",
            "role_card": "Desk agent.",
            "badges": ["desk"],
            "harness": "habitat.dspy_react",
            "modules": ["resolve"],
        },
        "models.yaml": {
            "version": 0,
            "backends": {
                "fake": {"kind": "openai_compatible", "base_url_env": "FAKE_LLM_BASE_URL"}
            },
            "roles": ["agent.robin.resolve", "customer.desk"],
            "profiles": {"test": {"*": {"backend": "fake", "model": "fake-model"}}},
        },
        "telemetry.yaml": {"version": 0, "pipelines": {"trace_store": False}},
        "constitution/budgets.yaml": {"version": 0, "default": {"tokens": 1000}},
        "constitution/grading.yaml": {"version": 0, "gate_basis": "task"},
        "constitution/splits.yaml": {"version": 0, "seed": 1, "validation_fraction": 0.2},
        "constitution/gate.yaml": {"version": 0, "sealed": {"repeats": repeats}},
        "constitution/reward.yaml": reward
        or {"version": 0, "handoff_tools": ["transfer_to_human_agents"]},
        "pack/habitat-pack.yaml": {
            "version": 0,
            "name": "desk",
            "module": "desk_pack",
            "domains": ["desk"],
        },
    }
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False))
    return root
