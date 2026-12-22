"""The screen of a proposal against its staged source (design note 163 §9, B163.7): the
fixture travels and the adapter's code travels, so neither may hold a case's value. A value is
a string of 12 characters or more found as a value in the staged source, in no more than 1% of
its records (enumerations and type names are found in more). A finding names its place, the
fixture's file, record and field or `adapter.py` and its line, and never the value. Pure.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

from habitat_core import adapter_rules

from habitat_dataset.core.interchange import Problem

COMMON_SHARE = adapter_rules.COMMON_SHARE


def _strings(value: object, path: str = "") -> Iterable[tuple[str, str]]:
    """Every string value of a record with its field path (`a.b[2].c`)."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, Mapping):
        for name, inner in cast(Mapping[str, Any], value).items():
            yield from _strings(inner, f"{path}.{name}" if path else str(name))
    elif isinstance(value, list | tuple):
        for index, inner in enumerate(cast(Sequence[Any], value)):
            yield from _strings(inner, f"{path}[{index}]")


def case_values(records: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    """The source's values long enough to be case data and rare enough to be a case's: in at
    least one record and in no more than 1% of them."""
    counts: dict[str, int] = {}
    total = 0
    for record in records:
        total += 1
        seen = {v for _, v in _strings(record) if len(v) >= adapter_rules.LITERAL_CHARACTERS}
        for value in seen:
            counts[value] = counts.get(value, 0) + 1
    most = max(1.0, total * COMMON_SHARE)
    return frozenset(v for v, n in counts.items() if n <= most)


def screen(
    values: frozenset[str],
    fixture: Mapping[str, Sequence[Mapping[str, Any]]],
    source: str,
) -> list[Problem]:
    """The fixture's records (per file) and the adapter's literals against the source's case
    values: a problem per place, naming it and not the value."""
    found: list[Problem] = []
    for name, records in sorted(fixture.items()):
        for ordinal, record in enumerate(records):
            for path, value in _strings(record):
                if value in values:
                    found.append(
                        Problem(
                            "screen",
                            f"fixture/{name}#{ordinal} {path}: holds a value found in the "
                            "staged source",
                        )
                    )
    for line, literal in adapter_rules.literals(source):
        if literal in values:
            found.append(
                Problem("screen", f"adapter.py line {line}: a literal found in the staged source")
            )
    return found
