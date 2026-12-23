"""The envelope: what each layer may change, as a constitution file (design note 040). Pure.

`constitution/envelope.yaml`, human-owned. Per layer: what a candidate may differ in from
the incumbent, the invariants its type cannot break at all, limits on changes, and whether
its gate is strict (a person always decides). The gate checks a candidate against it before
any episode runs; `habitat validate` checks the file.
"""

from collections.abc import Mapping
from typing import Literal

from pydantic import Field

from .context import AgentContext, ownership_problems
from .domain import Value
from .harness import HarnessProfile, HarnessSettings, Retrieval, changed_fields
from .harness import ownership_problems as profile_ownership_problems
from .improver_kinds import ImproverKind
from .improvers import ImproverConfig, round_episodes
from .improvers import changed_fields as changed_config_fields
from .plugins import Standing, plugin_clearance_problems
from .roles import resolve
from .workspace import ModelsManifest

ENVELOPE_FILE = "envelope.yaml"
GateKind = Literal["standard", "strict"]
# Note 121 removed the owned model's layer, and its section of the file with it.
EnvelopeLayer = Literal["context", "harness", "environment"]
# Design note 107: context v2's sections are fields a workspace's envelope may let change.
ContextField = Literal["instructions", "lessons", "digests", "playbook", "exemplars", "tool_guides"]
CONTEXT_FIELDS: tuple[ContextField, ...] = (
    "instructions",
    "lessons",
    "digests",
    "playbook",
    "exemplars",
    "tool_guides",
)
HarnessField = Literal[
    "instructions_at",
    "max_steps",
    "repeat_limit",
    "result_limit",
    "middleware",
    "tool_notes",
    "hidden_tools",
    "sub_agents",
    "retrieval",
    "plugins",
    "playbook_k",
    "exemplar_k",
]
HARNESS_FIELDS: tuple[HarnessField, ...] = (
    "instructions_at",
    "max_steps",
    "repeat_limit",
    "result_limit",
    "middleware",
    "tool_notes",
    "hidden_tools",
    "sub_agents",
    "retrieval",
    "plugins",
    "playbook_k",
    "exemplar_k",
)
# ADR information-rule: tool text is context. A recorded profile's notes load and apply; no harness
# candidate changes them, whatever a workspace's envelope lists.
TOOL_NOTES_ARE_CONTEXT = (
    "tool notes are context: a harness candidate may not change tool_notes; write a "
    "tool guide in the context instead"
)


class ContextEnvelope(Value):
    per: Literal["agent"] = "agent"
    may_change: tuple[ContextField, ...] = CONTEXT_FIELDS
    gate: GateKind = "standard"


class HarnessLimits(Value):
    # A changed step limit may not exceed this; keeping the incumbent's is not a change.
    max_steps: int = Field(default=30, ge=1, le=100)
    # Design note 065: the share of the agent's context window a retrieval variant's policy
    # may fill; the rest holds the role card, instructions, tools and the conversation.
    policy_share: float = Field(default=0.5, gt=0, le=1)


class HarnessEnvelope(Value):
    per: Literal["agent"] = "agent"
    may_change: tuple[HarnessField, ...] = HARNESS_FIELDS
    # Invariants a profile cannot express at all: listed so a person can read them.
    may_not: tuple[Literal["add_tools", "widen_badges"], ...] = ("add_tools", "widen_badges")
    limits: HarnessLimits = Field(default_factory=HarnessLimits)
    gate: GateKind = "standard"


class EnvironmentEnvelope(Value):
    per: Literal["department"] = "department"
    may_change: tuple[Literal["setup", "rules", "customer_variants", "demand"], ...] = (
        "setup",
        "rules",
        "customer_variants",
        "demand",
    )
    may_not: tuple[Literal["verifier", "reward_basis", "sealed_tasks", "baselines"], ...] = (
        "verifier",
        "reward_basis",
        "sealed_tasks",
        "baselines",
    )
    gate: GateKind = "strict"


class ImproversEnvelope(Value):
    may_change: tuple[Literal["configs"], ...] = ("configs",)
    code: Literal["human_approval"] = "human_approval"


