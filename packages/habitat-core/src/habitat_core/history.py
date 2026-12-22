"""Versions per owner and layer, and the Timeline, as projections of a run's log (note 055).
Pure.

An owner is an agent (its context, harness and model), a department (its environment's
curriculum) or anything else the registry keys a layer by (an improver kind's configuration,
from Phase 7). Layers are read as strings from the events, so a layer added later appears
without a change here.
"""

from collections.abc import Iterable
from typing import Literal

from pydantic import AwareDatetime

from .domain import Value
from .events import (
    SEED_REASON,
    ActorKind,
    ArtefactPromoted,
    DayStarted,
    Envelope,
    EnvironmentAdopted,
    GateDecided,
    PromotionDeclined,
    RolledBack,
    RunStarted,
)

# Core to atmosphere, as deck slide 2 draws them.
LAYER_ORDER: tuple[str, ...] = ("model", "harness", "context", "environment")
ENVIRONMENT = "environment"

ChangeKind = Literal["seed", "promote", "rollback", "adopt"]
MarkKind = Literal["seed", "promote", "reject", "decline", "hold", "rollback", "adopt"]
OwnerKind = Literal["agent", "department", "other"]


class Change(Value):
    """One event that made a version active for an owner and layer."""

    seq: int
    at: AwareDatetime
    owner: str
    layer: str
    kind: ChangeKind
    # The artefact made active; for an environment, its curriculum's variants (none: the base).
    artefact: str | None
    variants: tuple[str, ...] = ()
    actor: ActorKind
    reason: str
    gate: int | None = None


def _change(
    envelope: Envelope,
    owner: str,
    layer: str,
    kind: ChangeKind,
    artefact: str | None,
    reason: str,
    gate: int | None = None,
    variants: tuple[str, ...] = (),
) -> Change:
    return Change(
        seq=envelope.seq,
        at=envelope.at,
        owner=owner,
        layer=layer,
        kind=kind,
        artefact=artefact,
        variants=variants,
        actor=envelope.actor.kind,
        reason=reason,
        gate=gate,
    )


def changes(log: Iterable[Envelope]) -> tuple[Change, ...]:
    """Every promotion, rollback and adoption in log order."""
    found: list[Change] = []
    for envelope in log:
        match envelope.payload:
            case ArtefactPromoted() as p:
                seed = p.gate is None and p.reason == SEED_REASON
                kind: ChangeKind = "seed" if seed else "promote"
                found.append(
                    _change(envelope, p.agent, str(p.layer), kind, p.artefact, p.reason, p.gate)
                )
            case RolledBack() as p:
                found.append(
                    _change(envelope, p.agent, str(p.layer), "rollback", p.restored, p.reason)
                )
            case EnvironmentAdopted() as p:
                first = p.variants[0] if p.variants else None
                found.append(
                    _change(
                        envelope,
                        p.department,
                        ENVIRONMENT,
                        "adopt",
                        first,
                        p.reason,
                        variants=p.variants,
                    )
                )
            case _:
                pass
    return tuple(found)


def _key(change: Change) -> str:
    """What a version is: an artefact, or for an environment its curriculum ("" is the base)."""
    if change.layer == ENVIRONMENT and change.kind == "adopt":
        return "|".join(change.variants)
    return change.artefact or ""


def label(layer: str, version: int) -> str:
    """A version badge: the layer's initial and the version, `c03`."""
    return f"{layer[:1]}{version:02d}"


class Versioned(Value):
    """A change with the version it made active."""

    change: Change
    version: int


def versioned(found: Iterable[Change]) -> tuple[Versioned, ...]:
    """Number each change's version: its key's position among the distinct keys made active
    for that owner and layer, first first. An environment starts at its base, version 1."""
    seen: dict[tuple[str, str], list[str]] = {}
    out: list[Versioned] = []
    for change in found:
        keys = seen.setdefault(
            (change.owner, change.layer), [""] if change.layer == ENVIRONMENT else []
        )
        key = _key(change)
        if key not in keys:
            keys.append(key)
        out.append(Versioned(change=change, version=keys.index(key) + 1))
    return tuple(out)


# --- The Timeline ----------------------------------------------------------------------------


class Segment(Value):
    """One version, from the change that made it active to the next one (none: still active)."""

    artefact: str | None
    variants: tuple[str, ...] = ()
    version: int
    label: str
    start: int
    end: int | None
    start_at: AwareDatetime
    end_at: AwareDatetime | None
    kind: ChangeKind
    actor: ActorKind
    reason: str
    gate: int | None = None


class Mark(Value):
    seq: int
    at: AwareDatetime
    kind: MarkKind
    artefact: str | None
    label: str
    actor: ActorKind
    text: str


class Lane(Value):
    owner: str
    owner_kind: OwnerKind
    layer: str
    segments: tuple[Segment, ...]
    marks: tuple[Mark, ...]


class DayTick(Value):
    day: int
    seq: int
    at: AwareDatetime


class TimelineView(Value):
    lanes: tuple[Lane, ...]
    days: tuple[DayTick, ...]
    first_at: AwareDatetime | None
    last_at: AwareDatetime | None
    last_seq: int


