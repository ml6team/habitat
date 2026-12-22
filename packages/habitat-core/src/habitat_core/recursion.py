"""The recursion view's projection (design note 050). Pure.

Folds a run's registry into what the recursion view and `habitat improver show` read: every
improver config with its producer and track record, the artefacts each config produced (level
0 under level 1, level 1 under level 2), the meta rounds with their probe rounds, and the meta
gate's decisions. The cheap score has this one implementation.
"""

import statistics
from collections import defaultdict
from typing import Literal

from .domain import Value
from .events import Layer, Log
from .improver_kinds import IMPROVER_KINDS, ImproverKind
from .improvers import FIELD_NOTES, IMPROVER_CONFIG_KIND, IMPROVES
from .meta import TrackRecord, probe_score, track_record
from .registry import DecisionRow, ExperimentInfo, ProbeRow, Registry, Status, registry

ConfigStatus = Status | Literal["seed"]


class ProducedRow(Value):
    """An artefact a config produced: a level-0 candidate, or a level-1 config."""

    seq: int
    agent: str
    layer: Layer
    candidate: str
    round: str
    status: Status


class ConfigRow(Value):
    id: str
    kind: ImproverKind
    level: int
    status: ConfigStatus
    active: bool
    parent: str | None
    # Who made it: "seed", "person", "meta" (the meta-improver), or another improver's name.
    improver: str
    # The level-2 config whose meta round proposed it; none for seeds and a person's configs.
    producer: str | None
    record: TrackRecord
    produced: tuple[ProducedRow, ...]


class MetaRoundRow(Value):
    """One meta round: its probe rounds in order, where it started and what came out best."""

    round: str
    kind: ImproverKind
    meta_config: str | None
    probe_agent: str
    start: str | None
    best: str | None
    probes: tuple[ProbeRow, ...]
    proposed: tuple[str, ...]


class RecursionView(Value):
    kinds: tuple[ImproverKind, ...]
    configs: tuple[ConfigRow, ...]
    rounds: tuple[MetaRoundRow, ...]
    gates: tuple[DecisionRow, ...]
    experiment: ExperimentInfo | None
    # The catalogue the view shows beside a config: what each kind improves, what each field
    # changes (note 048).
    improves: dict[ImproverKind, str]
    notes: dict[ImproverKind, dict[str, str]]


def _active_at(found: Registry, kind: str, seq: int) -> str | None:
    """The kind's active config just before `seq`, from promotions and rollbacks."""
    moves = [
        h
        for h in found.history
        if (h.agent, h.layer) == (kind, "improver") and h.kind != "decline" and h.seq < seq
    ]
    return moves[-1].artefact if moves else None


def _best(probes: tuple[ProbeRow, ...], start: str | None) -> str | None:
    """The config with the highest mean score in the round; the start wins ties."""
    scores: dict[str, list[float]] = defaultdict(list)
    for probe in probes:
        scores[probe.config].append(probe_score(probe))
    if not scores:
        return None
    means = {config: statistics.fmean(found) for config, found in scores.items()}
    top = max(means.values())
    if start is not None and means.get(start) == top:
        return start
    return next(config for config, value in means.items() if value == top)


def _rounds(found: Registry) -> tuple[MetaRoundRow, ...]:
    grouped: dict[str, list[ProbeRow]] = defaultdict(list)
    for probe in found.probes:
        if probe.purpose == "search":
            grouped[probe.round].append(probe)
    rows: list[MetaRoundRow] = []
    for name, probes in grouped.items():
        first = probes[0]
        start = _active_at(found, first.kind, first.seq)
        ordered = tuple(probes)
        rows.append(
            MetaRoundRow(
                round=name,
                kind=first.kind,
                meta_config=first.improver_config,
                probe_agent=first.probe_agent,
                start=start,
                best=_best(ordered, start),
                probes=ordered,
                proposed=tuple(
                    c.candidate
                    for c in found.candidates
                    if (c.layer, c.agent, c.round) == ("improver", first.kind, name)
                ),
            )
        )
    return tuple(rows)


def _status(found: Registry, kind: str, config: str) -> ConfigStatus:
    proposals = [
        c for c in found.candidates if (c.agent, c.layer, c.candidate) == (kind, "improver", config)
    ]
    if proposals:
        return proposals[-1].status
    seeded = any(
        h.kind == "promote"
        and h.gate is None
        and (h.agent, h.layer, h.artefact) == (kind, "improver", config)
        for h in found.history
    )
    return "seed" if seeded else "proposed"


def recursion_view(found: Registry) -> RecursionView:
    """B050.8 and B050.9: configs with producers, track records and what they produced."""
    nodes = {a.id: a for a in found.artefacts if a.kind == IMPROVER_CONFIG_KIND}
    rows: list[ConfigRow] = []
    kinds: set[str] = set()
    for kind in IMPROVER_KINDS:
        mine = {
            *(c.candidate for c in found.candidates if (c.agent, c.layer) == (kind, "improver")),
            *(c.parent for c in found.candidates if (c.agent, c.layer) == (kind, "improver")),
            *(h.artefact for h in found.history if (h.agent, h.layer) == (kind, "improver")),
        }
        active = next(
            (a.artefact for a in found.active if (a.agent, a.layer) == (kind, "improver")), None
        )
        for config in (n for n in nodes.values() if n.id in mine):
            kinds.add(kind)
            proposal = next(
                (
                    c
                    for c in reversed(found.candidates)
                    if (c.agent, c.layer, c.candidate) == (kind, "improver", config.id)
                ),
                None,
            )
            rows.append(
                ConfigRow(
                    id=config.id,
                    kind=kind,
                    level=config.level,
                    status=_status(found, kind, config.id),
                    active=config.id == active,
                    parent=proposal.parent if proposal else (config.parents or (None,))[0],
                    improver=proposal.improver if proposal else "seed",
                    producer=proposal.improver_config if proposal else None,
                    record=track_record(found, config.id),
                    produced=tuple(
                        ProducedRow(
                            seq=c.seq,
                            agent=c.agent,
                            layer=c.layer,
                            candidate=c.candidate,
                            round=c.round,
                            status=c.status,
                        )
                        for c in found.candidates
                        if c.improver_config == config.id
                    ),
                )
            )
    rows.sort(key=lambda r: (IMPROVER_KINDS.index(r.kind), nodes[r.id].seq))
    return RecursionView(
        kinds=tuple(k for k in IMPROVER_KINDS if k in kinds),
        configs=tuple(rows),
        rounds=_rounds(found),
        gates=tuple(d for d in found.decisions if d.layer == "improver"),
        experiment=found.experiment,
        improves=dict(IMPROVES),
        notes={kind: dict(notes) for kind, notes in FIELD_NOTES.items()},
    )


def recursion(log: Log) -> RecursionView:
    return recursion_view(registry(log))
