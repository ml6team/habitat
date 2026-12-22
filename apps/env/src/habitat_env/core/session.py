"""A session as a value and its transitions (design note 013). Pure.

The runtime's shell holds one `Session` per episode and replaces it on every change.
Nothing here performs IO: tool results and state digests come in as values.
"""

from typing import Literal

from habitat_core.diff import StateChange
from habitat_core.domain import (
    CounterpartReply,
    Message,
    TaskRef,
    TokenUsage,
    ToolCall,
    ToolResult,
    Turn,
    Value,
)
from habitat_core.environment import WALK_AWAY, Touch
from habitat_core.episodes import (
    CallLogEntry,
    CounterpartKind,
    Effect,
    EpisodeRecord,
    Termination,
    Usage,
    append_call,
)
from habitat_core.gateway import split_option
from pydantic import Field

GREETING = "Hi! How can I help you today?"  # τ's DEFAULT_FIRST_AGENT_MESSAGE

Status = Literal["open", "ended"]


class Limits(Value):
    """τ's defaults where τ has one (max_errors); the rest are Habitat's."""

    max_turns: int = Field(default=200, ge=1)
    max_errors: int = Field(default=10, ge=1)
    max_customer_calls: int = Field(default=20, ge=1)


class Session(Value):
    id: str
    task: TaskRef
    pack: str
    domain: str
    seed: int
    counterpart: CounterpartKind
    customer_model: str | None
    transcript: tuple[Turn, ...]
    calls: tuple[CallLogEntry, ...]
    deltas: tuple[tuple[StateChange, ...], ...]
    initial: str
    digest: str
    errors: int
    status: Status
    termination: Termination | None
    limits: Limits
    # Design note 026: the variant the session runs on, if any.
    environment: str | None = None
    base: str | None = None
    setup: tuple[ToolCall, ...] = ()
    patience: int | None = None
    touches: tuple[Touch, ...] = ()
    component_errors: tuple[str, ...] = ()
    writes_applied: bool = False
    # Design note 041: the retrieval variant a harness profile chose, if the pack offers it.
    retrieval: str | None = None
    # Design note 076: the agent the session was opened for; its tool calls come only from
    # that agent, as the gateway attests it. None: a person's seat, the grader's gold play.
    agent: str | None = None
    # Design note 093: the customer simulator's model role, and its calls on it so far.
    customer_role: str | None = None
    customer_usage: Usage | None = None
    # Design note 122 §2: the simulator pool's member, when the role is one's route.
    customer_member: str | None = None
    # Design note 132 §1: the customer wrote an end marker the conversation went on after.
    deferred: bool = False
    # Design note 133: a team session's seats in order (the front desk first) and the
    # handovers so far.
    seats: tuple[str, ...] = ()
    # Design note 143 (B143.7): each seat's agent-side tools, for the record.
    seat_tools: dict[str, tuple[str, ...]] = Field(default_factory=dict[str, tuple[str, ...]])


class Refusal(Value):
    reason: str


def open_session(
    *,
    session_id: str,
    task: TaskRef,
    pack: str,
    domain: str,
    seed: int,
    counterpart: CounterpartKind,
    customer_model: str | None,
    initial: str,
    limits: Limits,
    environment: str | None = None,
    base: str | None = None,
    setup: tuple[ToolCall, ...] = (),
    patience: int | None = None,
    retrieval: str | None = None,
    agent: str | None = None,
    customer_role: str | None = None,
) -> Session:
    return Session(
        id=session_id,
        task=task,
        pack=pack,
        domain=domain,
        seed=seed,
        counterpart=counterpart,
        customer_model=customer_model,
        transcript=(Message(role="agent", content=GREETING),),
        calls=(),
        deltas=(),
        initial=initial,
        digest=initial,
        errors=0,
        status="open",
        termination=None,
        limits=limits,
        environment=environment,
        base=base,
        setup=setup,
        patience=patience,
        retrieval=retrieval,
        agent=agent,
        customer_role=customer_role,
        customer_member=split_option(customer_role)[1] if customer_role else None,
    )


def end(session: Session, reason: Termination) -> Session:
    """End the session once; later ends keep the first reason."""
    if session.status == "ended":
        return session
    return session.model_copy(update={"status": "ended", "termination": reason})


