"""One episode: the pure loop driven against the desk and the tools (design notes 015, 041),
with the profile's plugins called through the sandbox (design note 051), and the context's
sections delivered by situation, chosen once after triage (design note 107 §3).

Version 2 plugins (design note 108) run in one sandbox session for the whole episode: their
`on_call` and `on_result` hooks after version 1's, their composite tools offered beside the
department's, their edit plans before each resolve step, and their reply checks before a reply
reaches the desk. A sandbox that cannot serve the session fails the episode as infrastructure.
"""

from dataclasses import dataclass, field
from functools import partial

from habitat_core.context import AgentContext
from habitat_core.domain import Message, ToolCall, ToolResult, ToolSpec, Turn, Value
from habitat_core.episodes import HAND_OVER, EpisodeSummary, PluginState, Veto
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.plugins import Plugin
from habitat_core.screen import ActionCall, ProposedAction, StepAnswer
from habitat_core.triage import Process, intent_of
from habitat_core.weakness import result_after
from pydantic import Field, JsonValue

from habitat_rollout.core.delivery import (
    choose,
    delivered_ids,
    delivered_tokens,
    offered_guides,
    resolve_inputs,
)
from habitat_rollout.core.harness import (
    lookup_tools,
    offered_tools,
    plan_steps,
    repair_proposal,
    veto_note,
    write_calls,
)
from habitat_rollout.core.loop import (
    CallTools,
    LoopSettings,
    LoopState,
    Observe,
    ProposedCall,
    Say,
    Stop,
    after_results,
    next_action,
    plan_note,
    seat_start,
    seeded_state,
    settings_of,
    unknown_note,
    with_plan,
)
from habitat_rollout.core.plugins import (
    Fault,
    Noted,
    Refused,
    Rewritten,
    Shaped,
    applied_call,
    applied_result,
    call_payload,
    plugin_note,
    refusal_note,
    result_payload,
)
from habitat_rollout.core.render import lessons_text, render, visible
from habitat_rollout.shell.modules import (
    DecideFn,
    PlanFn,
    Step,
    Usages,
    VerifyFn,
    default_instructions,
)
from habitat_rollout.shell.plugin_session import PluginSession
from habitat_rollout.shell.plugins import (
    PluginAnswer,
    PluginHost,
    SandboxSessions,
    SandboxUnavailableError,
)
from habitat_rollout.shell.ports import Desk, Tools
from habitat_rollout.shell.triage import TriageFn

HARNESS = "habitat.dspy_react"


class AgentSpec(Value):
    id: str
    name: str
    role_card: str
    harness: str = HARNESS
    modules: tuple[str, ...] = ("triage", "resolve")
    # The agent's active context (note 020); none means the harness's own defaults.
    context: AgentContext | None = None
    # The agent's active harness profile (note 041); none means the harness's defaults.
    profile: HarnessProfile | None = None
    # Design note 051: the plugin artefacts the profile names, run only in the sandbox.
    plugins: tuple[Plugin, ...] = ()


class Opening(Value):
    """What the rollout knows when it starts: the session's policy, tools and transcript."""

    policy: str
    tools: tuple[ToolSpec, ...]
    transcript: tuple[Turn, ...]
    ended: bool = False
    settings: LoopSettings = Field(default_factory=LoopSettings)
    # Design note 044: the department's processes; without them triage does not run.
    processes: tuple[Process, ...] = ()
    # Design note 107 §3: the episode's department, which chooses the digest, the playbook
    # items and the exemplars it is delivered; without one, none of them are (tool guides and
    # instructions still apply).
    department: str | None = None


def _customer_spoke_last(turns: list[Turn]) -> bool:
    messages = [t for t in turns if isinstance(t, Message)]
    return bool(messages) and messages[-1].role == "customer"


def _counted(interventions: dict[str, int], name: str, times: int = 1) -> dict[str, int]:
    return {**interventions, name: interventions.get(name, 0) + times} if times else interventions


