"""The interchange, version 1 (design note 163 §2): the items an adapter returns, checked.

An adapter's items arrive as JSON data, from the sandbox or from a shipped adapter run in
process; Habitat trusts neither and checks every item here, whatever built it. Three kinds:

- **A span**: the source's own keys (`trace`, `span`, `parent`), a name, a start and an end in
  Unix nanoseconds, a status and its attributes and events, plain values whose names are the
  OpenTelemetry GenAI conventions' (v0.1.0) or Habitat's own words for what the source states.
- **An evaluation**, written as `gen_ai.evaluation.result`: a name, a score or a label, an
  explanation, who gave it, when, and its subject: a trace (and a span), a
  `gen_ai.response.id`, or a case key under the load's `case` setting.
- **A skip**: records accounted for with a reason.

Every item names the records it came from (`from`). Validity (§6) is checked per item and
across items: required fields, an end not before its start, keys unique within their trace,
whole token counts, and no reserved attribute.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, cast

from habitat_core.adapter_rules import reserved

STATUSES = ("ok", "error", "unset")
GIVERS = ("judge", "person", "signal", "verifier")
TOKEN_ATTRIBUTE = re.compile(r"gen_ai\.usage\.[a-z_.]*tokens")
MAX_PROBLEMS = 50


@dataclass(frozen=True)
class SpanItem:
    trace: str
    span: str
    parent: str | None
    name: str
    start: int
    end: int
    status: str
    status_message: str | None
    attributes: Mapping[str, Any]
    events: tuple[Mapping[str, Any], ...]
    sources: tuple[str, ...]
    adapter: str = ""


@dataclass(frozen=True)
class EvaluationItem:
    name: str
    score: float | None
    label: str | None
    explanation: str | None
    subject: Mapping[str, str]
    given_by: str
    at: int
    attributes: Mapping[str, Any]
    sources: tuple[str, ...]
    adapter: str = ""


@dataclass(frozen=True)
class SkipItem:
    reason: str
    sources: tuple[str, ...]


Item = SpanItem | EvaluationItem | SkipItem


@dataclass(frozen=True)
class Problem:
    """A failed check, with the records it concerns (their pointers) and, for a group's
    finding, the group's key."""

    check: str
    message: str
    records: tuple[str, ...] = ()
    group: str | None = None

    def as_json(self) -> dict[str, Any]:
        found: dict[str, Any] = {"check": self.check, "message": self.message}
        if self.records:
            found["records"] = list(self.records)
        if self.group is not None:
            found["group"] = self.group
        return found


@dataclass(frozen=True)
class Checked:
    items: tuple[Item, ...]
    problems: tuple[Problem, ...] = field(default=())