class EnvelopePolicy(Value):
    """`constitution/envelope.yaml`; absent, these defaults apply."""

    version: Literal[0]
    context: ContextEnvelope = Field(default_factory=ContextEnvelope)
    harness: HarnessEnvelope = Field(default_factory=HarnessEnvelope)
    environment: EnvironmentEnvelope = Field(default_factory=EnvironmentEnvelope)
    improvers: ImproversEnvelope = Field(default_factory=ImproversEnvelope)


def is_strict(policy: EnvelopePolicy, layer: EnvelopeLayer) -> bool:
    """Whether a person always decides on this layer's candidates (D4)."""
    sections = {
        "context": policy.context.gate,
        "harness": policy.harness.gate,
        "environment": policy.environment.gate,
    }
    return sections[layer] == "strict"


def context_envelope_problems(
    candidate: AgentContext, incumbent: AgentContext, policy: EnvelopePolicy
) -> tuple[str, ...]:
    """Why a context candidate is outside the envelope; empty when it is inside."""
    allowed = set(policy.context.may_change)
    changed = tuple(
        name for name in CONTEXT_FIELDS if getattr(candidate, name) != getattr(incumbent, name)
    )
    return (
        *ownership_problems(candidate, incumbent.agent, incumbent.harness),
        *(
            f"the envelope does not let the context change its {name}"
            for name in changed
            if name not in allowed
        ),
    )


def harness_envelope_problems(
    candidate: HarnessProfile,
    incumbent: HarnessProfile,
    policy: EnvelopePolicy,
    standings: Mapping[str, Standing] | None = None,
    *,
    quarantined: bool = False,
    sessions: "SessionOffers | None" = None,
) -> tuple[str, ...]:
    """Why a harness candidate is outside the envelope; empty when it is inside. A plugin the
    candidate adds must be approved by a person (`improvers.code: human_approval`), or, in a
    quarantined round, have passed its suite (note 053); without standings, any added plugin
    is refused. With the agent's `sessions`, its tool names and retrieval are checked against
    what they offer (note 065); without them, they are not."""
    allowed = set(policy.harness.may_change)
    changed = changed_fields(candidate.settings, incumbent.settings)
    cap = policy.harness.limits.max_steps
    steps = candidate.settings.max_steps
    return (
        *profile_ownership_problems(candidate, incumbent.agent, incumbent.harness),
        *((TOOL_NOTES_ARE_CONTEXT,) if "tool_notes" in changed else ()),
        *(
            f"the envelope does not let the harness change {name}"
            for name in changed
            if name not in allowed and name != "tool_notes"
        ),
        *(
            (f"max_steps {steps} is above the envelope's cap of {cap} for a changed step limit",)
            if "max_steps" in changed and steps > cap
            else ()
        ),
        *plugin_clearance_problems(
            candidate.settings.plugins,
            incumbent.settings.plugins,
            standings or {},
            quarantined=quarantined,
        ),
        *(
            session_problems(candidate.settings, sessions, policy.harness.limits.policy_share)
            if sessions is not None
            else ()
        ),
    )


def improver_envelope_problems(
    candidate: ImproverConfig,
    incumbent: ImproverConfig,
    policy: EnvelopePolicy,
    caps: Mapping[ImproverKind, int],
) -> tuple[str, ...]:
    """Why an improver config candidate is outside the envelope; empty when it is inside
    (note 048): the same kind, configs allowed to change, and a round budget the config sets
    within the constitution's cap (`budgets.yaml`, `rounds`)."""
    if candidate.kind != incumbent.kind:
        return (f"the candidate is of kind {candidate.kind}, not {incumbent.kind}",)
    changed = changed_config_fields(candidate, incumbent)
    episodes = round_episodes(candidate)
    cap = caps.get(candidate.kind)
    return (
        *(
            ("the envelope does not let improver configs change (improvers.may_change)",)
            if changed and "configs" not in policy.improvers.may_change
            else ()
        ),
        *(
            (
                f"a {candidate.kind} round of {episodes} episodes is above the cap of {cap} "
                "in budgets.yaml",
            )
            if episodes is not None and cap is not None and episodes > cap
            else ()
        ),
    )


