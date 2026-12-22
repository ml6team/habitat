"""Plugins in an episode, as pure functions (design notes 051 and 108).

Which plugins a request may carry for its profile, the payload one hook call sends to the
sandbox (the plugin, the hook and its inputs, nothing else), and what a hook's answer does to
the call or result, by the protocol's own rules (`habitat_core.plugin_rules`). The hooks run
in the sandbox runner, never here.

Version 2 (design note 108): the events each hook receives (the call, the result, the draft
reply, the turns resolve is about to read, a composite tool's arguments, each with the episode's
earlier calls), what an answer means once `answer_v2` has read it and the plugin's state with
it, the turns as an edit plan sees them and resolve's conversation after a plan, and the record
of a plugin's state at the end of the episode.
"""

from collections.abc import Iterable, Sequence
from typing import cast

from habitat_core import plugin_rules
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec, Turn, Value
from habitat_core.edits import (
    CLEARED,
    NOTE_LIMIT,
    Edit,
    Note,
    TurnView,
    apply_edits,
    edit_problems,
    parse_edits,
    pinned_turns,
)
from habitat_core.episodes import PluginState
from habitat_core.harness import HarnessSettings
from habitat_core.plugin_kinds import Manifest, ProvidedTool, provided_problems
from habitat_core.plugins import Plugin, plugin_id, short, source_problems
from pydantic import JsonValue

from habitat_rollout.core.loop import ProposedCall


def plugin_problems(settings: HarnessSettings, supplied: tuple[Plugin, ...]) -> tuple[str, ...]:
    """Why these plugin artefacts may not run for this profile (B051.6, B051.1): every plugin
    the profile names is carried, with the content of the id it names; nothing else is
    carried; and every carried plugin's source passes the rules."""
    found: list[str] = []
    names = [plugin.name for plugin in supplied]
    found.extend(
        f"the request carries two plugins named {name}"
        for name in sorted({n for n in names if names.count(n) > 1})
    )
    for name, artefact in sorted(settings.plugins.items()):
        carried = [plugin for plugin in supplied if plugin.name == name]
        if not carried:
            found.append(
                f"the profile names the plugin {name} ({short(artefact)}), "
                "but the request does not carry it"
            )
        elif plugin_id(carried[0]) != artefact:
            found.append(
                f"the plugin {name} the request carries does not match the id the profile "
                f"names ({short(artefact)})"
            )
    found.extend(
        f"the profile does not name the plugin {plugin.name}"
        for plugin in supplied
        if plugin.name not in settings.plugins
    )
    for plugin in supplied:
        found.extend(
            f"the plugin {plugin.name} is refused: {problem.render()}"
            for problem in source_problems(plugin)
        )
    return tuple(found)


def _base(plugin: Plugin, hook: str) -> dict[str, JsonValue]:
    return {
        "op": "call",
        "plugin": plugin.name,
        "source": plugin.source,
        "hooks": list(plugin.hooks),
        "hook": hook,
    }


def _call(call: ProposedCall) -> dict[str, JsonValue]:
    return {"name": call.name, "arguments": dict(call.arguments)}


def call_payload(plugin: Plugin, call: ProposedCall, tool: ToolSpec) -> dict[str, JsonValue]:
    """One `on_call` for the sandbox: the plugin, the call and the tool's spec, no more."""
    spec: dict[str, JsonValue] = {
        "name": tool.name,
        "description": tool.description,
        "parameters": dict(tool.parameters),
        "kind": tool.kind,
    }
    return {**_base(plugin, "on_call"), "call": _call(call), "tool": spec}


def result_payload(plugin: Plugin, call: ProposedCall, result: ToolResult) -> dict[str, JsonValue]:
    """One `on_result` for the sandbox: the plugin, the call and the tool's result."""
    shown: dict[str, JsonValue] = {"content": result.content, "error": result.error}
    return {**_base(plugin, "on_result"), "call": _call(call), "result": shown}


class Passed(Value):
    kind: str = "pass"


class Shaped(Value):
    call: ProposedCall


class Refused(Value):
    reason: str


class Rewritten(Value):
    content: str


class Noted(Value):
    note: str


class Fault(Value):
    reason: str