def _within_limits(session: Session) -> Session:
    if session.status == "open" and len(session.transcript) >= session.limits.max_turns:
        return end(session, "max_turns")
    return session


def say(
    session: Session, role: Literal["agent", "customer", "system"], content: str
) -> Session | Refusal:
    if session.status == "ended":
        return Refusal(reason=f"session ended: {session.termination}")
    message = Message(role=role, content=content)
    return _within_limits(session.model_copy(update={"transcript": (*session.transcript, message)}))


def admit_call(session: Session, call: ToolCall, side_tools: frozenset[str]) -> Refusal | None:
    """Why a call must not reach the environment, or None. `side_tools` are the names
    the caller's side may use."""
    if session.status == "ended":
        return Refusal(reason=f"session ended: {session.termination}")
    if call.name not in side_tools:
        return Refusal(reason=f"no {call.side}-side tool named {call.name!r} in this session")
    return None


def record_call(
    session: Session,
    call: ToolCall,
    result: ToolResult,
    after: str,
    delta: tuple[StateChange, ...] = (),
    effect: Effect | None = None,
    shown: ToolResult | None = None,
) -> Session:
    """Append a call and the pack's result to the log. The transcript holds what the agent
    saw: `shown` when a rule replaced it, an error when a rule blocked the call."""
    calls = append_call(
        session.calls,
        call,
        result,
        before=session.digest,
        after=after,
        effect=effect,
        shown=shown,
        agent=session.seats[-1] if session.seats and call.side == "agent" else None,
    )
    seen = shown if shown is not None else result
    errors = session.errors + (1 if seen.error else 0)
    updated = session.model_copy(
        update={
            "transcript": (*session.transcript, call, seen),
            "calls": calls,
            "deltas": (*session.deltas, delta),
            "digest": after,
            "errors": errors,
        }
    )
    if errors >= session.limits.max_errors:
        return end(updated, "too_many_errors")
    return _within_limits(updated)


def touched(session: Session, touch: Touch) -> Session:
    return session.model_copy(update={"touches": (*session.touches, touch)})


def component_failed(session: Session, error: str) -> Session:
    return session.model_copy(update={"component_errors": (*session.component_errors, error)})


def write_applied(session: Session, digest: str) -> Session:
    """The exposed mode (B026.14): a hook's write landed outside the call log."""
    return session.model_copy(update={"digest": digest, "writes_applied": True})


def agent_messages(session: Session) -> int:
    """Messages the agent sent, the opening greeting excluded."""
    return sum(1 for t in session.transcript if isinstance(t, Message) and t.role == "agent") - 1


def _said(turns: tuple[Turn, ...]) -> tuple[tuple[str, str], ...]:
    """The messages of some turns, compared without case and with spacing collapsed."""
    return tuple(
        (t.role, " ".join(t.content.lower().split())) for t in turns if isinstance(t, Message)
    )


def repeats_itself(session: Session) -> bool:
    """B013.17: the last three exchanges (an exchange: the turns up to and including a customer
    message) say the same, and the last two called no tool: two repeats in a row."""
    ends = [
        i
        for i, t in enumerate(session.transcript)
        if isinstance(t, Message) and t.role == "customer"
    ]
    if len(ends) < 3:
        return False
    starts = (-1, *ends)
    last, before, first = (
        session.transcript[starts[-k - 1] + 1 : starts[-k] + 1] for k in (1, 2, 3)
    )
    quiet = not any(isinstance(t, ToolCall) for t in (*last, *before))
    return (quiet and _said(last) == _said(before) == _said(first)) or agent_repeats(session)


def agent_repeats(session: Session) -> bool:
    """B130.5: the agent's last three messages say the same, with no tool called from the
    first of them to now, whatever the customer answered: a model simulator rephrases, so an
    agent that does not move is a loop even when the customer's words differ."""
    said = [
        i for i, t in enumerate(session.transcript) if isinstance(t, Message) and t.role == "agent"
    ][1:]  # the opening greeting excluded
    if len(said) < 3:
        return False
    since = session.transcript[said[-3] :]
    if any(isinstance(t, ToolCall) for t in since):
        return False
    return len({_said((session.transcript[i],)) for i in said[-3:]}) == 1


