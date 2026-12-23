"""What a harness profile changes in an episode, as pure functions (design note 041).

The offered tools (hidden tools removed, notes appended), argument repair, which calls write,
which replies close the conversation, and the notes the middlewares show the model. The
loop's own rules (the step limit, the loop guard, held-back replies) live in `loop`.
"""

import json
import math
import re
from collections.abc import Mapping
from typing import cast

from habitat_core.canonical import canonical_json
from habitat_core.domain import ToolSpec, Value
from habitat_core.harness import HarnessSettings
from pydantic import JsonValue

from habitat_rollout.core.loop import Proposal, ProposedCall

# Keys a JSON Schema fragment uses; a dict made only of these is shaped like a schema.
SCHEMA_KEYS = frozenset(
    {"type", "title", "description", "value", "format", "default", "enum", "examples"}
)
SCALAR_TYPES = frozenset({"string", "integer", "number", "boolean"})
INTEGER_TEXT = re.compile(r"^-?\d+$")
# The broken quoting a small model leaves inside a schema's `type`: `string": "M1005`.
GARBLE = '": "'


class Review(Value):
    """The verifier's answer on one proposed write (note 041)."""

    approve: bool
    reason: str = ""
    # Note 065: an answer the verifier could not parse; it vetoes the write.
    readable: bool = True


# Note 065: a write nobody could review does not run.
UNREADABLE = Review(
    approve=False,
    reason="the review of this write could not be read, so the write was not made",
    readable=False,
)


def veto_note(name: str, reason: str) -> str:
    because = reason.strip() or "it does not follow the policy yet"
    return f"A reviewer stopped your call to {name} before it ran: {because}"


# --- Offered tools --------------------------------------------------------------------------


def _appended(tool: ToolSpec, label: str, text: str) -> ToolSpec:
    line = f"{label}: {text}"
    described = f"{tool.description}\n{line}" if tool.description else line
    return tool.model_copy(update={"description": described})


def _described(tool: ToolSpec, note: str | None, guide: str | None) -> ToolSpec:
    """A context's guide replaces the profile's note for the same tool (ADR information-rule)."""
    if guide is not None:
        return _appended(tool, "Guide", guide)
    if note is not None:
        return _appended(tool, "Note", note)
    return tool


def offered_tools(
    tools: tuple[ToolSpec, ...],
    settings: HarnessSettings,
    guides: Mapping[str, str] | None = None,
) -> tuple[ToolSpec, ...]:
    """The session's agent-side tools minus the hidden ones, each offered one with its
    context guide (`Guide: ...`, design note 107 §3) or else its profile note (`Note: ...`).
    Only narrows: a note or a guide for a tool the session does not offer adds nothing."""
    hidden = frozenset(settings.hidden_tools)
    found = guides or {}
    return tuple(
        _described(tool, settings.tool_notes.get(tool.name), found.get(tool.name))
        for tool in tools
        if tool.side == "agent" and tool.name not in hidden
    )


def write_calls(calls: tuple[ProposedCall, ...], tools: tuple[ToolSpec, ...]) -> frozenset[int]:
    """The positions of the calls that go to write tools, by the tools' declared kind."""
    kinds = {tool.name: tool.kind for tool in tools}
    return frozenset(i for i, call in enumerate(calls) if kinds.get(call.name) == "write")


def call_text(call: ProposedCall) -> str:
    return f"{call.name}({canonical_json(call.arguments)})"


# --- Argument repair ------------------------------------------------------------------------


def _declared_types(schema: JsonValue) -> frozenset[str]:
    """Every JSON type a property's schema allows, through `type` lists and `anyOf`/`oneOf`."""
    if not isinstance(schema, dict):
        return frozenset()
    node = cast(dict[str, JsonValue], schema)
    found: set[str] = set()
    declared = node.get("type")
    if isinstance(declared, str):
        found.add(declared)
    elif isinstance(declared, list):
        found.update(t for t in cast(list[JsonValue], declared) if isinstance(t, str))
    for key in ("anyOf", "oneOf"):
        options = node.get(key)
        if isinstance(options, list):
            for option in cast(list[JsonValue], options):
                found.update(_declared_types(option))
    return frozenset(found)


def _schema_shaped(value: JsonValue) -> dict[str, JsonValue] | None:
    """The value as a dict when it looks like a JSON Schema fragment, else None."""
    if not isinstance(value, dict) or not value:
        return None
    node = cast(dict[str, JsonValue], value)
    if not set(node) <= SCHEMA_KEYS:
        return None
    named = isinstance(node.get("type"), str | list) or isinstance(node.get("title"), str)
    return node if named else None


