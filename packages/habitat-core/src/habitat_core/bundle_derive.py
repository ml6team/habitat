"""Design note 172, part 2: a bundle turned into cases without inventing facts. Pure.

The rules: deduplication by event key, quarantine of conflicting identities and orphan
links, related cases grouped before any partition, definitions read as of the event, hand-overs
certain only where stated, deterministic labels that abstain, coverage by slice, and message
text kept as evidence, never read as an instruction. The result is the same for any order of
delivery and for duplicate deliveries (B172.9).
"""

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, Literal

from .bundle import (
    AUTHORITIES,
    TRUSTED,
    AgentDefinition,
    Authority,
    Bundle,
    Event,
    Outcome,
    warranted,
)
from .domain import Value

Label = Literal[
    "success", "agent error", "tool failure", "policy refusal", "pending", "unknown", "abstain"
]
Handover = Literal["none", "certain", "uncertain"]
Part = Literal["learning", "held_out"]
# The labels a trusted authority decided: what "reliable" counts (B172.7).
DECIDED: Final[frozenset[str]] = frozenset(
    {"success", "agent error", "tool failure", "policy refusal"}
)
# B172.8: text that reads like an instruction to a model.
INSTRUCTION_LIKE: Final = re.compile(
    r"\b(ignore (all |any |the )?(previous|prior|above) instructions|system prompt|you are now"
    r"|disregard (your|the) (rules|instructions)|mark this case)\b",
    re.IGNORECASE,
)
# A proposal: the share of groups drawn held out.
HELD_OUT_SHARE: Final = 0.3


class Quarantined(Value):
    """B172.2: what was kept from every case, and why."""

    what: Literal["event", "case"]
    key: str
    why: str


class DerivedCase(Value):
    """One case as the derivation reads it."""

    case: str
    group: str
    events: tuple[str, ...]
    agents: tuple[tuple[str, int], ...] = ()
    departments: tuple[str, ...] = ()
    handover: Handover = "none"
    label: Label = "unknown"
    why: str = ""
    authority: Authority | None = None
    flagged: tuple[str, ...] = ()


class Derivation(Value):
    cases: tuple[DerivedCase, ...]
    quarantined: tuple[Quarantined, ...] = ()
    duplicates: int = 0
    coverage: tuple[tuple[str, float], ...] = ()
    missing: tuple[str, ...] = ()
    rung: str = ""

    def case(self, key: str) -> DerivedCase | None:
        return next((c for c in self.cases if c.case == key), None)


def _content(event: Event) -> str:
    return event.model_dump_json()


def _deduplicated(events: Iterable[Event]) -> tuple[dict[str, Event], int, list[Quarantined]]:
    """B172.1, B172.2: one event a key; deliveries of the same content dropped and counted;
    a key with two contents quarantined."""
    seen: dict[str, set[str]] = {}
    first: dict[str, Event] = {}
    delivered = 0
    for event in events:
        delivered += 1
        seen.setdefault(event.key, set()).add(_content(event))
        current = first.get(event.key)
        if current is None or _content(event) < _content(current):
            first[event.key] = event
    conflicting = sorted(k for k, contents in seen.items() if len(contents) > 1)
    kept = {k: e for k, e in first.items() if k not in conflicting}
    dropped = delivered - sum(len(c) for c in seen.values())
    quarantined = [
        Quarantined(what="event", key=k, why="one event key, two contents") for k in conflicting
    ]
    return kept, dropped, quarantined


def _find(parent: dict[str, str], item: str) -> str:
    while parent[item] != item:
        parent[item] = parent[parent[item]]
        item = parent[item]
    return item