def repeated(session: Session) -> Session:
    """End a session whose simulated conversation repeats itself (note 013, 21 Oct 2026)."""
    return end(session, "conversation_loop") if repeats_itself(session) else session


def handed_off(session: Session, handoff_tools: frozenset[str]) -> bool:
    """B013.20: the agent called one of the workspace's handoff tools and it succeeded (not
    blocked by a rule, no error)."""
    return any(
        e.call.side == "agent"
        and e.call.name in handoff_tools
        and e.effect != "blocked"
        and not e.result.error
        for e in session.calls
    )


def walks_away(session: Session) -> bool:
    return (
        session.status == "open"
        and session.patience is not None
        and agent_messages(session) >= session.patience
    )


def walk_away(session: Session) -> Session:
    """B026.12: the customer gives up; the counterpart is not asked."""
    said = say(session, "customer", WALK_AWAY)
    return end(said, "customer_walked_away") if isinstance(said, Session) else session


def refused_result(call: ToolCall, refusal: Refusal) -> ToolResult:
    return ToolResult(call_id=call.id, content=f"Error: {refusal.reason}", error=True)


def customer_ending(reply: CounterpartReply) -> Termination | None:
    if not reply.ends:
        return None
    reasons: dict[str, Termination] = {
        "transfer": "customer_transfer",
        "out_of_scope": "out_of_scope",
    }
    return reasons.get(reply.reason, "customer_stop")


def customer_answered(
    session: Session, usage: TokenUsage | None, seconds: float, throttled: int, waited: float
) -> Session:
    """One answered call of the customer's model on its role (design note 093): the reply's
    tokens, the answered attempt's latency, and the throttled answers and seconds waited before
    it; the model version the provider returned joins the role's, first seen first (note 119).
    A session whose customer has no model role (replayed, scripted, a person) is unchanged."""
    role = session.customer_role
    if role is None:
        return session
    seen = session.customer_usage or Usage(role=role, calls=0, input_tokens=0, output_tokens=0)
    used = usage or TokenUsage(input_tokens=0, output_tokens=0)
    total_throttled = (seen.throttled or 0) + throttled
    total_waited = (seen.waited or 0.0) + waited
    counted = Usage(
        role=role,
        calls=seen.calls + 1,
        input_tokens=seen.input_tokens + used.input_tokens,
        cached_input_tokens=seen.cached_input_tokens + used.cached_input_tokens,
        output_tokens=seen.output_tokens + used.output_tokens,
        latencies=(*seen.latencies, round(max(0.0, seconds), 6)),
        prompts=(*seen.prompts, used.input_tokens),
        throttled=total_throttled or None,
        waited=round(total_waited, 6) if total_waited else None,
        returned_models=(
            seen.returned_models
            if used.model is None or used.model in seen.returned_models
            else (*seen.returned_models, used.model)
        ),
    )
    return session.model_copy(update={"customer_usage": counted})


def turns_after(session: Session, seen: int) -> tuple[Turn, ...]:
    return session.transcript[seen:]


def last_speaker(session: Session) -> str | None:
    """Who spoke last: "agent", "customer", or None when the last turn is a tool turn."""
    last = session.transcript[-1] if session.transcript else None
    return last.role if isinstance(last, Message) else None


def to_record(session: Session) -> EpisodeRecord:
    return EpisodeRecord(
        session_id=session.id,
        task=session.task,
        pack=session.pack,
        domain=session.domain,
        seed=session.seed,
        counterpart=session.counterpart,
        customer_model=session.customer_model,
        transcript=session.transcript,
        calls=session.calls,
        deltas=session.deltas,
        initial=session.initial,
        final=session.digest,
        termination=session.termination or "agent_closed",
        environment=session.environment,
        base=session.base,
        setup=session.setup,
        touches=session.touches,
        component_errors=session.component_errors,
        writes_applied=session.writes_applied,
        retrieval=session.retrieval,
        customer_usage=session.customer_usage,
        customer_member=session.customer_member,
        deferred=session.deferred,
        seats=session.seats,
        seat_tools=session.seat_tools,
    )