def applied_call(
    call: ProposedCall, answer: JsonValue, error: str | None
) -> Passed | Shaped | Refused | Fault:
    """What an `on_call` answer does to the call (B051.4, B051.9)."""
    if error:
        return Fault(reason=error)
    kind, value = plugin_rules.call_decision(_call(call), answer)
    if kind == "call" and isinstance(value, dict):
        # `call_decision` returns a JSON object only: text keys, JSON values.
        arguments = dict(cast("dict[str, JsonValue]", value))
        return Shaped(call=call.model_copy(update={"arguments": arguments}))
    if kind == "refuse":
        return Refused(reason=str(value))
    if kind == "error":
        return Fault(reason=str(value))
    return Passed()


def applied_result(
    result: ToolResult, answer: JsonValue, error: str | None
) -> Passed | Rewritten | Noted | Fault:
    """What an `on_result` answer does to the result the agent reads (B051.4, B051.10)."""
    if error:
        return Fault(reason=error)
    shown = {"content": result.content, "error": result.error}
    kind, value = plugin_rules.result_decision(shown, answer)
    if kind == "result":
        return Rewritten(content=str(value))
    if kind == "note":
        return Noted(note=str(value))
    if kind == "error":
        return Fault(reason=str(value))
    return Passed()


def refusal_note(plugin: str, tool: str, reason: str) -> str:
    return f"The plugin {plugin} stopped your call to {tool} before it ran: {reason}"


def plugin_note(plugin: str, note: str) -> str:
    return f"Note from the plugin {plugin}: {note}"


# --- Version 2 (design note 108) -----------------------------------------------------------------

# The earlier calls an event carries: the last 40, each result's text clipped at 500 characters.
HISTORY_LIMIT = 40
HISTORY_TEXT = 500
# A plugin's final state is recorded itself when its canonical JSON is at most 2 KiB (§2).
STATE_RECORDED = 2_048
State = dict[str, JsonValue]


def provided_specs(plugins: Iterable[Plugin], taken: Iterable[str] = ()) -> tuple[ToolSpec, ...]:
    """The tools version 2 plugins offer the agent, as the department's tools are offered: by
    their manifests' `provides`, which `tools()` must answer exactly, the plugins in name order
    as the episode asks them. A name already offered is left out: a provided tool never
    shadows another (§1)."""
    found: list[ToolSpec] = []
    names = set(taken)
    for plugin in sorted(plugins, key=lambda p: p.name):
        provides = plugin.manifest.provides if plugin.manifest is not None else ()
        for tool in provides:
            if tool.name not in names:
                names.add(tool.name)
                found.append(provided_spec(tool))
    return tuple(found)


def provided_spec(tool: ProvidedTool) -> ToolSpec:
    return ToolSpec(
        name=tool.name, description=tool.description, parameters=tool.parameters, kind=tool.effect
    )


def _clipped(text: str) -> str:
    return text if len(text) <= HISTORY_TEXT else text[:HISTORY_TEXT] + " [...]"


def history(turns: Sequence[Turn]) -> list[JsonValue]:
    """The agent's earlier calls and the results it read, oldest first, at most the last 40."""
    results = {t.call_id: t for t in turns if isinstance(t, ToolResult)}
    calls = [t for t in turns if isinstance(t, ToolCall) and t.side == "agent"]
    found: list[JsonValue] = []
    for call in calls[-HISTORY_LIMIT:]:
        result = results.get(call.id)
        found.append(
            {
                "name": call.name,
                "arguments": dict(call.arguments),
                "content": _clipped(result.content) if result is not None else "",
                "error": result.error if result is not None else False,
            }
        )
    return found


def tool_json(tool: ToolSpec) -> dict[str, JsonValue]:
    return {
        "name": tool.name,
        "description": tool.description,
        "parameters": dict(tool.parameters),
        "kind": tool.kind,
    }


def call_event(call: ProposedCall, tool: ToolSpec, turns: Sequence[Turn]) -> dict[str, JsonValue]:
    """`on_call`'s event: the call, the tool's spec, and the episode's earlier calls."""
    return {"call": _call(call), "tool": tool_json(tool), "history": history(turns)}


def result_event(call: ProposedCall, result: ToolResult) -> dict[str, JsonValue]:
    """`on_result`'s event: the call and the result the agent would read."""
    return {"call": _call(call), "result": {"content": result.content, "error": result.error}}


