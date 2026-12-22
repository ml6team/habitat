"""The broker: the boundary between a plugin's code and the tools (design note 108 §3). Pure.

Every call a plugin asks the broker for passes five checks, failing closed: the candidate (the
plugin artefact the episode's sandbox session was opened with), the allow-list (the manifest's
tools that the episode offers), the arguments against the tool's schema, closed, policy
predicates (never a handoff tool; a write needs an earlier successful read), and budgets (per
hook call, per episode, writes). Every decision becomes an audit entry chained to the last,
written by the rollout, outside the sandbox.
"""

from collections.abc import Mapping, Sequence
from typing import Literal, cast

from pydantic import Field, JsonValue

from .canonical import canonical_json, sha256_hex
from .domain import ToolSpec, Value
from .plugin_kinds import Manifest

PER_HOOK_CALL = 8
PER_EPISODE = 40
RESULT_LIMIT = 16_384
AUDIT_START = "sha256:" + "0" * 64
# Tools no plugin may call: a handoff changes who owns the case (research 02 §5.2).
HANDOFF_MARKERS = ("transfer_to_human", "handoff", "escalate")


class BrokerRequest(Value):
    """What a plugin asked for: which plugin (by artefact id), the tool and its arguments."""

    plugin: str
    tool: str
    arguments: dict[str, JsonValue]


class BrokerUse(Value):
    """What the episode's broker has allowed so far: calls in this hook call, calls in the
    episode, writes in the episode, and whether a read call succeeded earlier."""

    in_hook: int = Field(default=0, ge=0)
    in_episode: int = Field(default=0, ge=0)
    writes: int = Field(default=0, ge=0)
    read_succeeded: bool = False


class Allowed(Value):
    outcome: Literal["allowed"] = "allowed"
    write: bool


class Refused(Value):
    outcome: Literal["refused"] = "refused"
    check: Literal["candidate", "allow-list", "arguments", "policy", "budget"]
    reason: str


Decision = Allowed | Refused


def is_handoff(tool: str) -> bool:
    return any(marker in tool for marker in HANDOFF_MARKERS)


def _is_type(value: object, name: str) -> bool:
    match name:
        case "string":
            return isinstance(value, str)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "number":
            return isinstance(value, int | float) and not isinstance(value, bool)
        case "boolean":
            return isinstance(value, bool)
        case "array":
            return isinstance(value, list)
        case "object":
            return isinstance(value, dict)
        case "null":
            return value is None
        case _:
            return True


def _type_ok(value: object, expected: JsonValue) -> bool:
    names = (
        [str(n) for n in cast("list[JsonValue]", expected)]
        if isinstance(expected, list)
        else [str(expected)]
    )
    return any(_is_type(value, n) for n in names)


def argument_problems(
    schema: Mapping[str, JsonValue], arguments: Mapping[str, JsonValue]
) -> tuple[str, ...]:
    """Why arguments break a tool's parameter schema, read closed: an argument the schema does
    not name, a required one missing, a value of the wrong type or outside its enum. A small
    subset of JSON Schema, enough for tool parameters."""
    properties = schema.get("properties")
    named = cast("dict[str, JsonValue]", properties) if isinstance(properties, dict) else {}
    required = schema.get("required")
    needed = (
        [str(r) for r in cast("list[JsonValue]", required)] if isinstance(required, list) else []
    )
    unnamed = [name for name in sorted(arguments) if name not in named]
    problems = [
        *(f"the argument {name} is not in the tool's schema" for name in unnamed),
        *(f"the argument {name} is required" for name in needed if name not in arguments),
    ]
    for name, value in sorted(arguments.items()):
        spec = named.get(name)
        if not isinstance(spec, dict):
            continue
        spec = cast("dict[str, JsonValue]", spec)
        if "type" in spec and not _type_ok(value, spec["type"]):
            problems.append(f"the argument {name} is not of the type {spec['type']}")
        enum = spec.get("enum")
        if isinstance(enum, list) and value not in enum:
            problems.append(f"the argument {name} is not one of its values")
    return tuple(problems)