def short(artefact: str | None) -> str:
    return "base" if artefact is None else artefact.removeprefix("sha256:")[:8]


def _owner_kind(owner: str, layer: str, agents: frozenset[str]) -> OwnerKind:
    if layer == ENVIRONMENT:
        return "department"
    return "agent" if owner in agents and layer in LAYER_ORDER else "other"


def actor_phrase(kind: str) -> str:
    """Who acted, as the views say it: a simulated person is never shown as a person (note
    062; B055.9)."""
    return {
        "human": "a person",
        "simulated_person": "a simulated person",
    }.get(kind, f"the {kind}")


def _decision_marks(envelope: Envelope) -> tuple[tuple[str, str], Mark] | None:
    """Gate rejections and holds, and a person's declines: decisions that changed nothing."""
    at, actor = envelope.at, envelope.actor.kind
    match envelope.payload:
        case GateDecided(outcome="reject" | "hold") as p:
            kind: MarkKind = "reject" if p.outcome == "reject" else "hold"
            verb = "rejected by the gate" if kind == "reject" else "held for a person"
            mark = Mark(
                seq=envelope.seq,
                at=at,
                kind=kind,
                artefact=p.candidate,
                label=short(p.candidate),
                actor=actor,
                text=f"{p.layer} {short(p.candidate)} {verb}",
            )
            return (p.agent, str(p.layer)), mark
        case PromotionDeclined() as p:
            mark = Mark(
                seq=envelope.seq,
                at=at,
                kind="decline",
                artefact=p.candidate,
                label=short(p.candidate),
                actor=actor,
                text=(
                    f"{p.layer} {short(p.candidate)} declined by {actor_phrase(actor)}: {p.reason}"
                ),
            )
            return (p.agent, str(p.layer)), mark
        case _:
            return None


_CHANGE_TEXT: dict[ChangeKind, str] = {
    "seed": "seeded",
    "promote": "promoted",
    "rollback": "restored by a rollback",
    "adopt": "adopted",
}


def _lane_order(
    key: tuple[str, str], agents: tuple[str, ...], departments: tuple[str, ...]
) -> tuple[int, int, int, str, str]:
    owner, layer = key
    if layer == ENVIRONMENT and owner in departments:
        return (1, departments.index(owner), 0, "", "")
    if owner in agents and layer in LAYER_ORDER:
        return (0, agents.index(owner), LAYER_ORDER.index(layer), "", "")
    return (2, 0, 0, layer, owner)


def history(log: Iterable[Envelope]) -> TimelineView:
    """Lanes per owner and layer with their versions and marks; day starts as ticks."""
    envelopes = tuple(log)
    started = next((e.payload for e in envelopes if isinstance(e.payload, RunStarted)), None)
    agents = tuple(a.id for a in started.agents) if started else ()
    departments = tuple(d.id for d in started.departments) if started else ()
    segments: dict[tuple[str, str], list[Segment]] = {}
    marks: dict[tuple[str, str], list[Mark]] = {}
    for item in versioned(changes(envelopes)):
        change = item.change
        key = (change.owner, change.layer)
        lane = segments.setdefault(key, [])
        if lane:
            last = lane[-1]
            lane[-1] = last.model_copy(update={"end": change.seq, "end_at": change.at})
        badge = label(change.layer, item.version)
        lane.append(
            Segment(
                artefact=change.artefact,
                variants=change.variants,
                version=item.version,
                label=badge,
                start=change.seq,
                end=None,
                start_at=change.at,
                end_at=None,
                kind=change.kind,
                actor=change.actor,
                reason=change.reason,
                gate=change.gate,
            )
        )
        marks.setdefault(key, []).append(
            Mark(
                seq=change.seq,
                at=change.at,
                kind=change.kind,
                artefact=change.artefact,
                label=badge,
                actor=change.actor,
                text=f"{change.layer} {badge} {_CHANGE_TEXT[change.kind]}",
            )
        )
    for envelope in envelopes:
        found = _decision_marks(envelope)
        if found is not None:
            key, mark = found
            marks.setdefault(key, []).append(mark)
            segments.setdefault(key, [])
    agent_set = frozenset(agents)
    lanes = tuple(
        Lane(
            owner=owner,
            owner_kind=_owner_kind(owner, layer, agent_set),
            layer=layer,
            segments=tuple(segments.get((owner, layer), ())),
            marks=tuple(sorted(marks.get((owner, layer), ()), key=lambda m: m.seq)),
        )
        for owner, layer in sorted(segments, key=lambda k: _lane_order(k, agents, departments))
    )
    days = tuple(
        DayTick(day=e.payload.day, seq=e.seq, at=e.at)
        for e in envelopes
        if isinstance(e.payload, DayStarted)
    )
    return TimelineView(
        lanes=lanes,
        days=days,
        first_at=envelopes[0].at if envelopes else None,
        last_at=envelopes[-1].at if envelopes else None,
        last_seq=envelopes[-1].seq if envelopes else -1,
    )
