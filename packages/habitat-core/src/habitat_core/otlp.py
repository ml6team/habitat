"""Reading the collector's OTLP JSON lines: the trace store and the access log (notes 077 and
078). One export per line; records that do not parse are skipped. Pure."""

import json
from collections.abc import Iterator, Mapping
from typing import cast


def _value(value: Mapping[str, object]) -> object:
    for kind in ("stringValue", "boolValue", "doubleValue"):
        if kind in value:
            return value[kind]
    if "intValue" in value:
        return int(str(value["intValue"]))
    return None


def attributes(raw: object) -> dict[str, object]:
    """An OTLP attribute list as a mapping from key to plain value."""
    found: dict[str, object] = {}
    for item in cast(list[object], raw) if isinstance(raw, list) else []:
        if isinstance(item, dict):
            entry = cast(dict[str, object], item)
            value = entry.get("value")
            if isinstance(value, dict):
                found[str(entry.get("key"))] = _value(cast(dict[str, object], value))
    return found


def records(line: str, outer: str, middle: str, inner: str) -> Iterator[dict[str, object]]:
    """The innermost records of one OTLP JSON export: spans (`resourceSpans`, `scopeSpans`,
    `spans`) or log records (`resourceLogs`, `scopeLogs`, `logRecords`)."""
    try:
        data = json.loads(line)
    except ValueError:
        return
    if not isinstance(data, dict):
        return
    for resource in cast(list[object], cast(dict[str, object], data).get(outer, [])):
        if not isinstance(resource, dict):
            continue
        for scope in cast(list[object], cast(dict[str, object], resource).get(middle, [])):
            if not isinstance(scope, dict):
                continue
            for record in cast(list[object], cast(dict[str, object], scope).get(inner, [])):
                if isinstance(record, dict):
                    yield cast(dict[str, object], record)
