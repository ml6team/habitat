"""The Overview: what every agent runs now, layer by layer (design note 055). Pure.

Three rings per agent from core to atmosphere (harness, context, environment), each with its
version badge, what waits for a person and whether it just changed; the latest
sealed rate that measured the agent's active configuration; layers the four do not name
(improver configurations, plugins) as other rings. Folded from the log up to a cursor.
"""

from collections.abc import Iterable
from typing import Literal

from pydantic import AwareDatetime

from .domain import Value
from .events import (
    ArtefactPromoted,
    CandidateProposed,
    DayStarted,
    Envelope,
    EnvironmentAdopted,
    EpisodeCompleted,
    GateDecided,
    PromotionDeclined,
    RolledBack,
    RunStarted,
    SealedMeasured,
)
from .gate import SealedEvidence
from .history import (
    ENVIRONMENT,
    LAYER_ORDER,
    Versioned,
    actor_phrase,
    changes,
    label,
    short,
    versioned,
)
from .registry import RETIRED_LAYERS

# A ring pulses for this many events after its layer changed (B055.5).
PULSE_EVENTS = 50
RECENT = 6
# The person in the agent's seat (`habitat play --as agent`) is not an agent with layers.
HUMAN_AGENT = "human"
EMPTY: dict[str, str] = {
    "harness": "default profile",
    "context": "none",
    ENVIRONMENT: "base environment",
}


class Ring(Value):
    owner: str
    layer: str
    artefact: str | None
    variants: tuple[str, ...] = ()
    version: int
    label: str
    # Why a layer has no active artefact, or empty when it has one.
    note: str = ""
    since: int | None = None
    pulse: bool = False
    # Candidates recommended or held for this owner and layer, waiting for a person.
    waiting: int = 0
    # Candidates proposed and never gated (V4, note 063): nothing waits on a decision.
    proposed: int = 0


class SealedNow(Value):
    """The latest sealed rate that measured the agent's active configuration."""

    rate: float
    episodes: int
    seq: int
    layer: str
    artefact: str
    source: Literal["gate", "measurement"]
    stale: bool


class AgentOverview(Value):
    agent: str
    name: str
    home: str | None
    owned: bool
    rings: tuple[Ring, ...]
    environments: tuple[Ring, ...]
    sealed: SealedNow | None


class Activity(Value):
    seq: int
    at: AwareDatetime
    kind: str
    owner: str
    layer: str
    text: str


class OverviewView(Value):
    at: int
    agents: tuple[AgentOverview, ...]
    others: tuple[Ring, ...]
    episodes: int
    verified: int
    recent: tuple[Activity, ...]


# --- Folds ----------------------------------------------------------------------------------


def _latest(items: Iterable[Versioned]) -> dict[tuple[str, str], Versioned]:
    latest: dict[tuple[str, str], Versioned] = {}
    for item in items:
        latest[(item.change.owner, item.change.layer)] = item
    return latest


Standing = Literal["proposed", "waiting", "settled"]


def _standing(envelopes: tuple[Envelope, ...]) -> dict[tuple[str, str, str], Standing]:
    """Each candidate: proposed and never gated, waiting for a person (its latest decision
    recommends or holds it, not promoted or declined since), or settled (B055.2, V4)."""
    state: dict[tuple[str, str, str], Standing] = {}
    for envelope in envelopes:
        match envelope.payload:
            case CandidateProposed() as p:
                state.setdefault((p.agent, str(p.layer), p.candidate), "proposed")
            case GateDecided() as p:
                waits = p.outcome in ("promote", "hold")
                state[(p.agent, str(p.layer), p.candidate)] = "waiting" if waits else "settled"
            case ArtefactPromoted() as p:
                state[(p.agent, str(p.layer), p.artefact)] = "settled"
            case PromotionDeclined() as p:
                state[(p.agent, str(p.layer), p.candidate)] = "settled"
            case _:
                pass
    return state


def _counts(
    state: dict[tuple[str, str, str], Standing], standing: Standing
) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for (owner, layer, _), found in state.items():
        if found == standing:
            counts[(owner, layer)] = counts.get((owner, layer), 0) + 1
    return counts


