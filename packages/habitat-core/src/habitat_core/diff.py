"""Differences between two JSON documents, as JSON Pointer paths (design notes 013, 014).

A key present on one side only shows `null` on the other. The walk is depth-first in
sorted key order, so the first `limit` changes are always the same ones.
"""

import json
from collections.abc import Iterator
from typing import cast

from pydantic import JsonValue

from .domain import Value


class StateChange(Value):
    path: str
    before: JsonValue
    after: JsonValue


def _escape(segment: str) -> str:
    return segment.replace("~", "~0").replace("/", "~1")


def _walk(before: JsonValue, after: JsonValue, path: str) -> Iterator[StateChange]:
    if isinstance(before, dict) and isinstance(after, dict):
        left = cast(dict[str, JsonValue], before)
        right = cast(dict[str, JsonValue], after)
        for key in sorted(left.keys() | right.keys()):
            yield from _walk(left.get(key), right.get(key), f"{path}/{_escape(key)}")
    elif isinstance(before, list) and isinstance(after, list):
        left_items = cast(list[JsonValue], before)
        right_items = cast(list[JsonValue], after)
        for index in range(max(len(left_items), len(right_items))):
            yield from _walk(
                left_items[index] if index < len(left_items) else None,
                right_items[index] if index < len(right_items) else None,
                f"{path}/{index}",
            )
    elif before != after or type(before) is not type(after):
        yield StateChange(path=path or "/", before=before, after=after)


def diff(before: JsonValue, after: JsonValue, limit: int = 50) -> tuple[StateChange, ...]:
    changes: list[StateChange] = []
    for change in _walk(before, after, ""):
        if len(changes) == limit:
            break
        changes.append(change)
    return tuple(changes)


def diff_json(before: str, after: str, limit: int = 50) -> tuple[StateChange, ...]:
    return diff(
        cast(JsonValue, json.loads(before)), cast(JsonValue, json.loads(after)), limit=limit
    )
