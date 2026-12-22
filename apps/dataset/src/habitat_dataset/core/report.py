"""The report of an adapter's try or load (design note 163 §6). Pure.

Habitat computes it over the records in, the items out and the rows derived. It is the
authoring agent's feedback and the person's review.

**Blocking**, any failure stops a proposal or a load: the source check (imports and size,
before anything runs), validity (the interchange's checks, and items the kit refused),
accounting (every record of a group is in an item's `from` or a skip), determinism (two passes
over a group agree), errors (a group whose `adapt` raised), the fixture (it gives exactly its
expected items) and the sandbox (no violation, no group over a limit).

**Advisory**, shown and deciding nothing: unread fields (on at least half of a stream's records
and never read), the derived shape, unmatched evaluations, older forms and drift against the
previous load of the same spec.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from habitat_dataset.core.derive import Loaded, older_forms, shape
from habitat_dataset.core.interchange import Checked, Item, Problem, SkipItem, SpanItem

UNREAD_SHARE = 0.5
BLOCKING = ("source", "validity", "accounting", "determinism", "errors", "fixture", "sandbox")


@dataclass(frozen=True)
class Group:
    """A group as it was given to the adapter: its key and, per stream, its records with their
    pointers."""

    key: str
    records: Mapping[str, Sequence[tuple[str, Mapping[str, Any]]]]

    def pointers(self) -> list[str]:
        return [p for found in self.records.values() for p, _ in found]


@dataclass(frozen=True)
class Report:
    checks: Mapping[str, Sequence[Problem]]
    checked: Sequence[str]  # the blocking checks that were made
    unread: Sequence[Mapping[str, Any]] = ()
    skipped: Mapping[str, int] = field(default_factory=dict[str, int])
    shape: Mapping[str, Any] | None = None
    older_forms: Mapping[str, int] = field(default_factory=dict[str, int])
    drift: Mapping[str, Any] | None = None
    counts: Mapping[str, int] = field(default_factory=dict[str, int])

    @property
    def passed(self) -> bool:
        return not any(self.checks.get(name) for name in BLOCKING)

    def failed(self, check: str) -> bool:
        return bool(self.checks.get(check))

    def as_json(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "checks": {
                name: (
                    {
                        "passed": not self.checks.get(name),
                        "problems": [p.as_json() for p in self.checks.get(name, ())],
                    }
                    if name in self.checked
                    else None
                )
                for name in BLOCKING
            },
            "unread": list(self.unread),
            "skipped": dict(self.skipped),
            "shape": self.shape,
            "older_forms": dict(self.older_forms),
            "drift": self.drift,
            "counts": dict(self.counts),
        }


def digest(report: Mapping[str, Any]) -> str:
    import hashlib

    text = json.dumps(report, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


# --- Fields ----------------------------------------------------------------------------------


def _list_paths(values: Sequence[object], prefix: str) -> set[str]:
    found: set[str] = set()
    for value in values:
        if isinstance(value, Mapping) and value:
            found |= paths(cast(Mapping[str, Any], value), f"{prefix}.")
        elif isinstance(value, list) and value:
            found |= _list_paths(cast(list[object], value), f"{prefix}[]")
        elif value is not None:
            found.add(prefix)
    return found


def paths(record: Mapping[str, Any], prefix: str = "") -> set[str]:
    """A record's fields as dotted paths to their values, `[]` for a list's elements; a field
    that is none is not there."""
    found: set[str] = set()
    for key, value in record.items():
        path = f"{prefix}{key}"
        if isinstance(value, Mapping) and value:
            found |= paths(cast(Mapping[str, Any], value), f"{path}.")
        elif isinstance(value, list) and value:
            found |= _list_paths(cast(list[object], value), f"{path}[]")
        elif value is not None and value != "":
            found.add(path)
    return found


def _above(path: str) -> list[str]:
    """The path and every path above it: `a.b[].c` gives `a`, `a.b`, `a.b[]`, `a.b[].c`."""
    found: list[str] = []
    for index, char in enumerate(path):
        if char in ".[" and index:
            found.append(path[:index])
    found.append(path)
    return found


def unread(
    groups: Sequence[Group],
    reads: Mapping[str, Sequence[str]],
    share: float = UNREAD_SHARE,
    keys: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Fields on at least `share` of a stream's records that no record's reads reach: neither
    the field nor a field above it was read (B163.27). A stream's key is read by Habitat, which
    groups by it."""
    found: list[dict[str, Any]] = []
    streams: dict[str, list[tuple[str, Mapping[str, Any]]]] = {}
    for group in groups:
        for stream, records in group.records.items():
            streams.setdefault(stream, []).extend(records)
    for stream, records in sorted(streams.items()):
        counts: dict[str, int] = {}
        read: set[str] = set()
        for pointer, record in records:
            for path in paths(record):
                counts[path] = counts.get(path, 0) + 1
            read.update(reads.get(pointer, ()))
        total = len(records)
        if keys and keys.get(stream):
            read.add(keys[stream])
        for path, count in sorted(counts.items()):
            fill = count / total
            if fill >= share and not any(p in read for p in _above(path)):
                found.append({"stream": stream, "field": path, "fill": round(fill, 3)})
    return found


# --- The fixture -----------------------------------------------------------------------------


def _item_key(item: Mapping[str, Any]) -> str:
    kind = item.get("item")
    if kind == "span":
        return f"span {item.get('trace')}/{item.get('span')}"
    if kind == "evaluation":
        subject = cast(Mapping[str, Any], item.get("subject") or {})
        return f"evaluation {item.get('name')} of {json.dumps(subject, sort_keys=True)}"
    return f"{kind} {','.join(cast(list[str], item.get('from') or []))}"