def _ring(
    owner: str,
    layer: str,
    item: Versioned | None,
    at: int,
    waiting: dict[tuple[str, str], int],
    proposed: dict[tuple[str, str], int] | None = None,
) -> Ring:
    waits = waiting.get((owner, layer), 0)
    untried = (proposed or {}).get((owner, layer), 0)
    if item is None:
        base = layer == ENVIRONMENT
        return Ring(
            owner=owner,
            layer=layer,
            artefact=None,
            version=1 if base else 0,
            label=label(layer, 1) if base else "",
            note=EMPTY.get(layer, "none"),
            waiting=waits,
            proposed=untried,
        )
    change = item.change
    return Ring(
        owner=owner,
        layer=layer,
        artefact=change.artefact,
        variants=change.variants,
        version=item.version,
        label=label(layer, item.version),
        note=EMPTY[ENVIRONMENT] if layer == ENVIRONMENT and not change.variants else "",
        since=change.seq,
        # A pulse says the layer learned: a seed is where it started, not a change.
        pulse=change.kind != "seed" and change.seq <= at < change.seq + PULSE_EVENTS,
        waiting=waits,
        proposed=untried,
    )


def _evidence(
    envelopes: tuple[Envelope, ...], agent: str
) -> list[tuple[int, str, str, str, SealedEvidence, Literal["gate", "measurement"]]]:
    """(seq, layer, candidate, incumbent, evidence, source) for the agent, in log order."""
    found: list[tuple[int, str, str, str, SealedEvidence, Literal["gate", "measurement"]]] = []
    for envelope in envelopes:
        match envelope.payload:
            case GateDecided(sealed=SealedEvidence() as sealed) as p if p.agent == agent:
                found.append((envelope.seq, str(p.layer), p.candidate, p.incumbent, sealed, "gate"))
            case SealedMeasured() as p if p.agent == agent:
                found.append(
                    (envelope.seq, str(p.layer), p.artefact, p.reference, p.sealed, "measurement")
                )
            case _:
                pass
    return found


def _active_at(items: tuple[Versioned, ...], agent: str, seq: int) -> dict[str, str | None]:
    active: dict[str, str | None] = {}
    for item in items:
        if item.change.owner == agent and item.change.seq <= seq:
            active[item.change.layer] = item.change.artefact
    return active


def _sealed_now(
    envelopes: tuple[Envelope, ...], items: tuple[Versioned, ...], agent: str
) -> SealedNow | None:
    """The latest evidence whose arm is active now on its layer; stale when another layer
    changed after it, so the configuration it measured is no longer the one running (B055.6)."""
    now = _active_at(items, agent, envelopes[-1].seq if envelopes else -1)
    for seq, layer, candidate, incumbent, sealed, source in reversed(_evidence(envelopes, agent)):
        active = now.get(layer)
        if active == candidate:
            arm, artefact = sealed.pooled.candidate, candidate
        elif active == incumbent:
            arm, artefact = sealed.pooled.incumbent, incumbent
        else:
            continue
        measured = {**_active_at(items, agent, seq), layer: artefact}
        stale = {k: v for k, v in now.items() if k in LAYER_ORDER} != {
            k: v for k, v in measured.items() if k in LAYER_ORDER
        }
        return SealedNow(
            rate=arm.rate,
            episodes=arm.episodes,
            seq=seq,
            layer=layer,
            artefact=artefact,
            source=source,
            stale=stale,
        )
    return None


