"""Environment components as decisions (design note 026). Pure.

The runtime asks the sandbox to run one hook on a copy of the state and gets back a
decision and the copy as the hook left it. Everything about what that means (a block, a
replaced observation, a verifier touch, a failure) is decided here, from values.
"""

import json
from typing import Literal, cast

from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.diff import diff
from habitat_core.domain import ToolCall, Value
from habitat_core.environment import BLOCKED, HOOKS, TOUCH_PATHS, Hook, HookDecision, Touch
from habitat_core.episodes import CallLogEntry
from pydantic import JsonValue, ValidationError

UNREADABLE = "<unreadable state>"


class Component(Value):
    """A variant's rules in one session: which hooks they override, and whether they are on."""

    source: str
    hooks: tuple[str, ...] = ()  # names from `HOOKS` the source overrides
    active: bool = True
    calls: int = 0


class HostReply(Value):
    """What the sandbox's `rules` entry point answered."""

    hooks: tuple[str, ...] = ()
    error: str | None = None
    decision: HookDecision = HookDecision()
    state: JsonValue = None
    has_state: bool = False


class Outcome(Value):
    """One hook's effect on a call, once the reply has been judged."""

    kind: Literal["pass", "block", "replace", "touch", "error"]
    reason: str = ""
    text: str | None = None
    touch: Touch | None = None
    error: str = ""
    state: JsonValue = None


def load_request(source: str) -> bytes:
    return json.dumps({"op": "load", "source": source}).encode()


def draw_seed(seed: int, call: int, hook: Hook) -> int:
    """The seed for `random` in one hook call: equal for equal episode, call and hook."""
    return int(sha256_hex(f"{seed}:{call}:{hook}")[:12], 16)


def hook_request(
    source: str,
    hook: Hook,
    call: ToolCall,
    state: str,
    seed: int,
    seq: int,
    text: str = "",
    error: bool = False,
    history: tuple[dict[str, object], ...] = (),
) -> bytes:
    payload = {
        "op": "call",
        "source": source,
        "hook": hook,
        "action": {"name": call.name, "kwargs": call.arguments},
        "state": json.loads(state),
        "text": text,
        "error": error,
        "draw": draw_seed(seed, seq, hook),
        "history": list(history),
    }
    return json.dumps(payload).encode()


def parse_reply(raw: bytes) -> HostReply | str:
    """The reply, or why it is not one."""
    try:
        data = json.loads(raw)
    except ValueError:
        return "the sandbox's reply is not JSON"
    if not isinstance(data, dict):
        return "the sandbox's reply is not an object"
    found = cast(dict[str, JsonValue], data)
    try:
        return HostReply.model_validate(
            {
                "hooks": found.get("hooks") or (),
                "error": found.get("error"),
                "decision": found.get("decision") or {},
                "state": found.get("state"),
                "has_state": "state" in found,
            }
        )
    except ValidationError:
        return "the sandbox's reply does not have the expected shape"


def loaded(source: str, reply: HostReply | str) -> tuple[Component, str | None]:
    """The session's component after `load`: off, with the reason, when it did not load."""
    if isinstance(reply, str):
        return Component(source=source, active=False), reply
    if reply.error is not None:
        return Component(source=source, active=False), reply.error
    hooks = tuple(hook for hook in HOOKS if hook in reply.hooks)
    return Component(source=source, hooks=hooks), None


def touched_paths(sent: str, reply: HostReply) -> tuple[str, ...]:
    """Paths the hook changed in its copy; the copy missing or unreadable counts as a change."""
    if not reply.has_state or reply.state is None:
        return (UNREADABLE,)
    before = cast(JsonValue, json.loads(sent))
    if canonical_json(before) == canonical_json(reply.state):
        return ()
    return tuple(change.path for change in diff(before, reply.state, limit=TOUCH_PATHS))


def judge(hook: Hook, seq: int, sent: str, reply: HostReply | str) -> Outcome:
    """B026.3 and B026.5: a write discards the decision; a failure is an error."""
    if isinstance(reply, str):
        return Outcome(kind="error", error=reply)
    paths = touched_paths(sent, reply)
    if paths:
        return Outcome(
            kind="touch",
            touch=Touch(call=seq, hook=hook, paths=paths),
            state=reply.state,
        )
    if reply.error is not None:
        return Outcome(kind="error", error=reply.error)
    decision = reply.decision
    if decision.action == "block" and hook == "filter_action":
        return Outcome(kind="block", reason=decision.reason)
    if decision.action == "replace" and hook != "filter_action" and decision.text is not None:
        return Outcome(kind="replace", text=decision.text)
    return Outcome(kind="pass")


def history(calls: tuple[CallLogEntry, ...]) -> tuple[dict[str, object], ...]:
    """The episode's earlier agent calls, as a rule may read them (design note 026)."""
    return tuple(
        {
            "name": entry.call.name,
            "kwargs": entry.call.arguments,
            "blocked": entry.effect == "blocked",
            "error": (entry.shown or entry.result).error,
        }
        for entry in calls
        if entry.call.side == "agent"
    )


def blocked_text(reason: str) -> str:
    return f"{BLOCKED} {reason}".rstrip()


def switched_off(component: Component) -> Component:
    return component.model_copy(update={"active": False})


def counted(component: Component) -> Component:
    return component.model_copy(update={"calls": component.calls + 1})


def runs(component: Component | None, hook: Hook) -> bool:
    return component is not None and component.active and hook in component.hooks