def fixture_difference(
    expected: Sequence[Mapping[str, Any]], found: Sequence[Mapping[str, Any]]
) -> list[Problem]:
    """How a fixture's items differ from its `expected.jsonl` (B163.6): items missing, items
    added, and per item the fields that differ, with both values."""
    wanted = {_item_key(i): i for i in expected}
    given = {_item_key(i): i for i in found}
    problems: list[Problem] = []
    for key in sorted(set(wanted) - set(given)):
        problems.append(Problem("fixture", f"{key}: expected and not given"))
    for key in sorted(set(given) - set(wanted)):
        problems.append(Problem("fixture", f"{key}: given and not expected"))
    for key in sorted(set(wanted) & set(given)):
        before, after = wanted[key], given[key]
        for name in sorted(set(before) | set(after)):
            if before.get(name) != after.get(name):
                shown = (
                    json.dumps(before.get(name), sort_keys=True)[:120],
                    json.dumps(after.get(name), sort_keys=True)[:120],
                )
                problems.append(
                    Problem("fixture", f"{key}: {name} expected {shown[0]}, given {shown[1]}")
                )
    if len(expected) != len(found) and not problems:
        problems.append(Problem("fixture", f"{len(expected)} items expected, {len(found)} given"))
    return problems


# --- The report ------------------------------------------------------------------------------


def report(
    groups: Sequence[Group],
    answers: Sequence[Mapping[str, Any]],
    checked: Checked,
    loaded: Loaded | None,
    source: Sequence[Mapping[str, Any]] = (),
    sandbox: Mapping[str, Any] | None = None,
    fixture: Sequence[Problem] | None = None,
    previous: Mapping[str, Any] | None = None,
    keys: Mapping[str, str] | None = None,
) -> Report:
    """The report over what went in (`groups`), what the adapter answered per group
    (`answers`, from `adapter_kit.run` or the sandbox), its items checked, the rows derived,
    the source check's problems, a violation of the sandbox, the fixture's difference when it
    was checked, the previous load's shape for drift, and the streams' keys, which count as
    read."""
    checks: dict[str, list[Problem]] = {name: [] for name in BLOCKING}
    made = [name for name in BLOCKING if name != "fixture" or fixture is not None]
    checks["source"] = [
        Problem("source", f"line {p.get('line')}: {p.get('rule')}: {p.get('message')}")
        for p in source
    ]
    if sandbox:
        checks["sandbox"].append(
            Problem(
                "sandbox",
                f"violation: line {sandbox.get('line')}: {sandbox.get('rule')}: "
                f"{sandbox.get('message')}",
            )
        )
    checks["validity"] = [p for p in checked.problems if p.check == "validity"]
    reads: dict[str, list[str]] = {}
    by_key = {group.key: group for group in groups}
    for answer in answers:
        key = str(answer.get("key"))
        reads.update(cast(Mapping[str, list[str]], answer.get("reads") or {}))
        refused = cast(Mapping[str, Any] | None, answer.get("refused"))
        if refused:
            checks["validity"].append(
                Problem(
                    "validity",
                    str(refused.get("message")),
                    tuple(cast(list[str], refused.get("records") or ())),
                    key,
                )
            )
        if answer.get("error"):
            checks["errors"].append(Problem("errors", str(answer["error"]), group=key))
        if answer.get("limit"):
            checks["sandbox"].append(
                Problem("sandbox", f"the group is over the limit {answer['limit']}", group=key)
            )
        if answer.get("deterministic") is False:
            checks["determinism"].append(
                Problem("determinism", "two calls on the group gave different items", group=key)
            )
        given = cast(list[Mapping[str, Any]] | None, answer.get("items"))
        group = by_key.get(key)
        if given is None or group is None:
            continue
        held = set(group.pointers())
        cited = {p for item in given for p in cast(list[str], item.get("from") or [])}
        outside = sorted(cited - held)
        if outside:
            checks["validity"].append(
                Problem("validity", "an item names records outside its group", tuple(outside), key)
            )
        missing = [p for p in group.pointers() if p not in cited]
        if missing:
            checks["accounting"].append(
                Problem(
                    "accounting",
                    f"{len(missing)} record(s) in no item and no skip",
                    tuple(missing),
                    key,
                )
            )
    if fixture is not None:
        checks["fixture"] = list(fixture)
    items: Sequence[Item] = checked.items
    skipped: dict[str, int] = {}
    for item in items:
        if isinstance(item, SkipItem):
            skipped[item.reason] = skipped.get(item.reason, 0) + len(item.sources)
    found_shape = shape(loaded) if loaded is not None else None
    drift = None
    if previous is not None and found_shape is not None:
        drift = {
            k: {"before": previous.get(k), "now": v}
            for k, v in found_shape.items()
            if previous.get(k) != v
        }
    return Report(
        checks={k: tuple(v) for k, v in checks.items()},
        checked=made,
        unread=unread(groups, reads, keys=keys),
        skipped=skipped,
        shape=found_shape,
        older_forms=older_forms(items),
        drift=drift,
        counts={
            "groups": len(groups),
            "records": sum(len(g.pointers()) for g in groups),
            "items": len(items),
            "spans": sum(1 for i in items if isinstance(i, SpanItem)),
            "evaluations": sum(1 for i in items if type(i).__name__ == "EvaluationItem"),
            "skips": sum(1 for i in items if isinstance(i, SkipItem)),
            "unmatched_evaluations": loaded.counts.unmatched if loaded is not None else 0,
        },
    )