def _json_type(value: JsonValue) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "array" if isinstance(value, list) else "object"


def _allowed(value: JsonValue, types: frozenset[str]) -> bool:
    kind = _json_type(value)
    return kind in types or (kind == "integer" and "number" in types)


def _coerced(value: JsonValue, target: str) -> JsonValue:
    """`value` as `target`, when it is a plain spelling of a `target` value; else unchanged."""
    if target == "string" and isinstance(value, bool | int | float):
        return json.dumps(value)
    if isinstance(value, str):
        text = value.strip()
        if target == "integer" and INTEGER_TEXT.match(text):
            return int(text)
        if target == "number":
            try:
                number = float(text)
            except ValueError:
                return value
            return number if math.isfinite(number) else value
        if target == "boolean" and text.lower() in ("true", "false"):
            return text.lower() == "true"
    if target == "integer" and isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def garbled_value(node: Mapping[str, JsonValue]) -> str | None:
    """The value a small model packed into a schema's `type` with broken quoting, as in
    `{"type": "string\": \"M1005"}`: the text after the last `": "`, quotes stripped. Only
    for a dict whose one key is `type` and whose text starts with a JSON type name; the
    result is always a substring of the input, never an invented value."""
    declared = node.get("type")
    if set(node) != {"type"} or not isinstance(declared, str) or GARBLE not in declared:
        return None
    head = declared.split('"', 1)[0].strip()
    if head not in SCALAR_TYPES:
        return None
    found = declared.rsplit(GARBLE, 1)[1].strip().strip('"').strip()
    return found or None


def _repaired(value: JsonValue, schema: JsonValue) -> tuple[bool, JsonValue]:
    """(keep, value): whether the argument stays, and its repaired value."""
    types = _declared_types(schema)
    if not types or "object" in types:
        return True, value
    shaped = _schema_shaped(value)
    while shaped is not None and "value" in shaped:
        value = shaped["value"]
        shaped = _schema_shaped(value)
    if shaped is not None:
        recovered = garbled_value(shaped)
        if recovered is not None and types & SCALAR_TYPES == frozenset({"string"}):
            # Conservative: only where the tool wants a string, and only text the model wrote.
            return True, recovered
        # A schema copied in place of a value: drop it, so the tool reports it missing.
        return False, value
    targets = types & SCALAR_TYPES
    if len(targets) == 1 and not _allowed(value, types):
        return True, _coerced(value, next(iter(targets)))
    return True, value


def argument_repair(
    arguments: Mapping[str, JsonValue], schema: Mapping[str, JsonValue]
) -> dict[str, JsonValue]:
    """Arguments repaired against a tool's JSON Schema; never adds a key or invents a value."""
    found = schema.get("properties")
    properties = cast(dict[str, JsonValue], found) if isinstance(found, dict) else {}
    repaired: dict[str, JsonValue] = {}
    for key, value in arguments.items():
        if key not in properties:
            repaired[key] = value
            continue
        keep, fixed = _repaired(value, properties[key])
        if keep:
            repaired[key] = fixed
    return repaired


def repair_proposal(proposal: Proposal, tools: tuple[ToolSpec, ...]) -> tuple[Proposal, int]:
    """The proposal with every call to an offered tool repaired, and how many calls changed."""
    schemas = {tool.name: tool.parameters for tool in tools}
    calls = tuple(
        call.model_copy(update={"arguments": argument_repair(call.arguments, schemas[call.name])})
        if call.name in schemas
        else call
        for call in proposal.calls
    )
    changed = sum(1 for before, after in zip(proposal.calls, calls, strict=True) if before != after)
    return proposal.model_copy(update={"calls": calls}), changed


def plan_steps(names: tuple[str, ...], tools: tuple[ToolSpec, ...]) -> tuple[str, ...]:
    """The planner's answer as planned steps: offered tools only, first mention kept, in
    order (note 041, B041.18). An empty result means no plan."""
    offered = {tool.name for tool in tools}
    return tuple(dict.fromkeys(name.strip() for name in names if name.strip() in offered))


def lookup_tools(tools: tuple[ToolSpec, ...]) -> tuple[str, ...]:
    """The session's lookup tools: the offered tools that do not write (`ToolSpec.kind`)."""
    return tuple(tool.name for tool in tools if tool.kind != "write")
