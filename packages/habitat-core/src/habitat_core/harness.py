"""Harness profiles: the artefacts the harness layer changes (design note 041). Pure.

A profile holds the settings the rollout interprets for one agent: where the context's
instructions sit, the loop's limits, a closed catalogue of middlewares, tool notes (recorded
profiles only: ADR information-rule moved tool text to the context), hidden tools, the verifier
sub-agent, banking's retrieval variant, and how many playbook items and exemplars an episode
receives. Its id is a content address over the owning agent, the harness and the settings, as a
context's is (note 020).
"""

import json
from typing import Annotated, Literal, get_args

from pydantic import Field, JsonValue, ValidationError, field_validator

from .artefacts import artifact_id
from .canonical import canonical_json
from .domain import Value
from .problems import Problem

HARNESS_KIND = "harness"
TOOL_NOTE_LIMIT = 300

InstructionsAt = Literal["system", "last_turn", "both"]
MiddlewareName = Literal[
    "argument_repair",
    "end_checklist",
    "follow_plan",
    "lookup_first",
    "loop_guard",
    "retry_before_reply",
]
SubAgent = Literal["planner", "verifier"]
# Banking retrieval variants τ runs offline: no embedding key, no host shell (spike 02).
Retrieval = Literal["bm25", "bm25_grep", "full_kb", "grep_only", "no_knowledge"]

# One plain sentence each about the failure it fixes: what the harness learner reads (note 042).
MIDDLEWARE: dict[MiddlewareName, str] = {
    "argument_repair": (
        "Fixes tool calls whose arguments were written as a schema, such as "
        '{"type": "string", "value": X}, by sending the value itself, and never invents one.'
    ),
    "end_checklist": (
        "Fixes closing the conversation with a policy step left undone, by holding back the "
        "first closing reply once with a note to re-read the policy's steps."
    ),
    "follow_plan": (
        "Fixes stopping halfway through a request, such as finding the member and then asking "
        "for a loan id instead of looking it up, by holding back a reply once per planned step "
        "until the planner's next planned tool has been called."
    ),
    "lookup_first": (
        "Fixes asking the customer for what they already said instead of looking it up, by "
        "holding back replies, at most three times, while no tool has been called, with a note "
        "naming the lookup tools to call now."
    ),
    "loop_guard": (
        "Fixes an agent stuck repeating the same call, by ending the episode after "
        "repeat_limit identical calls in a row; off, repeated calls run until max_steps."
    ),
    "retry_before_reply": (
        "Fixes giving up after a tool error, by holding back the next reply once with a "
        "reminder to correct the call and try again."
    ),
}
SUB_AGENTS: dict[SubAgent, str] = {
    "planner": (
        "Fixes replying before working out which lookups and writes a request needs, by having "
        "the agent's own model list the tool calls it will make, in order, after the "
        "customer's first message, shown to the agent as a note."
    ),
    "verifier": (
        "Fixes writes the policy does not allow, by having the agent's own model review each "
        "proposed write before it runs and veto it with a reason the agent sees; a review it "
        "cannot read vetoes the write too."
    ),
}
RETRIEVALS: tuple[Retrieval, ...] = get_args(Retrieval)

ToolNote = Annotated[str, Field(min_length=1, max_length=TOOL_NOTE_LIMIT)]
# Design note 051: a plugin's name, and the artefact id a profile names it by.
PluginName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
ArtefactId = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]


def _no_plugins(value: object) -> bool:
    """Omitted when empty, so every profile from before Phase 8 keeps its id (B051.11)."""
    return not value


# Design note 107 §2 (ADR information-rule): how many playbook items and exemplars an episode
# receives is harness. Each is omitted at its default, so every profile recorded before keeps
# its id.
DEFAULT_PLAYBOOK_K = 3
DEFAULT_EXEMPLAR_K = 2


class HarnessSettings(Value):
    """What a profile sets; the defaults are the rollout's behaviour before Phase 5."""

    instructions_at: InstructionsAt = "system"
    max_steps: int = Field(default=40, ge=1, le=100)
    repeat_limit: int = Field(default=3, ge=2, le=10)
    result_limit: int = Field(default=4000, ge=200, le=20000)
    middleware: tuple[MiddlewareName, ...] = ("loop_guard",)
    tool_notes: dict[str, ToolNote] = Field(default_factory=dict[str, ToolNote])
    hidden_tools: tuple[str, ...] = ()
    sub_agents: tuple[SubAgent, ...] = ()
    retrieval: Retrieval | None = None
    # Design note 051: plugins by name, each an approved plugin artefact (note 053).
    plugins: dict[PluginName, ArtefactId] = Field(
        default_factory=dict[PluginName, ArtefactId], exclude_if=_no_plugins
    )
    playbook_k: int = Field(
        default=DEFAULT_PLAYBOOK_K, ge=0, le=5, exclude_if=lambda v: v == DEFAULT_PLAYBOOK_K
    )
    exemplar_k: int = Field(
        default=DEFAULT_EXEMPLAR_K, ge=0, le=4, exclude_if=lambda v: v == DEFAULT_EXEMPLAR_K
    )

    @field_validator("middleware", "hidden_tools", "sub_agents", mode="after")
    @classmethod
    def _as_set(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        # Sets in canonical order, so the same behaviour has one content address.
        return tuple(sorted(set(value)))


class HarnessProfile(Value):
    agent: str
    harness: str
    settings: HarnessSettings = Field(default_factory=HarnessSettings)


SETTINGS_FIELDS: tuple[str, ...] = tuple(HarnessSettings.model_fields)


def profile_content(profile: HarnessProfile) -> str:
    return canonical_json(profile.model_dump(mode="json"))


def profile_id(profile: HarnessProfile) -> str:
    return artifact_id(HARNESS_KIND, 0, profile_content(profile))


def settings_schema() -> dict[str, JsonValue]:
    """The settings' JSON Schema: what the harness learner reads (note 042)."""
    return HarnessSettings.model_json_schema()


def settings_text(settings: HarnessSettings) -> str:
    """The settings as a person or a reflection model reads them: indented, keys sorted."""
    return json.dumps(settings.model_dump(mode="json"), indent=2, sort_keys=True)


def parse_settings(text: str) -> HarnessSettings | Problem:
    """Settings from JSON text, or why the text is not valid settings."""
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError as error:
        return Problem(code="not_json", message=f"not JSON: {error.msg} at line {error.lineno}")
    try:
        return HarnessSettings.model_validate(data)
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(p) for p in item['loc']) or 'settings'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
        return Problem(code="invalid_settings", message=f"invalid settings: {details}")


def changed_fields(candidate: HarnessSettings, incumbent: HarnessSettings) -> tuple[str, ...]:
    """The settings a candidate changes, in declaration order."""
    return tuple(
        name for name in SETTINGS_FIELDS if getattr(candidate, name) != getattr(incumbent, name)
    )


def ownership_problems(profile: HarnessProfile, agent: str, harness: str) -> tuple[str, ...]:
    """Why a profile may not run as this agent on this harness; empty when it may."""
    return (
        *(
            (f"the profile belongs to {profile.agent!r}, not {agent!r}",)
            if profile.agent != agent
            else ()
        ),
        *(
            (f"the profile is for the harness {profile.harness!r}, not {harness!r}",)
            if profile.harness != harness
            else ()
        ),
    )
