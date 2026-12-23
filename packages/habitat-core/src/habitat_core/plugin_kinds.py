"""Plugin protocol v2's kinds and manifests (design note 108 §1, ADR plugins). Pure.

A version 2 plugin carries a kind from a closed grammar and a typed manifest. The kind decides
which hooks the module may define, whether it may call tools through the broker, offer tools of
its own, or write; the manifest says which tools, how many writes, the cap on its state, and
which failure cluster it was written for. The hooks per kind live in `plugin_rules`, the
standard-library rule set the sandbox shares.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from . import plugin_rules
from .domain import Value

PluginKind = Literal[
    "argument_repair",
    "error_blocking",
    "prerequisite_guard",
    "result_shaping",
    "composite_tool",
    "compaction",
    "notes_memory",
    "plan_recitation",
    "reply_check",
    "write_verifier",
    "retrieval",
    "sub_agent",
]
KINDS: tuple[PluginKind, ...] = (
    "argument_repair",
    "error_blocking",
    "prerequisite_guard",
    "result_shaping",
    "composite_tool",
    "compaction",
    "notes_memory",
    "plan_recitation",
    "reply_check",
    "write_verifier",
    "retrieval",
    "sub_agent",
)
# Kinds whose hooks may call tools through the broker, and kinds that offer tools of their own.
CALLERS: frozenset[str] = frozenset({"composite_tool", "retrieval"})
PROVIDERS: frozenset[str] = frozenset({"composite_tool", "notes_memory", "retrieval"})
WRITERS: frozenset[str] = frozenset({"composite_tool"})
# Design note 108 §9: in the grammar, refused until the broker has a model capability.
RESERVED: frozenset[str] = frozenset({"sub_agent"})
STATE_LIMIT = 16_384
DESCRIPTION_LIMIT = 500
ToolName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


class ProvidedTool(Value):
    """A tool a plugin offers the agent: its name, what it does, its parameters (a JSON Schema
    object) and its effect."""

    name: ToolName
    description: Annotated[str, Field(min_length=1, max_length=DESCRIPTION_LIMIT)]
    parameters: dict[str, JsonValue]
    effect: Literal["read", "write"] = "read"


class ClusterRef(Value):
    """The failure cluster a candidate was written for (design note 109): its signature's id
    and the train episodes it was drawn from."""

    id: Annotated[str, Field(min_length=1)]
    episodes: tuple[str, ...] = Field(min_length=1)


class Predicts(Value):
    """What a candidate expects: the train episodes it fixes, the regressions it risks."""

    fixes: tuple[str, ...] = ()
    risks: str = ""


class Manifest(Value):
    kind: PluginKind
    tools: tuple[ToolName, ...] = ()
    provides: tuple[ProvidedTool, ...] = ()
    writes: int = Field(default=0, ge=0)
    state_bytes: int = Field(default=4_096, ge=0)
    cluster: ClusterRef | None = Field(default=None, exclude_if=lambda value: value is None)
    predicts: Predicts = Field(default_factory=Predicts)


def _repeated(names: Iterable[str]) -> list[str]:
    return sorted(name for name, n in Counter(names).items() if n > 1)


def manifest_problems(
    manifest: Manifest,
    hooks: Sequence[str],
    department_tools: frozenset[str] | None = None,
) -> tuple[str, ...]:
    """Why a version 2 plugin with these hooks breaks its kind's grammar (B108.1); empty when
    it does not. With the department's tools, a provided tool that shadows one is refused."""
    kind = manifest.kind
    allowed = plugin_rules.KIND_HOOKS.get(kind, ())
    provided = [t.name for t in manifest.provides]
    problems = [
        *((f"the kind {kind} is reserved: sub_agent needs a model capability (note 108 §9)",)
          if kind in RESERVED else ()),
        *(f"the kind {kind} may not define {h}" for h in hooks if h not in allowed),
        *((f"the kind {kind} calls no tools, so its manifest's tools must be empty",)
          if manifest.tools and kind not in CALLERS else ()),
        *((f"the kind {kind} offers no tools, so provides must be empty",)
          if manifest.provides and kind not in PROVIDERS else ()),
        *((f"the kind {kind} defines tools() and run(), so provides must name its tools",)
          if kind in PROVIDERS and "run" in hooks and not manifest.provides else ()),
        *((f"writes: the kind {kind} may not write",)
          if manifest.writes and kind not in WRITERS else ()),
        *((f"writes: at most one write per episode, not {manifest.writes}",)
          if manifest.writes > 1 else ()),
        *(("writes: a write needs a provided tool whose effect is write",)
          if manifest.writes and not any(t.effect == "write" for t in manifest.provides) else ()),
        *((f"state_bytes: at most {STATE_LIMIT}, not {manifest.state_bytes}",)
          if manifest.state_bytes > STATE_LIMIT else ()),
        *(f"provides names {name} twice" for name in _repeated(provided)),
        *(f"tools names {name} twice" for name in _repeated(manifest.tools)),
        *(
            f"provides {name}, which shadows a tool the department offers"
            for name in provided
            if department_tools is not None and name in department_tools
        ),
    ]  # fmt: skip
    return tuple(problems)


def provided_problems(manifest: Manifest, answered: object) -> tuple[str, ...]:
    """Why a plugin's `tools()` answer differs from its manifest's `provides` (B108.1)."""
    if not isinstance(answered, list):
        return ("tools() must answer a list of tools",)
    try:
        found = tuple(ProvidedTool.model_validate(t) for t in answered)  # pyright: ignore[reportUnknownVariableType]
    except ValueError as error:
        return (f"tools() answered a tool the protocol refuses: {error}",)
    if found != manifest.provides:
        return ("tools() must answer exactly the manifest's provides",)
    return ()