@dataclass
class _Plugins:
    """The episode's plugins and what they did: hook calls, seconds, interventions, and the
    plugins switched off for the rest of the episode, with why (note 051)."""

    plugins: tuple[Plugin, ...]
    host: PluginHost | None
    calls: int = 0
    seconds: float = 0.0
    off: dict[str, str] = field(default_factory=lambda: dict[str, str]())
    changed: dict[str, int] = field(default_factory=lambda: dict[str, int]())

    def hooked(self, hook: str) -> tuple[Plugin, ...]:
        if self.host is None:
            return ()
        return tuple(
            p for p in sorted(self.plugins, key=lambda p: p.name)
            if hook in p.hooks and p.name not in self.off
        )  # fmt: skip

    async def ask(self, payload: dict[str, JsonValue]) -> PluginAnswer:
        assert self.host is not None
        answer = await self.host.call(payload)
        self.calls += 1
        self.seconds += answer.seconds
        return answer

    def fault(self, plugin: Plugin, reason: str) -> None:
        self.off[plugin.name] = reason

    def count(self, plugin: Plugin) -> None:
        name = f"plugin:{plugin.name}"
        self.changed[name] = self.changed.get(name, 0) + 1

    async def shape_call(
        self, call: ProposedCall, tool: ToolSpec
    ) -> tuple[ProposedCall, tuple[str, str] | None]:
        """The call after every `on_call`, or the plugin and reason that refused it."""
        for plugin in self.hooked("on_call"):
            answer = await self.ask(call_payload(plugin, call, tool))
            match applied_call(call, answer.answer, answer.error):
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
        """What the agent reads of a result after every `on_result`, and the notes after it.
        The tools' own result is never changed: the session recorded it (B051.5)."""
        shown = result
        notes: list[str] = []
        for plugin in self.hooked("on_result"):
            answer = await self.ask(result_payload(plugin, call, shown))
            match applied_result(shown, answer.answer, answer.error):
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

    def errors(self) -> tuple[str, ...]:
        return tuple(f"{name}: {reason}" for name, reason in sorted(self.off.items()))


def _department_tools(agent: AgentSpec, opening: Opening) -> tuple[ToolSpec, ...]:
    """The department's tools the episode offers the agent, as its profile and context
    describe them (notes 041 and 107)."""
    profile = agent.profile.settings if agent.profile else HarnessSettings()
    guides = agent.context.tool_guides if agent.context else {}
    return offered_tools(opening.tools, profile, guides)


def _infrastructure(agent: AgentSpec, error: SandboxUnavailableError) -> EpisodeSummary:
    """The sandbox could not serve the session (design note 108 §6): the episode fails as
    infrastructure, which control retries and never grades; no plugin is switched off."""
    return EpisodeSummary(
        agent=agent.id,
        harness=agent.harness,
        steps=0,
        tool_calls=0,
        termination="harness_error",
        error=str(error)[:500],
    )


@dataclass(frozen=True, slots=True)
class _Shaped:
    """A tool batch after the plugins and the verifier: each call as the plugins shaped it,
    the calls a plugin refused (the plugin and why) and the writes the verifier vetoed."""

    calls: tuple[ProposedCall, ...]
    refusals: dict[int, tuple[str, str]]
    vetoes: dict[int, Veto]

    def kept(self) -> tuple[ProposedCall, ...]:
        """The calls that go out: neither refused nor vetoed."""
        return tuple(
            call
            for index, call in enumerate(self.calls)
            if index not in self.refusals and index not in self.vetoes
        )


async def _shaped(
    proposed_calls: tuple[ProposedCall, ...],
    offered: tuple[ToolSpec, ...],
    hooks: _Plugins,
    session: PluginSession | None,
    turns: tuple[Turn, ...],
    reviewer: VerifyFn | None,
    policy: str,
    conversation: str,
    usage: Usages,
) -> tuple[_Shaped, Usages]:
    """Plugins shape each call first (note 051), version 1's `on_call` then version 2's, so
    the verifier reviews, and the tools receive, the calls the plugins let through."""
    specs = {tool.name: tool for tool in offered}
    calls: list[ProposedCall] = []
    refusals: dict[int, tuple[str, str]] = {}
    for index, proposed in enumerate(proposed_calls):
        shaped, refused = await hooks.shape_call(proposed, specs[proposed.name])
        if refused is None and session is not None:
            shaped, refused = await session.shape_call(shaped, specs[proposed.name], turns)
        calls.append(shaped)
        if refused is not None:
            refusals[index] = refused
    vetoes: dict[int, Veto] = {}
    if reviewer is not None:
        for index in sorted(write_calls(tuple(calls), offered) - set(refusals)):
            review, usage = await reviewer(policy, conversation, calls[index], usage)
            if not review.approve:
                vetoes[index] = Veto(
                    tool=calls[index].name, reason=review.reason, readable=review.readable
                )
    return _Shaped(calls=tuple(calls), refusals=refusals, vetoes=vetoes), usage