def _activity(envelope: Envelope, items: dict[int, Versioned]) -> Activity | None:
    at = envelope.at
    who = actor_phrase(envelope.actor.kind)
    match envelope.payload:
        case ArtefactPromoted() | RolledBack() | EnvironmentAdopted() if envelope.seq in items:
            change = items[envelope.seq].change
            badge = label(change.layer, items[envelope.seq].version)
            verb = {
                "seed": "seeded",
                "promote": f"promoted by {who}",
                "rollback": f"restored by {who}",
                "adopt": f"adopted by {who}",
            }[change.kind]
            return Activity(
                seq=envelope.seq, at=at, kind=change.kind, owner=change.owner,
                layer=change.layer, text=f"{change.owner}: {change.layer} {badge} {verb}",
            )  # fmt: skip
        case GateDecided() as p:
            verdict = {"promote": "recommended", "hold": "held for a person", "reject": "rejected"}
            return Activity(
                seq=envelope.seq, at=at, kind=f"gate_{p.outcome}", owner=p.agent,
                layer=str(p.layer),
                text=f"{p.agent}: {p.layer} {short(p.candidate)} {verdict[p.outcome]} by the gate",
            )  # fmt: skip
        case PromotionDeclined() as p:
            return Activity(
                seq=envelope.seq, at=at, kind="decline", owner=p.agent, layer=str(p.layer),
                text=f"{p.agent}: {p.layer} {short(p.candidate)} declined by {who}",
            )  # fmt: skip
        case _:
            return None


def overview(log: Iterable[Envelope], at: int | None = None) -> OverviewView:
    """The overview of the log's prefix up to seq `at` (the whole log when none)."""
    envelopes = tuple(e for e in log if at is None or e.seq <= at)
    cursor = envelopes[-1].seq if envelopes else -1
    started = next((e.payload for e in envelopes if isinstance(e.payload, RunStarted)), None)
    agents = tuple(a for a in (started.agents if started else ()) if a.id != HUMAN_AGENT)
    items = versioned(changes(envelopes))
    latest = _latest(items)
    standing = _standing(envelopes)
    waiting = _counts(standing, "waiting")
    proposed = _counts(standing, "proposed")
    bundles = {
        b.agent: b for e in envelopes if isinstance(e.payload, DayStarted) for b in e.payload.agents
    }
    model_layer = {owner for (owner, layer) in (*latest, *waiting) if layer == "model"} | {
        e.payload.agent
        for e in envelopes
        if isinstance(e.payload, CandidateProposed) and e.payload.layer == "model"
    }
    rows: list[AgentOverview] = []
    for agent in agents:
        bundle = bundles.get(agent.id)
        home = bundle.home if bundle else (agent.badges[0] if agent.badges else None)
        # Note 121: the owned model's layer is gone; its changes stay on the Timeline only.
        rings = [_ring(agent.id, layer, latest.get((agent.id, layer)), cursor, waiting, proposed)
                 for layer in LAYER_ORDER
                 if layer != ENVIRONMENT and layer not in RETIRED_LAYERS]  # fmt: skip
        environments = tuple(
            _ring(d, ENVIRONMENT, latest.get((d, ENVIRONMENT)), cursor, waiting)
            for d in agent.badges
        )
        home_ring = next((r for r in environments if r.owner == home), None)
        if home_ring is None and home is not None:
            home_ring = _ring(home, ENVIRONMENT, latest.get((home, ENVIRONMENT)), cursor, waiting)
        rows.append(
            AgentOverview(
                agent=agent.id,
                name=agent.name,
                home=home,
                owned=(bundle.owned if bundle else False) or agent.id in model_layer,
                rings=(*rings, *((home_ring,) if home_ring else ())),
                environments=environments,
                sealed=_sealed_now(envelopes, items, agent.id),
            )
        )
    agent_ids = {a.id for a in agents}
    departments = {d.id for d in (started.departments if started else ())}
    other_keys = sorted(
        {
            key
            for key in (*latest, *waiting)
            if not (
                (key[0] in agent_ids and key[1] in LAYER_ORDER and key[1] != ENVIRONMENT)
                or (key[1] == ENVIRONMENT and key[0] in departments)
                or key[1] in RETIRED_LAYERS
            )
        },
        key=lambda k: (k[1], k[0]),
    )
    others = tuple(
        _ring(o, layer, latest.get((o, layer)), cursor, waiting, proposed)
        for o, layer in other_keys
    )
    by_seq = {item.change.seq: item for item in items}
    activity = [a for e in envelopes if (a := _activity(e, by_seq)) is not None]
    completed = [e.payload for e in envelopes if isinstance(e.payload, EpisodeCompleted)]
    return OverviewView(
        at=cursor,
        agents=tuple(rows),
        others=others,
        episodes=len(completed),
        verified=sum(1 for c in completed if c.passed),
        recent=tuple(reversed(activity[-RECENT:])),
    )