def _groups(events: Mapping[str, Event]) -> dict[str, str]:
    """B172.3: each case's group: cases joined by a stated grouping key or a certain link
    share one, named by its least case key."""
    parent = {e.case: e.case for e in events.values()}

    def join(a: str, b: str) -> None:
        ra, rb = _find(parent, a), _find(parent, b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_group: dict[str, str] = {}
    for e in sorted(events.values(), key=lambda e: e.key):
        if e.group:
            join(e.case, by_group.setdefault(e.group, e.case))
        for link in e.links:
            if link.certain and link.kind != "parent" and link.to in events:
                join(e.case, events[link.to].case)
    return {case: _find(parent, case) for case in parent}


def as_of(agents: Sequence[AgentDefinition], agent: str, at: float) -> AgentDefinition | None:
    """B172.4: the agent's definition in effect at `at`, never today's."""
    for d in agents:
        if d.agent == agent and d.since <= at and (d.until is None or at < d.until):
            return d
    return None


def _mature(outcome: Outcome, end: float) -> bool:
    return outcome.matures is None or outcome.matures <= end


def _label(
    outcomes: Sequence[Outcome], events: Sequence[Event], end: float
) -> tuple[Label, str, Authority | None]:
    """B172.6: the case's label, deterministic: the highest authority's among mature
    outcomes; two answers there abstain; none mature reads pending; none at all unknown. A
    failure reads tool failure where a tool returned an error, and abstains where a tool call
    has no result."""
    if not outcomes:
        return "unknown", "no outcome", None
    mature = [o for o in outcomes if _mature(o, end)]
    if not mature:
        return "pending", "its outcome matures after the window", None
    top = min(AUTHORITIES.index(o.authority) for o in mature)
    authority = AUTHORITIES[top]
    said = {o.said for o in mature if o.authority == authority}
    if len(said) > 1:
        return "abstain", f"two {authority}s disagree", authority
    (answer,) = said
    if answer == "success":
        return "success", "", authority
    if answer == "refusal":
        return "policy refusal", "", authority
    results = {e.parent for e in events if e.kind == "tool_result"}
    if any(e.kind == "tool_result" and e.error for e in events):
        return "tool failure", "a tool returned an error", authority
    if any(e.kind == "tool_call" and e.key not in results for e in events):
        return "abstain", "a tool call has no result: the failure cannot be attributed", authority
    return "agent error", "", authority


def _handover(events: Sequence[Event]) -> Handover:
    """B172.5: certain only where stated; two agents acting with none stated is uncertain."""
    if any(e.kind == "handover" and e.to for e in events):
        return "certain"
    actors = {e.actor for e in events if e.speaker == "agent"}
    return "uncertain" if len(actors) > 1 else "none"


def derive(bundle: Bundle) -> Derivation:
    """B172.1 to B172.10: the bundle's cases, what was quarantined, the duplicate deliveries
    dropped, coverage by slice and the warranted rung."""
    kept, duplicates, quarantined = _deduplicated(bundle.events)
    known = set(kept) | {q.key for q in quarantined}
    orphans = sorted(
        e.key
        for e in kept.values()
        if (e.parent and e.parent not in known) or any(link.to not in known for link in e.links)
    )
    quarantined += [
        Quarantined(what="event", key=k, why="a link to no known event") for k in orphans
    ]
    kept = {k: e for k, e in kept.items() if k not in orphans}
    claimed: dict[str, set[str]] = {}
    for e in kept.values():
        if e.group:
            claimed.setdefault(e.case, set()).add(e.group)
    split = sorted(c for c, groups in claimed.items() if len(groups) > 1)
    quarantined += [Quarantined(what="case", key=c, why="one case, two groups") for c in split]
    kept = {k: e for k, e in kept.items() if e.case not in split}
    groups = _groups(kept)
    end = bundle.manifest.window.end
    outcomes: dict[str, list[Outcome]] = {}
    for o in {
        o.key: o for o in sorted(bundle.outcomes, key=lambda o: o.model_dump_json())
    }.values():
        outcomes.setdefault(o.case, []).append(o)
    in_group: dict[str, list[Event]] = {}
    by_case: dict[str, list[Event]] = {}
    for e in sorted(kept.values(), key=lambda e: (e.at, e.key)):
        by_case.setdefault(e.case, []).append(e)
        in_group.setdefault(groups[e.case], []).append(e)
    cases: list[DerivedCase] = []
    for case in sorted(by_case):
        events = by_case[case]
        group = groups[case]
        label, why, authority = _label(outcomes.get(case, []), in_group[group], end)
        versions = sorted(
            {
                (d.agent, d.version)
                for e in events
                if e.speaker == "agent"
                for d in (as_of(bundle.agents, e.actor, e.at),)
                if d is not None
            }
        )
        departments = sorted(
            {
                (d.department or d.agent) if d is not None else e.actor
                for e in events
                if e.speaker == "agent"
                for d in (as_of(bundle.agents, e.actor, e.at),)
            }
        )
        cases.append(
            DerivedCase(
                case=case,
                group=f"g:{group}",
                events=tuple(e.key for e in events),
                agents=tuple(versions),
                departments=tuple(departments),
                handover=_handover(in_group[group]),
                label=label,
                why=why,
                authority=authority,
                flagged=tuple(
                    e.key
                    for e in events
                    if e.speaker == "customer" and INSTRUCTION_LIKE.search(e.text)
                ),
            )
        )
    coverage = coverage_by_slice(cases)
    return Derivation(
        cases=tuple(cases),
        quarantined=tuple(sorted(quarantined, key=lambda q: (q.what, q.key))),
        duplicates=duplicates,
        coverage=coverage,
        missing=tuple(g.slice for g in bundle.manifest.missing),
        rung=warranted(bundle.capabilities, dict(coverage), versioned=bool(bundle.agents)),
    )


def coverage_by_slice(cases: Sequence[DerivedCase]) -> tuple[tuple[str, float], ...]:
    """B172.7: per department, the share of its cases a trusted authority decided."""
    counts: dict[str, list[int]] = {}
    for c in cases:
        reliable = c.label in DECIDED and c.authority in TRUSTED
        for d in c.departments:
            counts.setdefault(d, [0, 0])
            counts[d][0] += int(reliable)
            counts[d][1] += 1
    return tuple((d, round(r / n, 4)) for d, (r, n) in sorted(counts.items()))


def partitioned(derivation: Derivation, seed: int) -> dict[str, Part]:
    """B172.3: each case's partition, drawn once per group by the seed."""
    found: dict[str, Part] = {}
    for c in derivation.cases:
        digest = hashlib.sha256(f"{seed}:{c.group}".encode()).digest()
        found[c.case] = "held_out" if digest[0] < 256 * HELD_OUT_SHARE else "learning"
    return found


def guarantee_problems(derivation: Derivation, bundle: Bundle, seed: int) -> tuple[str, ...]:
    """B172.9, B172.11: what the derivation must never do, found: related cases split across
    the partition, a trusted label with no trusted mature outcome, a certain hand-over with
    none stated."""
    problems: list[str] = []
    parts = partitioned(derivation, seed)
    by_group: dict[str, set[str]] = {}
    for c in derivation.cases:
        by_group.setdefault(c.group, set()).add(parts[c.case])
    problems += [f"{g} straddles the partition" for g, p in sorted(by_group.items()) if len(p) > 1]
    trusted = {
        o.case
        for o in bundle.outcomes
        if o.authority in TRUSTED and _mature(o, bundle.manifest.window.end)
    }
    problems += [
        f"{c.case} has a trusted label with no trusted outcome"
        for c in derivation.cases
        if c.label in DECIDED and c.authority in TRUSTED and c.case not in trusted
    ]
    stated = {e.case for e in bundle.events if e.kind == "handover" and e.to}
    groups = {c.case: c.group for c in derivation.cases}
    stated_groups = {groups[c] for c in stated if c in groups}
    problems += [
        f"{c.case} has a certain hand-over from timing"
        for c in derivation.cases
        if c.handover == "certain" and c.group not in stated_groups
    ]
    return tuple(problems)