async def run_episode(
    agent: AgentSpec,
    opening: Opening,
    *,
    decide: DecideFn,
    triage: TriageFn | None,
    desk: Desk,
    tools: Tools,
    verify: VerifyFn | None = None,
    plan: PlanFn | None = None,
    plugin_host: PluginHost | None = None,
    sessions: SandboxSessions | None = None,
) -> EpisodeSummary:
    """One episode. Version 2 plugins run in one sandbox session, opened before the first
    step and closed when the episode ends (design note 108 §5); without `sessions` they do not
    run, as version 1 plugins do not without `plugin_host`."""
    newer = tuple(p for p in agent.plugins if p.version == 2)
    episode = partial(
        _episode,
        agent,
        opening,
        decide=decide,
        triage=triage,
        desk=desk,
        tools=tools,
        verify=verify,
        plan=plan,
        plugin_host=plugin_host,
    )
    if not newer or sessions is None:
        return await episode(session=None)
    try:
        session = await PluginSession.open(
            sessions,
            newer,
            tools=tools,
            offered=_department_tools(agent, opening),
            department=frozenset(t.name for t in opening.tools),
        )
    except SandboxUnavailableError as error:
        return _infrastructure(agent, error)
    try:
        return await episode(session=session)
    except SandboxUnavailableError as error:
        return _infrastructure(agent, error)
    finally:
        await session.close()


