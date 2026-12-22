"""Artefacts in the run's registry: seeds, registrations, proposals (notes 020 and 040). Pure."""

from habitat_core.context import AgentContext, context_id, module_problems, ownership_problems
from habitat_core.events import (
    SEED_REASON,
    ArtefactPromoted,
    ArtefactRegistered,
    CandidateProposed,
    Layer,
    Log,
)
from habitat_core.harness import HARNESS_KIND, HarnessProfile, HarnessSettings, profile_id
from habitat_core.harness import ownership_problems as profile_ownership_problems
from habitat_core.improvers import (
    IMPROVER_CONFIG_KIND,
    ImproverConfig,
    config_level,
    improver_config_id,
)
from habitat_core.plugins import PLUGIN_KIND, Plugin, plugin_id
from habitat_core.problems import Problem
from habitat_core.workspace import AgentManifest


def registered(log: Log) -> frozenset[str]:
    return frozenset(
        e.payload.artefact_id for e in log if isinstance(e.payload, ArtefactRegistered)
    )


def seed_context(agent: AgentManifest, defaults: dict[str, str]) -> AgentContext | Problem:
    """The harness's default instructions, owned by this agent (B020.9)."""
    missing = sorted(set(agent.modules) - set(defaults))
    if missing:
        return Problem(
            code="no_default_instructions",
            message=f"the harness {agent.harness!r} has no instructions for {', '.join(missing)}",
        )
    return AgentContext(
        agent=agent.id,
        harness=agent.harness,
        instructions={m: defaults[m] for m in agent.modules},
    )


def artefact_registration(
    log: Log, artefact: str, kind: str, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering an artefact, or None when the log already holds it."""
    if artefact in registered(log):
        return None
    return ArtefactRegistered(artefact_id=artefact, kind=kind, level=0, parents=parents)


def registration(
    log: Log, context: AgentContext, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering this context, or None when the log already holds it."""
    return artefact_registration(log, context_id(context), "context", parents)


def profile_registration(
    log: Log, profile: HarnessProfile, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering this harness profile, or None when the log holds it (note 040)."""
    return artefact_registration(log, profile_id(profile), HARNESS_KIND, parents)


def plugin_registration(
    log: Log, plugin: Plugin, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering this plugin, or None when the log holds it (note 051)."""
    return artefact_registration(log, plugin_id(plugin), PLUGIN_KIND, parents)


def config_registration(
    log: Log, config: ImproverConfig, parents: tuple[str, ...] = ()
) -> ArtefactRegistered | None:
    """The event registering an improver config at its level, or None when the log holds it
    (note 048)."""
    found = improver_config_id(config)
    if found in registered(log):
        return None
    return ArtefactRegistered(
        artefact_id=found,
        kind=IMPROVER_CONFIG_KIND,
        level=config_level(config.kind),
        parents=parents,
    )


def config_proposal(
    candidate: ImproverConfig,
    parent: str,
    improver: str,
    round_id: str,
    producer: str | None = None,
) -> CandidateProposed:
    """An improver config proposed on the improver layer, the kind in the agent field."""
    return CandidateProposed(
        agent=candidate.kind,
        layer="improver",
        candidate=improver_config_id(candidate),
        parent=parent,
        improver=improver,
        round=round_id,
        improver_config=producer,
    )


def seed_promotion_of(agent: str, layer: Layer, artefact: str) -> ArtefactPromoted:
    """A layer's seed going live: the only promotion without a gate (notes 020 and 040)."""
    return ArtefactPromoted(
        agent=agent, layer=layer, artefact=artefact, previous=None, gate=None, reason=SEED_REASON
    )


def seed_promotion(agent: str, context: AgentContext) -> ArtefactPromoted:
    return seed_promotion_of(agent, "context", context_id(context))


def seed_harness(agent: AgentManifest, defaults: HarnessSettings) -> HarnessProfile:
    """The harness's default profile, owned by this agent (B040.6)."""
    return HarnessProfile(agent=agent.id, harness=agent.harness, settings=defaults)


def profile_fit_problems(profile: HarnessProfile, agent: AgentManifest) -> tuple[str, ...]:
    """Why a profile may not run as this agent; empty when it may (B040.4)."""
    return profile_ownership_problems(profile, agent.id, agent.harness)


def harness_proposal(
    agent: AgentManifest,
    candidate: HarnessProfile,
    parent: str,
    improver: str,
    round_id: str,
    improver_config: str | None = None,
) -> CandidateProposed | Problem:
    misfit = profile_fit_problems(candidate, agent)
    if misfit:
        return Problem(code="profile_misfit", message="; ".join(misfit))
    return CandidateProposed(
        agent=agent.id,
        layer="harness",
        candidate=profile_id(candidate),
        parent=parent,
        improver=improver,
        round=round_id,
        improver_config=improver_config,
    )


def fit_problems(context: AgentContext, agent: AgentManifest) -> tuple[str, ...]:
    """Why a context may not run as this agent; empty when it may (B020.5, B020.6)."""
    return (
        *ownership_problems(context, agent.id, agent.harness),
        *module_problems(context, agent.modules),
    )


def proposal(
    agent: AgentManifest,
    candidate: AgentContext,
    parent: str,
    improver: str,
    round_id: str,
    improver_config: str | None = None,
) -> CandidateProposed | Problem:
    misfit = fit_problems(candidate, agent)
    if misfit:
        return Problem(code="context_misfit", message="; ".join(misfit))
    return CandidateProposed(
        agent=agent.id,
        layer="context",
        candidate=context_id(candidate),
        parent=parent,
        improver=improver,
        round=round_id,
        improver_config=improver_config,
    )
