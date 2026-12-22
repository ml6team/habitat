"""Improver configs in a run's registry (design note 048): storing, seeding, proposing them,
and the constitution's caps on the rounds they run.

One config per improver kind is active per run, on the registry's `improver` layer with the
kind in the agent field. The first time a run needs a kind's config, its seed (today's
hard-coded defaults) is registered and promoted by the system, as a context seed is.
"""

from datetime import UTC, datetime

from habitat_core.envelope import improver_envelope_problems
from habitat_core.events import Actor
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    ImproverConfig,
    improver_config_id,
    parse_config,
    seed_config,
)
from habitat_core.problems import Problem
from habitat_core.registry import active_artefact, registry

from habitat_control.core.registry import config_proposal, config_registration, seed_promotion_of
from habitat_control.ports import EventStore
from habitat_control.shell.artefacts import get_config, put_config
from habitat_control.shell.gate import envelope_policy
from habitat_control.shell.runner import EpisodeError, Settings, artefact_store, ensure_run

SYSTEM = Actor(kind="system", id="control")
PERSON_IMPROVER = "person"


def store_config(
    settings: Settings,
    store: EventStore,
    config: ImproverConfig,
    parents: tuple[str, ...] = (),
) -> str:
    """Put the config in the artefact store and register it in the run, once."""
    found = put_config(artefact_store(settings), config)
    event = config_registration(store.read(), config, parents)
    if event is not None:
        store.append(event, SYSTEM, datetime.now(UTC))
    return found


def active_config_id(store: EventStore, kind: ImproverKind) -> str | None:
    return active_artefact(registry(store.read()), kind, "improver")


def resolve_config(settings: Settings, store: EventStore, kind: ImproverKind) -> ImproverConfig:
    """The kind's active config in the run; the first time, its seed is registered and
    promoted by the system with the reason "seed" (B048.8)."""
    current = active_config_id(store, kind)
    if current is not None:
        return get_config(artefact_store(settings), current)
    seed = seed_config(kind)
    store_config(settings, store, seed)
    store.append(
        seed_promotion_of(kind, "improver", improver_config_id(seed)), SYSTEM, datetime.now(UTC)
    )
    return seed


def active_config(settings: Settings, run_id: str, kind: ImproverKind) -> ImproverConfig | None:
    """The kind's active config, without seeding one (`habitat improver show`)."""
    current = active_config_id(ensure_run(settings, run_id), kind)
    return get_config(artefact_store(settings), current) if current is not None else None


def round_caps(settings: Settings) -> dict[ImproverKind, int]:
    """The constitution's caps on a round's episodes per kind (`budgets.yaml`, `rounds`)."""
    return dict(settings.workspace.budgets.rounds)


def check_round(settings: Settings, kind: ImproverKind, episodes: int) -> None:
    """B048.3: a round whose episodes exceed the kind's cap is refused before it starts."""
    cap = round_caps(settings).get(kind)
    if cap is not None and episodes > cap:
        raise EpisodeError(
            f"a {kind} round of {episodes} episodes is above the cap of {cap} in budgets.yaml"
        )


def envelope_problems(
    settings: Settings, candidate: ImproverConfig, incumbent: ImproverConfig
) -> tuple[str, ...]:
    return improver_envelope_problems(
        candidate, incumbent, envelope_policy(settings), round_caps(settings)
    )


def propose_config(
    settings: Settings,
    run_id: str,
    candidate: ImproverConfig,
    *,
    parent: str,
    improver: str,
    round_id: str,
    actor: Actor,
    producer: str | None = None,
) -> str:
    """Register a config and record it as proposed on the improver layer."""
    store = ensure_run(settings, run_id)
    store_config(settings, store, candidate, (parent,))
    store.append(
        config_proposal(candidate, parent, improver, round_id, producer), actor, datetime.now(UTC)
    )
    return improver_config_id(candidate)


def propose_config_text(
    settings: Settings, run_id: str, kind: ImproverKind, text: str, *, actor: Actor
) -> str:
    """A person's config (B048.12): JSON over the active config of the kind, refused before
    anything is recorded when it is not valid or falls outside the envelope; improver
    `person`. A config without a `kind` field is read as one of `kind`."""
    parsed = parse_config(text, kind)
    if isinstance(parsed, Problem):
        raise EpisodeError(parsed.message)
    store = ensure_run(settings, run_id)
    active = resolve_config(settings, store, kind)
    if improver_config_id(parsed) == improver_config_id(active):
        raise EpisodeError(f"this is the active {kind} config: nothing to propose")
    outside = envelope_problems(settings, parsed, active)
    if outside:
        raise EpisodeError("outside the envelope: " + "; ".join(outside))
    return propose_config(
        settings, run_id, parsed, parent=improver_config_id(active), improver=PERSON_IMPROVER,
        round_id=f"person-{datetime.now(UTC):%Y%m%d-%H%M%S}", actor=actor,
    )  # fmt: skip
