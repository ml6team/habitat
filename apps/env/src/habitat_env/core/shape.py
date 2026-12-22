"""The shape of a state, without its values (design note 027). Pure.

The environment designer needs to know which fields a rule can read; it must not see a
task's data. Objects keyed by ids (many keys) collapse to one example key.
"""

import json
from typing import cast

from habitat_core.canonical import canonical_json
from pydantic import JsonValue

ID_KEYS = 8
MAX_DEPTH = 5
MAX_CHARS = 3000


def _shape(value: JsonValue, depth: int) -> JsonValue:
    if depth >= MAX_DEPTH:
        return "..."
    if isinstance(value, dict):
        items = cast(dict[str, JsonValue], value)
        if len(items) > ID_KEYS:
            first = items[sorted(items)[0]]
            return {f"<{len(items)} keys>": _shape(first, depth + 1)}
        return {key: _shape(item, depth + 1) for key, item in sorted(items.items())}
    if isinstance(value, list):
        listed = cast(list[JsonValue], value)
        return [_shape(listed[0], depth + 1)] if listed else []
    if value is None:
        return "null"
    return type(value).__name__


def state_shape(content: str) -> str:
    """A compact description of a state's structure: keys and value types."""
    shaped = canonical_json(_shape(cast(JsonValue, json.loads(content)), 0))
    return shaped if len(shaped) <= MAX_CHARS else shaped[: MAX_CHARS - 3] + "..."
