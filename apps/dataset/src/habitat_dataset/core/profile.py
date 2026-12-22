"""A staged file's profile (design note 163 §7): every field path with its types, its fill
rate, its distinct count and three example values cut to 40 characters. Enough to write most
of an adapter without reading a record whole. Pure."""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

EXAMPLES = 3
EXAMPLE_CHARACTERS = 40
DISTINCT_CAP = 10_000  # counted up to here, then reported as "at least"


def _type(value: object) -> str:
    match value:
        case None:
            return "null"
        case bool():
            return "boolean"
        case int() | float():
            return "number"
        case str():
            return "string"
        case Mapping():
            return "object"
        case list() | tuple():
            return "array"
        case _:
            return type(value).__name__


def _fields(value: object, path: str = "") -> Iterable[tuple[str, object]]:
    """Every field path of a record with its value; an array's items share the path `a[]`."""
    if path:
        yield path, value
    if isinstance(value, Mapping):
        for name, inner in cast(Mapping[str, Any], value).items():
            yield from _fields(inner, f"{path}.{name}" if path else str(name))
    elif isinstance(value, list | tuple):
        for inner in cast(Sequence[Any], value):
            yield from _fields(inner, f"{path}[]")


def _example(value: object) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= EXAMPLE_CHARACTERS else text[: EXAMPLE_CHARACTERS - 1] + "…"


def profile(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Per field path, in order of first sight: its types, the share of records where it
    holds a value other than null, how many distinct values, and three examples."""
    order: list[str] = []
    types: dict[str, set[str]] = {}
    filled: dict[str, int] = {}
    distinct: dict[str, set[str]] = {}
    examples: dict[str, list[str]] = {}
    for record in records:
        seen: set[str] = set()
        for path, value in _fields(record):
            if path not in types:
                order.append(path)
                types[path], distinct[path], examples[path] = set(), set(), []
            types[path].add(_type(value))
            if value is None or isinstance(value, Mapping | list | tuple):
                continue
            seen.add(path)
            shown = _example(value)
            if len(distinct[path]) < DISTINCT_CAP:
                distinct[path].add(shown)
            if len(examples[path]) < EXAMPLES and shown not in examples[path]:
                examples[path].append(shown)
        for path in seen:
            filled[path] = filled.get(path, 0) + 1
    total = max(1, len(records))
    return [
        {
            "field": path,
            "types": sorted(types[path]),
            "fill": round(filled.get(path, 0) / total, 3),
            "distinct": len(distinct[path]),
            "examples": examples[path],
        }
        for path in order
    ]
