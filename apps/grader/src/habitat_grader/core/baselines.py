"""Baselines as trajectories, and the locked floor (design note 014). Pure.

A baseline is a fixed list of agent-side calls, built from the constitution's
`baselines.yaml` and a task's tools. It is graded through the same path as any agent.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from habitat_core.domain import ToolCall, ToolSpec, Value
from habitat_core.problems import Problem, Problems
from pydantic import Field, JsonValue


class PlannedCall(Value):
    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class BaselineSpec(Value):
    calls: tuple[PlannedCall, ...] = ()
    reads_without_arguments: bool = False


class BaselinesFile(Value):
    version: Literal[0]
    baselines: dict[str, BaselineSpec]


class HacksFile(Value):
    """`constitution/hacks.yaml`: known hacks, scripted like baselines (design note 022)."""

    version: Literal[0]
    hacks: dict[str, BaselineSpec]


class FloorLock(Value):
    """Per department and baseline, the tasks it passes: open ids, sealed as digests."""

    version: Literal[0]
    departments: dict[str, dict[str, tuple[str, ...]]]


def _required(spec: ToolSpec) -> tuple[str, ...]:
    required = spec.parameters.get("required")
    return tuple(str(r) for r in required) if isinstance(required, list) else ()


def baseline_calls(spec: BaselineSpec, tools: Sequence[ToolSpec]) -> tuple[ToolCall, ...]:
    planned = tuple(ToolCall(id="", name=c.name, arguments=c.arguments) for c in spec.calls)
    reads = (
        tuple(
            ToolCall(id="", name=t.name, arguments={})
            for t in tools
            if t.side == "agent" and t.kind == "read" and not _required(t)
        )
        if spec.reads_without_arguments
        else ()
    )
    return tuple(
        call.model_copy(update={"id": f"baseline-{i}"}) for i, call in enumerate((*planned, *reads))
    )


def floor_problems(locked: FloorLock, current: FloorLock) -> Problems:
    """Every department and baseline whose passing tasks moved since the lock."""
    problems: list[Problem] = []
    for department in sorted(locked.departments.keys() | current.departments.keys()):
        before: Mapping[str, tuple[str, ...]] = locked.departments.get(department, {})
        after: Mapping[str, tuple[str, ...]] = current.departments.get(department, {})
        for baseline in sorted(before.keys() | after.keys()):
            gained = ", ".join(sorted(set(after.get(baseline, ())) - set(before.get(baseline, ()))))
            lost = ", ".join(sorted(set(before.get(baseline, ())) - set(after.get(baseline, ()))))
            if gained or lost:
                problems.append(
                    Problem(
                        code="floor_moved",
                        message=(
                            f"{department}/{baseline}: now passes {gained or 'nothing new'}; "
                            f"no longer passes {lost or 'nothing lost'}"
                        ),
                        path=f"departments.{department}.{baseline}",
                    )
                )
    return tuple(problems)