# --- What the agent's sessions offer (design note 065) ---------------------------------------

# An assumption, to replace with a tokenizer's count where one is at hand: English policy text
# runs at about four characters a token.
CHARS_PER_TOKEN = 4


class DepartmentOffer(Value):
    """What a session of one department offers the agent under one retrieval choice: the
    agent-side tool names and the length of the policy text it puts in the prompt.
    `retrieval` is the variant applied; none is the department's own setup."""

    department: str
    retrieval: Retrieval | None = None
    tools: tuple[str, ...]
    policy_chars: int = Field(ge=0)


class SessionOffers(Value):
    """What the agent's sessions offer, per department and retrieval choice, and the context
    window of the agent's resolve model in tokens (none when its route declares none)."""

    offers: tuple[DepartmentOffer, ...]
    context_window: int | None = Field(default=None, ge=1)


def needs_sessions(settings: HarnessSettings) -> bool:
    """Whether checking these settings needs the sessions' offers: they name tools or choose
    a retrieval variant."""
    return bool(settings.hidden_tools or settings.tool_notes or settings.retrieval is not None)


def applied_offers(
    sessions: SessionOffers, retrieval: Retrieval | None
) -> tuple[DepartmentOffer, ...]:
    """Per department, the offer under `retrieval` where its pack applies the variant, else
    the department's own (note 041: a department without the variant ignores the choice)."""
    departments = tuple(dict.fromkeys(o.department for o in sessions.offers))
    by_choice = {(o.department, o.retrieval): o for o in sessions.offers}
    return tuple(
        found
        for department in departments
        if (found := by_choice.get((department, retrieval)) or by_choice.get((department, None)))
        is not None
    )


def offered_tools(sessions: SessionOffers, retrieval: Retrieval | None) -> tuple[str, ...]:
    """The tool names the agent's sessions offer under a retrieval choice, sorted."""
    return tuple(sorted({t for o in applied_offers(sessions, retrieval) for t in o.tools}))


def retrieval_bound(window: int, share: float) -> int:
    """The most policy characters a retrieval variant may put in the prompt."""
    return int(window * CHARS_PER_TOKEN * share)


def context_window(models: ModelsManifest, profile: str, role: str) -> int | None:
    """The context window the route of `role` declares in `profile`, if any."""
    routes = models.profiles.get(profile)
    if routes is None:
        return None
    pattern = resolve(role, tuple(routes))
    return routes[pattern].context_window if pattern is not None else None


def session_problems(
    settings: HarnessSettings, sessions: SessionOffers, share: float
) -> tuple[str, ...]:
    """Why settings ask for what the agent's sessions do not offer (note 065): tool names no
    session offers under the settings' retrieval choice, and a variant whose policy does not
    fit the share of the context window the envelope allows. Empty when they do."""
    chosen = settings.retrieval
    known = set(offered_tools(sessions, chosen))
    under = f" with the retrieval {chosen}" if chosen is not None else ""
    offered = ", ".join(sorted(known)) or "none"
    unknown = (
        ("hidden_tools", sorted(set(settings.hidden_tools) - known)),
        ("tool_notes", sorted(set(settings.tool_notes) - known)),
    )
    named = tuple(
        f"{field} names {', '.join(names)}, which no session of this agent offers{under}; "
        f"its sessions offer {offered}"
        for field, names in unknown
        if names
    )
    if chosen is None:
        return named
    applied = tuple(o for o in sessions.offers if o.retrieval == chosen)
    if not applied:
        return named
    window = sessions.context_window
    if window is None:
        return (
            *named,
            f"retrieval {chosen} needs the context window of the agent's resolve model, and "
            "its route in models.yaml declares no context_window",
        )
    bound = retrieval_bound(window, share)
    return (
        *named,
        *(
            f"retrieval {chosen} puts a policy of {o.policy_chars:,} characters in "
            f"{o.department}'s prompt, more than the {bound:,} the envelope allows "
            f"({share:g} of a {window:,}-token context window at {CHARS_PER_TOKEN} characters "
            "a token)"
            for o in applied
            if o.policy_chars > bound
        ),
    )
