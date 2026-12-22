"""Helpers for the report's and the derivation's tests (design note 163): an adapter's source
run on in-memory groups through the kit's loop, and items written by hand."""

from collections.abc import Mapping, Sequence
from typing import Any

from habitat_core import adapter_kit

from habitat_dataset.core.adapters import kit_groups
from habitat_dataset.core.derive import Ids, Loaded, Settings, derive
from habitat_dataset.core.interchange import checked
from habitat_dataset.core.report import Group, Report, report

T0 = 1_793_606_400_000_000_000  # 2026-11-02T08:00:00Z


def rows(count: int, **more: Any) -> list[dict[str, Any]]:
    return [
        {"id": f"r{n}", "name": f"row {n}", "at": T0 + n * 1_000_000_000, **more}
        for n in range(count)
    ]


def group(records: Sequence[Mapping[str, Any]], key: str = "g1", stream: str = "rows") -> Group:
    return Group(key, {stream: [(f"{stream}.jsonl#{n}", r) for n, r in enumerate(records)]})


def made(
    source: str, groups: Sequence[Group], settings: Settings | None = None
) -> tuple[Report, Loaded]:
    """The report and the rows of an adapter's source over the groups, as a try makes them."""
    answers = adapter_kit.run(adapter_kit.instantiate(source), kit_groups(groups))
    items = [i for a in answers for i in (a["items"] or [])]
    found = checked(items)
    loaded = derive(found.items, settings or Settings(), "try", Ids())
    return report(groups, answers, found, loaded), loaded


def span(
    trace: str,
    key: str,
    parent: str | None = None,
    at: int = 0,
    length: int = 1,
    name: str = "span",
    attributes: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "item": "span",
        "trace": trace,
        "span": key,
        "parent": parent,
        "name": name,
        "start": T0 + at * 1_000_000_000,
        "end": T0 + (at + length) * 1_000_000_000,
        "status": "unset",
        "attributes": dict(attributes or {}),
        "events": [],
        "from": [f"s.jsonl#{trace}/{key}"],
    }


def evaluation(
    name: str,
    subject: Mapping[str, str],
    score: float | None = None,
    label: str | None = None,
    at: int = 100,
) -> dict[str, Any]:
    return {
        "item": "evaluation",
        "name": name,
        "score": score,
        "label": label,
        "subject": dict(subject),
        "given_by": "judge",
        "at": T0 + at * 1_000_000_000,
        "attributes": {},
        "from": [f"e.jsonl#{name}/{'/'.join(subject.values())}"],
    }


def derived(
    items: Sequence[Mapping[str, Any]], settings: Settings | None = None, key: str | None = None
) -> Loaded:
    found = checked(items)
    assert not found.problems, found.problems
    return derive(found.items, settings or Settings(), "load-test", Ids(key))
