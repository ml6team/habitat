"""Which side may call which tool: checked before any call reaches the MCP server."""

from collections.abc import Mapping

from habitat_core.domain import ToolCall, ToolSpec


def call_refusal(specs: Mapping[str, ToolSpec], call: ToolCall) -> str | None:
    spec = specs.get(call.name)
    if spec is None:
        return f"unknown tool {call.name!r}"
    if spec.side != call.side:
        return f"{call.name} is the {spec.side}'s tool; the {call.side} cannot call it"
    return None