def _whole(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _sources(raw: Mapping[str, Any]) -> tuple[str, ...]:
    found = raw.get("from")
    if not isinstance(found, list) or not found:
        return ()
    values = cast(list[object], found)
    return tuple(str(v) for v in values if isinstance(v, str))


def _attribute_problems(
    attributes: object, sources: tuple[str, ...], what: str
) -> tuple[dict[str, Any], list[Problem]]:
    if attributes is None:
        return {}, []
    if not isinstance(attributes, Mapping):
        return {}, [Problem("validity", f"a {what}'s attributes are a mapping", sources)]
    found = cast(Mapping[str, Any], attributes)
    problems: list[Problem] = []
    for name, value in found.items():
        if reserved(name):
            problems.append(Problem("validity", f"{name} is reserved: the loader sets it", sources))
        if TOKEN_ATTRIBUTE.fullmatch(name) and not (_whole(value) and value >= 0):
            problems.append(Problem("validity", f"{name} is a whole number, not negative", sources))
        if isinstance(value, float) and not math.isfinite(value):
            problems.append(Problem("validity", f"{name} is a finite number", sources))
    return dict(found), problems


def _span(raw: Mapping[str, Any], adapter: str) -> tuple[SpanItem | None, list[Problem]]:
    sources = _sources(raw)
    problems: list[Problem] = []
    if not sources:
        problems.append(Problem("validity", "an item names the records it came from"))
    for name in ("trace", "span", "name"):
        if not _text(raw.get(name)):
            problems.append(Problem("validity", f"a span has a {name}, as text", sources))
    parent = raw.get("parent")
    if parent is not None and not _text(parent):
        problems.append(Problem("validity", "a span's parent is text or none", sources))
    start, end = raw.get("start"), raw.get("end")
    if not _whole(start) or not _whole(end):
        problems.append(Problem("validity", "a span's start and end are Unix nanoseconds", sources))
    elif cast(int, end) < cast(int, start):
        problems.append(Problem("validity", "a span's end is before its start", sources))
    status = raw.get("status", "unset")
    if status not in STATUSES:
        problems.append(Problem("validity", f"a status is one of {', '.join(STATUSES)}", sources))
    attributes, found = _attribute_problems(raw.get("attributes"), sources, "span")
    problems.extend(found)
    events_raw: object = raw.get("events") or []
    events: list[Mapping[str, Any]] = []
    if not isinstance(events_raw, list):
        problems.append(Problem("validity", "a span's events are a list", sources))
    else:
        for event in cast(list[object], events_raw):
            if not isinstance(event, Mapping) or not _text(cast(Any, event).get("name")):
                problems.append(Problem("validity", "an event has a name", sources))
                continue
            held = cast(Mapping[str, Any], event)
            if not _whole(held.get("at")):
                problems.append(Problem("validity", "an event's time is Unix nanoseconds", sources))
            _, more = _attribute_problems(held.get("attributes"), sources, "event")
            problems.extend(more)
            events.append(held)
    if problems:
        return None, problems
    message = raw.get("status_message")
    return (
        SpanItem(
            str(raw["trace"]), str(raw["span"]), None if parent is None else str(parent),
            str(raw["name"]), cast(int, start), cast(int, end), str(status),
            message if isinstance(message, str) else None, attributes, tuple(events), sources,
            adapter,
        ),
        [],
    )  # fmt: skip


def _subject(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, Mapping):
        return None
    found = {str(k): v for k, v in cast(Mapping[object, object], raw).items()}
    shapes = ({"trace"}, {"trace", "span"}, {"response_id"}, {"case"})
    if set(found) not in shapes or not all(_text(v) for v in found.values()):
        return None
    return {k: str(v) for k, v in found.items()}


def _evaluation(
    raw: Mapping[str, Any], adapter: str
) -> tuple[EvaluationItem | None, list[Problem]]:
    sources = _sources(raw)
    problems: list[Problem] = []
    if not sources:
        problems.append(Problem("validity", "an item names the records it came from"))
    if not _text(raw.get("name")):
        problems.append(Problem("validity", "an evaluation has a name", sources))
    score, label = raw.get("score"), raw.get("label")
    if score is not None and (
        isinstance(score, bool)
        or not isinstance(score, int | float)
        or not math.isfinite(float(score))
    ):
        problems.append(Problem("validity", "an evaluation's score is a number", sources))
    if label is not None and not isinstance(label, str):
        problems.append(Problem("validity", "an evaluation's label is text", sources))
    if score is None and label is None:
        problems.append(Problem("validity", "an evaluation has a score or a label", sources))
    subject = _subject(raw.get("subject"))
    if subject is None:
        problems.append(
            Problem(
                "validity",
                "an evaluation's subject is a trace, a trace and a span, a response id or a case",
                sources,
            )
        )
    if raw.get("given_by") not in GIVERS:
        problems.append(Problem("validity", f"given_by is one of {', '.join(GIVERS)}", sources))
    if not _whole(raw.get("at")):
        problems.append(Problem("validity", "an evaluation's time is Unix nanoseconds", sources))
    attributes, found = _attribute_problems(raw.get("attributes"), sources, "evaluation")
    problems.extend(found)
    if problems or subject is None:
        return None, problems
    explanation = raw.get("explanation")
    return (
        EvaluationItem(
            str(raw["name"]), None if score is None else float(score),
            None if label is None else str(label),
            explanation if isinstance(explanation, str) else None, subject,
            str(raw["given_by"]), cast(int, raw["at"]), attributes, sources, adapter,
        ),
        [],
    )  # fmt: skip


def checked(raw_items: Sequence[object], adapter: str = "") -> Checked:
    """Items from their JSON, and every validity problem (§6). An item with a problem is left
    out; the problems name its records."""
    items: list[Item] = []
    problems: list[Problem] = []
    for raw in raw_items:
        if not isinstance(raw, Mapping):
            problems.append(Problem("validity", "an item is a mapping"))
            continue
        held = cast(Mapping[str, Any], raw)
        kind = held.get("item")
        if kind == "span":
            span, found = _span(held, adapter)
        elif kind == "evaluation":
            span, found = _evaluation(held, adapter)
        elif kind == "skip":
            sources = _sources(held)
            reason = held.get("reason")
            found = (
                []
                if sources and _text(reason)
                else [Problem("validity", "a skip names its records and a reason", sources)]
            )
            span = SkipItem(str(reason), sources) if not found else None
        else:
            span, found = (
                None,
                [Problem("validity", "an item is a span, an evaluation or a skip", _sources(held))],
            )
        problems.extend(found)
        if span is not None:
            items.append(span)
    seen: dict[tuple[str, str], tuple[str, ...]] = {}
    for item in items:
        if not isinstance(item, SpanItem):
            continue
        place = (item.trace, item.span)
        if place in seen:
            problems.append(
                Problem(
                    "validity",
                    f"the span key {item.span!r} is repeated in the trace {item.trace!r}",
                    (*seen[place], *item.sources),
                )
            )
        seen[place] = item.sources
    return Checked(tuple(items), tuple(problems[:MAX_PROBLEMS]))


def sources_of(items: Sequence[Item]) -> set[str]:
    """Every record an item came from or skips."""
    return {pointer for item in items for pointer in item.sources}