def broker_check(
    request: BrokerRequest,
    *,
    session_plugins: frozenset[str],
    manifest: Manifest,
    offered: Mapping[str, ToolSpec],
    use: BrokerUse,
) -> Decision:
    """The five checks, in order, the first failure deciding (B108.3)."""
    if request.plugin not in session_plugins:
        return Refused(
            check="candidate", reason="the plugin is not one the session was opened with"
        )
    if request.tool not in manifest.tools or request.tool not in offered:
        return Refused(
            check="allow-list",
            reason=f"{request.tool} is not on the allow-list: the manifest's tools the episode "
            "offers",
        )
    spec = offered[request.tool]
    problems = argument_problems(spec.parameters, request.arguments)
    if problems:
        return Refused(check="arguments", reason="; ".join(problems))
    write = spec.kind == "write"
    if is_handoff(request.tool):
        return Refused(check="policy", reason=f"{request.tool} is a handoff tool, never a plugin's")
    if write and not use.read_succeeded:
        return Refused(
            check="policy", reason="a write needs an earlier successful read in the episode"
        )
    if use.in_hook >= PER_HOOK_CALL:
        return Refused(check="budget", reason=f"at most {PER_HOOK_CALL} calls per hook call")
    if use.in_episode >= PER_EPISODE:
        return Refused(check="budget", reason=f"at most {PER_EPISODE} calls per episode")
    if write and use.writes >= manifest.writes:
        return Refused(check="budget", reason=f"at most {manifest.writes} writes per episode")
    return Allowed(write=write)


def used(use: BrokerUse, decision: Decision, *, succeeded: bool) -> BrokerUse:
    """The broker's use after a decision and, when allowed, the call's result."""
    if isinstance(decision, Refused):
        return use
    return use.model_copy(
        update={
            "in_hook": use.in_hook + 1,
            "in_episode": use.in_episode + 1,
            "writes": use.writes + decision.write,
            "read_succeeded": use.read_succeeded or (succeeded and not decision.write),
        }
    )


def capped(content: str) -> str:
    """A result's text as a plugin reads it: at most `RESULT_LIMIT` characters."""
    return content if len(content) <= RESULT_LIMIT else content[:RESULT_LIMIT] + " [...]"


class AuditEntry(Value):
    """One broker decision, written outside the sandbox and chained to the entry before it."""

    plugin: str
    tool: str
    arguments: str
    outcome: Literal["allowed", "refused"]
    reason: str = ""
    result: str = ""
    previous: str
    digest: str


def _digest(fields: Mapping[str, object]) -> str:
    return "sha256:" + sha256_hex(canonical_json(dict(fields)))


def audit_entry(
    previous: str, request: BrokerRequest, decision: Decision, result: str | None = None
) -> AuditEntry:
    fields: dict[str, object] = {
        "plugin": request.plugin,
        "tool": request.tool,
        "arguments": "sha256:" + sha256_hex(canonical_json(request.arguments)),
        "outcome": decision.outcome,
        "reason": decision.reason if isinstance(decision, Refused) else "",
        "result": "sha256:" + sha256_hex(result) if result is not None else "",
        "previous": previous,
    }
    return AuditEntry.model_validate({**fields, "digest": _digest(fields)})


def audit_problems(entries: Sequence[AuditEntry]) -> tuple[str, ...]:
    """Why an audit's chain does not verify; empty when every entry chains to the last."""
    problems: list[str] = []
    previous = AUDIT_START
    for n, entry in enumerate(entries):
        fields = entry.model_dump(exclude={"digest"})
        if entry.previous != previous:
            problems.append(f"entry {n} does not chain to the entry before it")
        if entry.digest != _digest(fields):
            problems.append(f"entry {n}'s digest does not match its content")
        previous = entry.digest
    return tuple(problems)