async def _episode(
    agent: AgentSpec,
    opening: Opening,
    *,
    decide: DecideFn,
    triage: TriageFn | None,
    desk: Desk,
    tools: Tools,
    verify: VerifyFn | None,
    plan: PlanFn | None,
    plugin_host: PluginHost | None,
    session: PluginSession | None,
) -> EpisodeSummary:
    profile = agent.profile.settings if agent.profile else HarnessSettings()
    # Version 1 plugins through the runner, one container a call (note 051); version 2 ones
    # in the episode's session (note 108).
    hooks = _Plugins(tuple(p for p in agent.plugins if p.version == 1), plugin_host)
    # A profile decides the loop; without one, the opening's settings, as before Phase 5.
    loop = settings_of(profile) if agent.profile else opening.settings
    guides = agent.context.tool_guides if agent.context else {}
    # Design note 108 §3: the tools version 2 plugins provide, offered beside the department's.
    offered = (
        *_department_tools(agent, opening),
        *(session.specs if session is not None else ()),
    )
    names = frozenset(t.name for t in offered)
    if loop.lookup_first:
        loop = loop.model_copy(update={"lookup_tools": lookup_tools(offered)})
    repairing = "argument_repair" in profile.middleware
    reviewer = verify if "verifier" in profile.sub_agents else None
    turns: list[Turn] = list(opening.transcript)
    usage: Usages = {}
    interventions: dict[str, int] = {}
    stopped_writes: list[Veto] = []
    state = LoopState()
    ended = opening.ended
    if not ended and not _customer_spoke_last(turns):
        heard = await desk.listen(len(turns))
        turns.extend(heard.turns)
        ended = heard.ended
    label: str | None = None
    if not ended and triage is not None and opening.processes:
        label, _, usage = await triage(tuple(turns), usage)
    intent = intent_of(opening.processes, label)
    # Design note 107 §3: what the episode sees is chosen once, after triage, and kept for
    # every resolve step: a stable prompt prefix.
    delivery = choose(
        agent.context,
        opening.department,
        label,
        names,
        profile.playbook_k,
        profile.exemplar_k,
    )
    delivered = resolve_inputs(delivery)
    resolved = False
    if not ended and plan is not None and "planner" in profile.sub_agents:
        # B041.18: one planning call after the customer's first message; no plan, no change.
        conversation = render(visible(tuple(turns)), profile.result_limit)
        answered, usage = await plan(opening.policy, conversation, offered, usage)
        planned = plan_steps(answered, offered)
        if planned:
            turns.append(Message(role="system", content=plan_note(planned)))
            state = with_plan(state, planned)
            interventions = _counted(interventions, "planner")
    stopped = None
    while not ended:
        conversation = render(visible(tuple(turns)), profile.result_limit)
        # Design note 108 §4: edit plans change what resolve reads in this step only; the
        # turns, and what the verifier and later steps read, stay as they are.
        edited = await session.before_model(visible(tuple(turns))) if session else None
        step = Step(
            role_card=agent.role_card,
            policy=opening.policy,
            lessons=lessons_text(agent.context.lessons if agent.context else ()),
            intent=intent,
            conversation=(
                render(edited, profile.result_limit) if edited is not None else conversation
            ),
            delivered=delivered,
        )
        proposal, usage = await decide(step, usage)
        resolved = True
        if repairing:
            proposal, repaired = repair_proposal(proposal, offered)
            interventions = _counted(interventions, "argument_repair", repaired)
        before = state
        state, action = next_action(state, proposal, names, loop)
        if state.reminded and not before.reminded:
            interventions = _counted(interventions, "retry_before_reply")
        if state.checklist_done and not before.checklist_done:
            interventions = _counted(interventions, "end_checklist")
        interventions = _counted(
            interventions, "lookup_first", state.lookup_holds - before.lookup_holds
        )
        interventions = _counted(
            interventions, "follow_plan", len(state.plan_held) - len(before.plan_held)
        )
        match action:
            case CallTools(calls=proposed_calls, rejected=rejected):
                found, usage = await _shaped(
                    proposed_calls, offered, hooks, session, tuple(turns), reviewer,
                    opening.policy, conversation, usage,
                )  # fmt: skip
                calls, refusals = found.calls, found.refusals
                vetoes = {index: veto.reason for index, veto in found.vetoes.items()}
                # Note 065: the summary says why each write did not run.
                stopped_writes.extend(veto for _, veto in sorted(found.vetoes.items()))
                results: list[ToolResult] = []
                for index, proposed in enumerate(calls):
                    if index in vetoes or index in refusals:
                        continue
                    call_id = f"s{state.steps}-{index}"
                    if session is not None and session.provides(proposed.name):
                        # A composite tool: its broker calls reach the tools as the agent's.
                        result = await session.run_tool(call_id, proposed, tuple(turns))
                    else:
                        result = await tools.call(call_id, proposed.name, proposed.arguments)
                    call = ToolCall(id=call_id, name=proposed.name, arguments=proposed.arguments)
                    shown, notes = await hooks.shape_result(proposed, result)
                    if session is not None:
                        shown, later = await session.shape_result(proposed, shown)
                        notes = (*notes, *later)
                    turns.extend((call, shown))
                    turns.extend(Message(role="system", content=note) for note in notes)
                    results.append(result)
                    if proposed.name == HAND_OVER and not result.error:
                        # Design note 133: the seat moved; a colleague plays on.
                        stopped = "handed_over"
                for index, (plugin, reason) in sorted(refusals.items()):
                    turns.append(
                        Message(
                            role="system", content=refusal_note(plugin, calls[index].name, reason)
                        )
                    )
                for index, reason in sorted(vetoes.items()):
                    turns.append(
                        Message(role="system", content=veto_note(calls[index].name, reason))
                    )
                interventions = _counted(interventions, "verifier", len(vetoes))
                state = after_results(
                    state, any(r.error for r in results), len(vetoes) + len(refusals)
                )
                if rejected:
                    turns.append(Message(role="system", content=unknown_note(rejected)))
                if stopped == "handed_over":
                    break
            case Say(content=content):
                # Design note 108: a reply check's note holds a draft back once.
                held = (
                    await session.check_reply(content, tuple(turns), delivery.rules)
                    if session is not None
                    else None
                )
                if held is not None:
                    turns.append(Message(role="system", content=held))
                    continue
                answer = await desk.say(content)
                turns.append(Message(role="agent", content=content))
                turns.extend(answer.turns)
                ended = answer.ended
            case Observe(note=note):
                turns.append(Message(role="system", content=note))
            case Stop(reason=reason):
                stopped = reason
                break
    changed = {**hooks.changed, **(session.changed if session is not None else {})}
    for name, times in sorted(changed.items()):
        interventions = _counted(interventions, name, times)
    calls_made = hooks.calls + (session.calls if session is not None else 0)
    seconds = hooks.seconds + (session.seconds if session is not None else 0.0)
    errors = sorted((*hooks.errors(), *(session.errors() if session is not None else ())))
    states: dict[str, PluginState] = session.records() if session is not None else {}
    instructions = agent.context.instructions.get("resolve") if agent.context else None
    # Only what reached resolve was delivered: an episode that ended before its first step
    # records nothing.
    tokens = (
        delivered_tokens(
            delivery,
            instructions or default_instructions()["resolve"],
            offered_guides(guides, names),
            agent.context.lessons if agent.context else (),
        )
        if resolved
        else {}
    )
    return EpisodeSummary(
        agent=agent.id,
        harness=agent.harness,
        steps=state.steps,
        tool_calls=state.tool_calls,
        termination=stopped,
        intent=label,
        usage=tuple(usage[role] for role in sorted(usage)),
        interventions=interventions,
        plugin_calls=calls_made or None,
        plugin_seconds=round(seconds, 3) if calls_made else None,
        plugin_errors=tuple(errors),
        vetoes=tuple(stopped_writes),
        context_items=delivered_ids(delivery) if resolved else (),
        context_tokens=tokens,
        plugin_states=states,
        broker_audit=session.ledger.audit if session is not None else (),
        rejected_calls=state.rejected,
        empty_steps=state.empty,
    )