def reply_event(draft: str, turns: Sequence[Turn], rules: str) -> dict[str, JsonValue]:
    """`on_reply`'s event: the draft, the earlier calls, and the delivered digest's rules."""
    return {"draft": draft, "history": history(turns), "rules": rules}


def run_event(call: ProposedCall, turns: Sequence[Turn]) -> dict[str, JsonValue]:
    """`run`'s event: which provided tool the agent called, its arguments, the earlier calls."""
    return {"tool": call.name, "arguments": dict(call.arguments), "history": history(turns)}


def model_event(views: Sequence[TurnView]) -> dict[str, JsonValue]:
    """`before_model`'s event: the turns resolve is about to read."""
    return {"turns": [view.model_dump(mode="json") for view in views]}


def _view(index: int, turn: Turn) -> TurnView:
    match turn:
        case Message(role=role, content=content):
            return TurnView(index=index, kind="message", role=role, text=content)
        case ToolCall(side="customer", name=name):
            # Its result is not the agent's to read, so nothing pairs with it.
            return TurnView(index=index, kind="call", role="customer", text=name)
        case ToolCall(id=call_id, name=name, arguments=arguments):
            text = f"{name}({canonical_json(arguments)})"
            return TurnView(index=index, kind="call", role="agent", text=text, pair=call_id)
        case ToolResult(call_id=call_id, content=content):
            return TurnView(index=index, kind="result", role="tool", text=content, pair=call_id)


def turn_views(turns: Sequence[Turn]) -> tuple[TurnView, ...]:
    """The visible turns as a plan sees them (§4): a call and its result share the call's id,
    and every customer turn and the last four are marked pinned."""
    views = tuple(_view(index, turn) for index, turn in enumerate(turns))
    pinned = pinned_turns(views)
    return tuple(view.model_copy(update={"pinned": view.index in pinned}) for view in views)


def edited_turns(
    turns: Sequence[Turn], views: Sequence[TurnView], edited: Sequence[TurnView]
) -> tuple[Turn, ...]:
    """The turns resolve reads after a plan: each untouched view is its own turn, a cleared
    result keeps its call id and error flag with `[cleared]` as its text, and a summary or a
    note is a system note. With no edits, exactly `turns`."""
    originals = {view.index: (view, turn) for view, turn in zip(views, turns, strict=True)}
    found: list[Turn] = []
    for entry in edited:
        original = originals.get(entry.index)
        if original is not None and entry == original[0]:
            found.append(original[1])
        elif (
            original is not None
            and isinstance(original[1], ToolResult)
            and entry.kind == "result"
            and entry.text == CLEARED
        ):
            found.append(original[1].model_copy(update={"content": CLEARED}))
        else:
            found.append(Message(role="system", content=entry.text))
    return tuple(found)


class Ran(Value):
    """A composite tool's answer: what the agent reads as the tool's result."""

    content: str
    error: bool = False


class Planned(Value):
    """An edit plan that passed every check (§4)."""

    edits: tuple[Edit, ...]


class Offered(Value):
    """The tools a plugin's `tools()` offers the agent, equal to its manifest's `provides`."""

    tools: tuple[ProvidedTool, ...]


def _read(
    hook: str, answer: JsonValue, error: str | None, cap: int
) -> tuple[str, object, State | None]:
    """`answer_v2`'s reading of a hook's answer, or the sandbox's error as the plugin's."""
    if error:
        return "error", error, None
    kind, value, state = plugin_rules.answer_v2(hook, answer, cap)
    return kind, value, cast("State | None", state)


def v2_call(
    call: ProposedCall, answer: JsonValue, error: str | None, cap: int
) -> tuple[Passed | Shaped | Refused | Fault, State | None]:
    """What a version 2 `on_call` answer does to the call, and the plugin's next state (none
    when it keeps its state). On a fault both are discarded (B108.5)."""
    kind, value, state = _read("on_call", answer, error, cap)
    if kind == "error":
        return Fault(reason=str(value)), None
    if kind == "refuse":
        return Refused(reason=str(value)), state
    if kind == "call" and isinstance(value, dict):
        arguments = dict(cast("dict[str, JsonValue]", value))
        if arguments != call.arguments:
            return Shaped(call=call.model_copy(update={"arguments": arguments})), state
    return Passed(), state


