"""Registry operations on a run: proposing a context or a harness profile, rolling back any
layer (design notes 020 and 040)."""

import os
from collections.abc import Mapping
from datetime import UTC, datetime

from habitat_core.context import AgentContext, context_id
from habitat_core.envelope import harness_envelope_problems
from habitat_core.events import Actor, ArtefactPromoted, Layer, RolledBack
from habitat_core.harness import HarnessProfile, parse_settings, profile_id
from habitat_core.problems import Problem
from habitat_core.registry import active_artefact, registry, rollback_target

from habitat_control.core.registry import harness_proposal, proposal
from habitat_control.shell.artefacts import get_profile
from habitat_control.shell.gate import envelope_policy, people_routing
from habitat_control.shell.offers import Offers, live_offers
from habitat_control.shell.people import raise_due, request_on
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    artefact_store,
    ensure_run,
    manifest,
    store_context,
    store_profile,
)

PERSON_IMPROVER = "person"

LEARNER = "learner"


def operator(environ: Mapping[str, str] = os.environ) -> Actor:
    """The person at the controls. Never the OS user name, which would leak into shared logs."""
    return Actor(kind="human", id=environ.get("HABITAT_OPERATOR", "operator"))


def propose(
    settings: Settings,
    run_id: str,
    agent: str,
    candidate: AgentContext,
    *,
    parent: str,
    improver: str,
    round_id: str,
    actor: Actor | None = None,
    improver_config: str | None = None,
) -> str:
    """Register `candidate` and record it as proposed, or refuse before recording anything."""
    found = proposal(
        manifest(settings, agent), candidate, parent, improver, round_id, improver_config
    )
    if isinstance(found, Problem):
        raise EpisodeError(found.render())
    store = ensure_run(settings, run_id)
    store_context(settings, store, candidate)
    store.append(found, actor or Actor(kind="learner", id=improver), datetime.now(UTC))
    return context_id(candidate)


def propose_profile(
    settings: Settings,
    run_id: str,
    agent: str,
    candidate: HarnessProfile,
    *,
    parent: str,
    improver: str,
    round_id: str,
    actor: Actor | None = None,
    improver_config: str | None = None,
) -> str:
    """Register a harness `candidate` and record it as proposed, or refuse before recording."""
    found = harness_proposal(
        manifest(settings, agent), candidate, parent, improver, round_id, improver_config
    )
    if isinstance(found, Problem):
        raise EpisodeError(found.render())
    store = ensure_run(settings, run_id)
    store_profile(settings, store, candidate)
    store.append(found, actor or Actor(kind="learner", id=improver), datetime.now(UTC))
    return profile_id(candidate)


def active_harness(settings: Settings, run_id: str, agent: str) -> HarnessProfile:
    """The agent's active profile in the run; refused when none is active yet."""
    current = active_artefact(registry(ensure_run(settings, run_id).read()), agent, "harness")
    if current is None:
        raise EpisodeError(f"{agent} has no active harness yet: run one episode to seed it")
    return get_profile(artefact_store(settings), current)


def propose_settings(
    settings: Settings,
    run_id: str,
    agent: str,
    text: str,
    *,
    actor: Actor,
    offers: Offers | None = None,
) -> str:
    """A person's harness candidate (B042.9): settings as JSON over the active profile, checked
    against the envelope and refused before anything is recorded; improver `person`. Tool
    names and retrieval are checked against what the sessions offer (note 065): `offers`, or
    the running services' when the settings need them."""
    active = active_harness(settings, run_id, agent)
    parsed = parse_settings(text)
    if isinstance(parsed, Problem):
        raise EpisodeError(parsed.message)
    candidate = active.model_copy(update={"settings": parsed})
    if profile_id(candidate) == profile_id(active):
        raise EpisodeError("these settings are the active profile's: nothing to propose")
    from habitat_control.shell.plugins import plugin_standings  # it imports this module

    # Note 053: a person's candidate may add only plugins a person approved.
    cleared = plugin_standings(ensure_run(settings, run_id))
    sessions = (offers or live_offers(settings, manifest(settings, agent)))(candidate)
    outside = harness_envelope_problems(
        candidate, active, envelope_policy(settings), cleared, sessions=sessions
    )
    if outside:
        raise EpisodeError("outside the envelope: " + "; ".join(outside))
    return propose_profile(
        settings, run_id, agent, candidate, parent=profile_id(active),
        improver=PERSON_IMPROVER, round_id=f"person-{datetime.now(UTC):%Y%m%d-%H%M%S}",
        actor=actor,
    )  # fmt: skip


def roll_back(
    settings: Settings,
    run_id: str,
    agent: str,
    *,
    to: str | None,
    reason: str,
    actor: Actor,
    layer: Layer = "context",
) -> tuple[str, str]:
    """Repoint the agent's active artefact of `layer` to an earlier promoted one: (undone,
    restored). The other layers stay as they are (B040.9)."""
    store = ensure_run(settings, run_id)
    found = registry(store.read())
    target = rollback_target(found, agent, layer, to)
    if isinstance(target, Problem):
        raise EpisodeError(target.render())
    current = active_artefact(found, agent, layer)
    assert current is not None
    log = store.read()
    promoted = [
        e.seq
        for e in log
        if isinstance(e.payload, ArtefactPromoted)
        and (e.payload.agent, e.payload.layer, e.payload.artefact) == (agent, layer, current)
    ]
    # Note 061: a rollback answers the open review of the promotion it undoes, if any.
    request = request_on(log, "promotion", str(promoted[-1])) if promoted else None
    store.append(
        RolledBack(
            agent=agent, layer=layer, undone=current, restored=target, reason=reason,
            request=request,
        ),
        actor,
        datetime.now(UTC),
    )  # fmt: skip
    raise_due(store, people_routing(settings))
    return current, target