# --- Design note 141 §2: one decision asked again ----------------------------------------------

# How often one decision may be held back (a middleware's note, a reply check's) and asked
# again before its answer is that no outward action came.
STEP_HOLDS = 3
NO_TOOLS = "no tool runs in a replayed decision (design note 141)"


class NoTools:
    """The tools of a replayed decision, which executes none: a plugin's broker request is
    answered with an error and never reaches the environment."""

    async def call(self, call_id: str, name: str, arguments: dict[str, JsonValue]) -> ToolResult:
        del name, arguments
        return ToolResult(call_id=call_id, content=NO_TOOLS, error=True)


def _answered(action: ProposedAction, usage: Usages, reason: str = "") -> StepAnswer:
    return StepAnswer(
        action=action, reason=reason, usage=tuple(usage[role] for role in sorted(usage))
    )


def _held_back(found: _Shaped) -> str:
    """Why calls of a batch did not go out: each plugin's refusal and each veto."""
    refused = (
        f"{plugin} refused {found.calls[index].name}: {reason}"
        for index, (plugin, reason) in sorted(found.refusals.items())
    )
    vetoed = (f"the verifier vetoed {v.tool}: {v.reason}" for _, v in sorted(found.vetoes.items()))
    return "; ".join((*refused, *vetoed))


async def decide_step(
    agent: AgentSpec,
    opening: Opening,
    *,
    intent: str | None,
    decide: DecideFn,
    verify: VerifyFn | None = None,
    plugin_host: PluginHost | None = None,
    sessions: SandboxSessions | None = None,
) -> StepAnswer:
    """B141.6: the seated role's next outward action on a recorded prefix (the opening's
    transcript), through the candidate's decision path: the episode's delivery for triage's
    `intent` label, resolve's `decide`, `argument_repair`, the loop's holds, version 1 and 2
    plugins' hooks and the verifier. It executes no tool, opens no env session and plays no
    episode; version 2 plugins run in a sandbox session opened and closed for this step. A
    sandbox that cannot serve it raises `SandboxUnavailableError`."""
    newer = tuple(p for p in agent.plugins if p.version == 2)
    step = partial(
        _step,
        agent,
        opening,
        intent=intent,
        decide=decide,
        verify=verify,
        plugin_host=plugin_host,
    )
    if not newer or sessions is None:
        return await step(session=None)
    session = await PluginSession.open(
        sessions,
        newer,
        tools=NoTools(),
        offered=_department_tools(agent, opening),
        department=frozenset(t.name for t in opening.tools),
    )
    try:
        await _replayed(session, opening)
        return await step(session=session)
    finally:
        await session.close()