def v2_result(
    result: ToolResult, answer: JsonValue, error: str | None, cap: int
) -> tuple[Passed | Rewritten | Noted | Fault, State | None]:
    """What a version 2 `on_result` answer does to the result the agent reads; its error flag
    is never the plugin's to change."""
    kind, value, state = _read("on_result", answer, error, cap)
    if kind == "error":
        return Fault(reason=str(value)), None
    if kind == "note":
        return Noted(note=str(value)), state
    if kind == "result" and value != result.content:
        return Rewritten(content=str(value)), state
    return Passed(), state


def v2_reply(
    answer: JsonValue, error: str | None, cap: int
) -> tuple[Passed | Noted | Fault, State | None]:
    """What an `on_reply` answer means: pass, or a note that holds the reply back once."""
    kind, value, state = _read("on_reply", answer, error, cap)
    if kind == "error":
        return Fault(reason=str(value)), None
    if kind == "note":
        return Noted(note=str(value)), state
    return Passed(), state


def v2_run(answer: JsonValue, error: str | None, cap: int) -> tuple[Ran | Fault, State | None]:
    """A composite tool's answer as the agent reads it; `run` must answer a result."""
    kind, value, state = _read("run", answer, error, cap)
    if kind == "error":
        return Fault(reason=str(value)), None
    if kind != "result" or not isinstance(value, dict):
        return Fault(reason="run answers a result: {content} or {content, error}"), None
    found = cast("dict[str, JsonValue]", value)
    return Ran(content=str(found["content"]), error=bool(found["error"])), state


def v2_plan(
    views: Sequence[TurnView],
    earlier: Sequence[Edit],
    answer: JsonValue,
    error: str | None,
    cap: int,
) -> tuple[Passed | Planned | Fault, State | None]:
    """What a `before_model` answer does to the turns resolve reads (B108.4): an edit plan
    validated as a whole, on its own and with the plans of the plugins asked before it; a plan
    that changes nothing passes. A refused plan is the plugin's fault."""
    kind, value, state = _read("before_model", answer, error, cap)
    if kind == "error":
        return Fault(reason=str(value)), None
    if kind != "edits":
        return Passed(), state
    edits = parse_edits(value)
    if isinstance(edits, str):
        return Fault(reason=edits), None
    notes = sum(len(edit.text) for edit in edits if isinstance(edit, Note))
    problems = (
        *edit_problems(views, edits),
        *(
            (f"the plan's notes add {notes} characters, over {NOTE_LIMIT} a step",)
            if notes > NOTE_LIMIT
            else ()
        ),
    )
    if not problems and earlier:
        problems = tuple(
            f"with an earlier plugin's plan, {problem}"
            for problem in edit_problems(views, (*earlier, *edits))
        )
    if problems:
        return Fault(reason="the edit plan is refused: " + "; ".join(problems)), None
    if apply_edits(views, (*earlier, *edits)) == apply_edits(views, earlier):
        return Passed(), state
    return Planned(edits=edits), state


def v2_tools(
    manifest: Manifest, answer: JsonValue, error: str | None, taken: frozenset[str]
) -> Offered | Fault:
    """A plugin's `tools()` answer, checked against its manifest's `provides` and the tools
    the episode already offers (B108.1)."""
    kind, value, _ = _read("tools", answer, error, manifest.state_bytes)
    if kind == "error":
        return Fault(reason=str(value))
    problems = provided_problems(manifest, value)
    if problems:
        return Fault(reason="; ".join(problems))
    shadows = sorted(tool.name for tool in manifest.provides if tool.name in taken)
    if shadows:
        return Fault(
            reason=f"provides {', '.join(shadows)}, which shadows a tool the episode offers"
        )
    return Offered(tools=manifest.provides)


def state_record(state: State, transitions: int) -> PluginState:
    """A plugin's state at the end of the episode (§2): how often it changed, the digest of
    the last, and the last itself when it is at most 2 KiB."""
    text = canonical_json(state)
    small = len(text.encode("utf-8")) <= STATE_RECORDED
    return PluginState(
        transitions=transitions,
        digest="sha256:" + sha256_hex(text),
        final=state if small else None,
    )


def unavailable(name: str, plugin: str) -> str:
    """What the agent reads when a provided tool's plugin is off."""
    return f"The tool {name} is unavailable: its plugin {plugin} is off for this episode."
