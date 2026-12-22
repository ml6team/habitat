"""One episode's version 2 plugins in their sandbox session (design note 108 §2 to §6).

The episode opens one session over its version 2 plugins before its first step and closes it
when it ends. Every hook call carries the plugin's state (`{}` at the start of the episode);
`core.plugins` reads the answer, and a new state is kept for the plugin's next hook, its
changes counted. A plugin's fault (the hook raised or timed out, answered what the rules refuse,
broke its state's rules, offered tools its manifest does not, or planned edits that are refused)
switches it off for the rest of the episode, as version 1 does (B051.4, B108.5). A broker
request from a hook is checked (`core.broker`) and, when allowed, made through the episode's
tools exactly as the agent's own call, so the environment records it; every decision is
audited. The sandbox failing raises `SandboxUnavailableError` through: the infrastructure's failure,
which never switches a plugin off (§6).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from habitat_core.broker import Allowed
from habitat_core.domain import ToolResult, ToolSpec, Turn
from habitat_core.edits import Edit, apply_edits
from habitat_core.episodes import PluginState
from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import Plugin, plugin_id
from pydantic import JsonValue

from habitat_rollout.core.broker import (
    REQUEST_LIMIT,
    BrokerLedger,
    asked,
    broker_answer,
    decided,
    hook_started,
    recorded,
)
from habitat_rollout.core.loop import ProposedCall
from habitat_rollout.core.plugins import (
    Fault,
    Noted,
    Offered,
    Planned,
    Refused,
    Rewritten,
    Shaped,
    State,
    call_event,
    edited_turns,
    model_event,
    plugin_note,
    provided_spec,
    reply_event,
    result_event,
    run_event,
    state_record,
    turn_views,
    unavailable,
    v2_call,
    v2_plan,
    v2_reply,
    v2_result,
    v2_run,
    v2_tools,
)
from habitat_rollout.shell.plugins import Broker, PluginAnswer, SandboxSessions
from habitat_rollout.shell.ports import Tools


@dataclass
class PluginSession:
    """The session, the plugins it was opened with (by name), their states, what they did,
    which tools they offer the agent, and the broker's ledger."""

    sessions: SandboxSessions
    session: str
    plugins: tuple[Plugin, ...]
    tools: Tools
    # The department's tools the episode offers the agent, by name: what the broker may call.
    offered: dict[str, ToolSpec]
    states: dict[str, State] = field(default_factory=lambda: dict[str, State]())
    transitions: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    off: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    changed: dict[str, int] = field(default_factory=lambda: dict[str, int]())
    # The tools the plugins offer the agent, and which plugin runs each.
    specs: tuple[ToolSpec, ...] = ()
    provided: dict[str, Plugin] = field(default_factory=lambda: dict[str, Plugin]())
    # Drafts a reply check held back once: the same draft again passes (B108.11).
    held: set[str] = field(default_factory=lambda: set[str]())
    ledger: BrokerLedger = field(default_factory=BrokerLedger)
    calls: int = 0
    seconds: float = 0.0

    @classmethod
    async def open(
        cls,
        sessions: SandboxSessions,
        plugins: Sequence[Plugin],
        *,
        tools: Tools,
        offered: Sequence[ToolSpec],
        department: frozenset[str],
    ) -> "PluginSession":
        """The session over these plugins, with each provider's `tools()` asked once and
        checked against its manifest and the department's tools."""
        ordered = tuple(
            sorted((p for p in plugins if p.manifest is not None), key=lambda p: p.name)
        )
        found = cls(
            sessions=sessions,
            session=await sessions.open(ordered),
            plugins=ordered,
            tools=tools,
            offered={tool.name: tool for tool in offered},
            states={p.name: {} for p in ordered},
            transitions={p.name: 0 for p in ordered},
        )
        try:
            await found._offer(department)
        except BaseException:
            await found.close()
            raise
        return found

    async def close(self) -> None:
        await self.sessions.close(self.session)

    # --- Bookkeeping ---------------------------------------------------------------------------

    def hooked(self, hook: str) -> tuple[Plugin, ...]:
        return tuple(p for p in self.plugins if hook in p.hooks and p.name not in self.off)

    @staticmethod
    def manifest(plugin: Plugin) -> Manifest:
        assert plugin.manifest is not None  # `open` keeps version 2 plugins only
        return plugin.manifest

    def fault(self, plugin: Plugin, reason: str) -> None:
        self.off.setdefault(plugin.name, reason)

    def count(self, plugin: Plugin) -> None:
        name = f"plugin:{plugin.name}"
        self.changed[name] = self.changed.get(name, 0) + 1

    def keep(self, plugin: Plugin, state: State | None) -> None:
        """The plugin's next state; a change is a transition (note 108 §2)."""
        if state is not None and state != self.states[plugin.name]:
            self.states[plugin.name] = state
            self.transitions[plugin.name] += 1

    def errors(self) -> tuple[str, ...]:
        return tuple(f"{name}: {reason}" for name, reason in sorted(self.off.items()))

    def records(self) -> dict[str, PluginState]:
        return {
            p.name: state_record(self.states[p.name], self.transitions[p.name])
            for p in self.plugins
        }

    # --- Hook calls -----------------------------------------------------------------------------

    async def ask(
        self, plugin: Plugin, hook: str, event: dict[str, JsonValue], prefix: str = ""
    ) -> PluginAnswer:
        """One hook call with the plugin's state; its broker requests answered on the way. A
        plugin switched off during the call answers its fault."""
        state: dict[str, JsonValue] = {} if hook == "tools" else dict(self.states[plugin.name])
        frame: dict[str, JsonValue] = {
            "plugin": plugin.name,
            "hook": hook,
            "event": event,
            "state": state,
        }
        broker = self._broker(plugin, prefix or f"{plugin.name}.{hook}")
        answer = await self.sessions.call(self.session, frame, broker)
        self.calls += 1
        self.seconds += answer.seconds
        if plugin.name in self.off:
            return PluginAnswer(error=self.off[plugin.name], seconds=answer.seconds)
        return answer

    def _broker(self, plugin: Plugin, prefix: str) -> Broker:
        """The broker for one hook call (note 108 §3): each request checked against the
        episode's use, an allowed one made through the episode's tools as the agent's call,
        every decision audited."""
        self.ledger = hook_started(self.ledger)
        manifest = self.manifest(plugin)
        candidate = plugin_id(plugin)
        session_plugins = frozenset(plugin_id(p) for p in self.plugins)
        asked_times = 0

        async def answer(frame: JsonValue) -> dict[str, JsonValue]:
            nonlocal asked_times
            asked_times += 1
            if asked_times > REQUEST_LIMIT:
                self.fault(plugin, f"it asked the broker more than {REQUEST_LIMIT} times in a hook")
                return {"refused": "too many broker requests in one hook call"}
            request, refused = asked(candidate, frame)
            decision = decided(
                self.ledger,
                request,
                refused,
                session_plugins=session_plugins,
                manifest=manifest,
                offered=self.offered,
            )
            result: ToolResult | None = None
            if isinstance(decision, Allowed):
                result = await self.tools.call(
                    f"{prefix}-b{asked_times}", request.tool, dict(request.arguments)
                )
            self.ledger = recorded(self.ledger, request, decision, result)
            return broker_answer(decision, result)

        return answer

    async def _offer(self, department: frozenset[str]) -> None:
        """Each provider's `tools()`, once per episode (B108.1): what it offers must be its
        manifest's `provides`, and no name may shadow a tool already offered."""
        taken = set(department)
        for plugin in self.hooked("tools"):
            answer = await self.ask(plugin, "tools", {})
            decision = v2_tools(
                self.manifest(plugin), answer.answer, answer.error, frozenset(taken)
            )
            if isinstance(decision, Fault):
                self.fault(plugin, decision.reason)
                continue
            assert isinstance(decision, Offered)
            for tool in decision.tools:
                taken.add(tool.name)
                self.provided[tool.name] = plugin
                self.specs = (*self.specs, provided_spec(tool))

    async def shape_call(
        self, call: ProposedCall, tool: ToolSpec, turns: Sequence[Turn]
    ) -> tuple[ProposedCall, tuple[str, str] | None]:
        """The call after every version 2 `on_call` (guards and write verifiers among them),
        or the plugin and reason that refused it."""
        for plugin in self.hooked("on_call"):
            answer = await self.ask(plugin, "on_call", call_event(call, tool, turns))
            decision, state = v2_call(call, answer.answer, answer.error, self._cap(plugin))
            self.keep(plugin, state)
            match decision:
                case Shaped(call=shaped):
                    call = shaped
                    self.count(plugin)
                case Refused(reason=reason):
                    self.count(plugin)
                    return call, (plugin.name, reason)
                case Fault(reason=reason):
                    self.fault(plugin, reason)
                case _:
                    pass
        return call, None

    async def shape_result(
        self, call: ProposedCall, result: ToolResult
    ) -> tuple[ToolResult, tuple[str, ...]]:
        """What the agent reads of a result after every version 2 `on_result`, and the notes
        after it; the tools' own result is never changed."""
        shown = result
        notes: list[str] = []
        for plugin in self.hooked("on_result"):
            answer = await self.ask(plugin, "on_result", result_event(call, shown))
            decision, state = v2_result(shown, answer.answer, answer.error, self._cap(plugin))
            self.keep(plugin, state)
            match decision:
                case Rewritten(content=content):
                    shown = shown.model_copy(update={"content": content})
                    self.count(plugin)
                case Noted(note=note):
                    notes.append(plugin_note(plugin.name, note))
                    self.count(plugin)
                case Fault(reason=reason):
                    self.fault(plugin, reason)
                case _:
                    pass
        return shown, tuple(notes)

    def provides(self, name: str) -> bool:
        return name in self.provided

    async def run_tool(self, call_id: str, call: ProposedCall, turns: Sequence[Turn]) -> ToolResult:
        """A provided tool the agent called (B108.8): its plugin's `run`, whose broker calls
        reach the tools as the agent's; the agent reads its answer as the tool's result."""
        plugin = self.provided[call.name]
        if plugin.name not in self.off:
            answer = await self.ask(plugin, "run", run_event(call, turns), prefix=call_id)
            decision, state = v2_run(answer.answer, answer.error, self._cap(plugin))
            self.keep(plugin, state)
            if not isinstance(decision, Fault):
                self.count(plugin)
                return ToolResult(call_id=call_id, content=decision.content, error=decision.error)
            self.fault(plugin, decision.reason)
        return ToolResult(call_id=call_id, content=unavailable(call.name, plugin.name), error=True)

    async def before_model(self, turns: Sequence[Turn]) -> tuple[Turn, ...] | None:
        """The turns resolve reads in this step after every `before_model` plugin's plan
        (B108.10), or none when no plan changes them. The record and later steps keep the
        turns as they are."""
        planners = self.hooked("before_model")
        if not planners:
            return None
        views = turn_views(turns)
        accepted: list[Edit] = []
        for plugin in planners:
            answer = await self.ask(plugin, "before_model", model_event(views))
            decision, state = v2_plan(
                views, accepted, answer.answer, answer.error, self._cap(plugin)
            )
            self.keep(plugin, state)
            match decision:
                case Planned(edits=edits):
                    accepted.extend(edits)
                    self.count(plugin)
                case Fault(reason=reason):
                    self.fault(plugin, reason)
                case _:
                    pass
        if not accepted:
            return None
        return edited_turns(turns, views, apply_edits(views, accepted))

    async def check_reply(self, draft: str, turns: Sequence[Turn], rules: str) -> str | None:
        """The note that holds a draft back once (B108.11), or none when it may go out. A
        draft held before passes unchecked."""
        if draft in self.held:
            return None
        for plugin in self.hooked("on_reply"):
            answer = await self.ask(plugin, "on_reply", reply_event(draft, turns, rules))
            decision, state = v2_reply(answer.answer, answer.error, self._cap(plugin))
            self.keep(plugin, state)
            match decision:
                case Noted(note=note):
                    self.held.add(draft)
                    self.count(plugin)
                    return plugin_note(plugin.name, note)
                case Fault(reason=reason):
                    self.fault(plugin, reason)
                case _:
                    pass
        return None

    def _cap(self, plugin: Plugin) -> int:
        return self.manifest(plugin).state_bytes