async def _replayed(session: PluginSession, opening: Opening) -> None:
    """The version 2 plugins' states rebuilt from the prefix: the seated role's recorded calls
    and results passed through `on_call` and `on_result` in order, as the episode did (a guard
    remembers the orders the prefix looked up). What the hooks answer is not applied: the
    calls already ran."""
    turns = opening.transcript
    specs = session.offered
    start = seat_start(turns)
    for index, turn in enumerate(turns[start:], start=start):
        if not (isinstance(turn, ToolCall) and turn.side == "agent" and turn.name in specs):
            continue
        proposed = ProposedCall(name=turn.name, arguments=turn.arguments)
        await session.shape_call(proposed, specs[turn.name], turns[:index])
        answered = result_after(turns, index)
        if answered is not None:
            await session.shape_result(proposed, answered[1])


async def _step(
    agent: AgentSpec,
    opening: Opening,
    *,
    intent: str | None,
    decide: DecideFn,
    verify: VerifyFn | None,
    plugin_host: PluginHost | None,
    session: PluginSession | None,
) -> StepAnswer:
    profile = agent.profile.settings if agent.profile else HarnessSettings()
    hooks = _Plugins(tuple(p for p in agent.plugins if p.version == 1), plugin_host)
    loop = settings_of(profile) if agent.profile else opening.settings
    offered = (
        *_department_tools(agent, opening),
        *(session.specs if session is not None else ()),
    )
    names = frozenset(t.name for t in offered)
    if loop.lookup_first:
        loop = loop.model_copy(update={"lookup_tools": lookup_tools(offered)})
    reviewer = verify if "verifier" in profile.sub_agents else None
    turns: list[Turn] = list(opening.transcript)
    usage: Usages = {}
    state = seeded_state(opening.transcript)
    # The same delivery the episode chose after triage: its label, its department, its tools.
    delivery = choose(
        agent.context, opening.department, intent, names, profile.playbook_k, profile.exemplar_k
    )
    delivered = resolve_inputs(delivery)
    held = 0
    for _ in range(STEP_HOLDS + 1):
        conversation = render(visible(tuple(turns)), profile.result_limit)
        edited = await session.before_model(visible(tuple(turns))) if session else None
        step = Step(
            role_card=agent.role_card,
            policy=opening.policy,
            lessons=lessons_text(agent.context.lessons if agent.context else ()),
            intent=intent_of(opening.processes, intent),
            conversation=(
                render(edited, profile.result_limit) if edited is not None else conversation
            ),
            delivered=delivered,
        )
        proposal, usage = await decide(step, usage)
        if "argument_repair" in profile.middleware:
            proposal, _ = repair_proposal(proposal, offered)
        state, action = next_action(state, proposal, names, loop)
        match action:
            case CallTools(calls=proposed_calls):
                found, usage = await _shaped(
                    proposed_calls, offered, hooks, session, tuple(turns), reviewer,
                    opening.policy, conversation, usage,
                )  # fmt: skip
                kept = found.kept()
                if not kept:
                    return _answered(ProposedAction(kind="refused"), usage, _held_back(found))
                calls = tuple(ActionCall(name=c.name, arguments=c.arguments) for c in kept)
                return _answered(
                    ProposedAction(kind="calls", calls=calls), usage, _held_back(found)
                )
            case Say(content=content):
                note = (
                    await session.check_reply(content, tuple(turns), delivery.rules)
                    if session is not None
                    else None
                )
                if note is None:
                    return _answered(ProposedAction(kind="reply", reply=content), usage)
                held += 1
                if held == 2:
                    reason = f"a reply check held the reply twice: {note}"
                    return _answered(ProposedAction(kind="refused"), usage, reason)
                turns.append(Message(role="system", content=note))
            case Observe(note=note):
                turns.append(Message(role="system", content=note))
            case Stop(reason=reason):
                return _answered(ProposedAction(kind="none"), usage, f"the loop stopped: {reason}")
    reason = f"held back {STEP_HOLDS} times without an outward action"
    return _answered(ProposedAction(kind="none"), usage, reason)
