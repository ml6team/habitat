"""Episode records, their hash-chained call log, grade reports and archives (notes 013 to 016).

The environment runtime produces an `EpisodeRecord`; the grader turns it into a
`GradeReport`; the control plane stores both, with the rollout's `EpisodeSummary`, as
an `EpisodeArchive` named by the digest of its content.
"""

from typing import Final, Literal

from pydantic import Field, JsonValue

from .broker import AuditEntry
from .canonical import canonical_json, sha256_hex
from .diff import StateChange
from .domain import Check, TamperAlarm, TaskRef, ToolCall, ToolResult, Turn, Value, Verdict
from .environment import Touch
from .lab_types import LocatedTurn
from .problems import Problem, Problems

CALL_GENESIS = "0" * 64
Effect = Literal["blocked", "replaced"]


def _unset(value: object) -> bool:
    """Fields added after v0 are omitted when unset, so earlier digests hold (note 026)."""
    return value is None or value == () or value is False or value == {}


def _none(value: object) -> bool:
    """For fields where false is a value: omitted only when none."""
    return value is None


Termination = Literal[
    "customer_stop",
    "customer_transfer",
    "out_of_scope",
    "agent_closed",
    "max_turns",
    "too_many_errors",
    "counterpart_timeout",
    "counterpart_error",
    "loop_guard",
    "max_steps",
    "harness_error",
    "customer_walked_away",
    # Design note 069: the customer's model stayed throttled or unreachable; the
    # infrastructure's, not graded.
    "counterpart_unavailable",
    # Design note 103: the customer's key is past its gateway budget; neither retried nor
    # graded, and the run stops for its budget.
    "counterpart_budget",
    # Design note 013, amendment of 21 Oct 2026: a simulated conversation repeated its last
    # exchange word for word with no tool called; graded like `max_turns`.
    "conversation_loop",
    # Design note 138 §2: control stopped the panel the episode played for; never graded.
    "aborted",
    # Design note 130 §4: resolve's model refused the prompt as longer than its context
    # window; the configuration's failure, graded as premature and never retried.
    "context_window",
    # Design note 133: a team handed the conversation round more than its bound allows;
    # graded as premature.
    "handover_loop",
    # Design note 133: the rollout's seat ended with a successful handover; the session goes
    # on with the colleague. A rollout summary's only, never an episode's ending.
    "handed_over",
]
# Design note 133: Habitat's own tool that moves a team session's seat to a colleague.
HAND_OVER: Final = "hand_over"
# Note 014, amendment of 21 Oct 2026: endings τ scores 0 ("terminated prematurely"); the
# grader fails them whatever the final state.
PREMATURE: frozenset[Termination] = frozenset(
    {
        "max_turns",
        "conversation_loop",
        "max_steps",
        "loop_guard",
        "too_many_errors",
        "context_window",
        "handover_loop",
    }
)
CounterpartKind = Literal["simulator", "human", "replay", "none"]
Outcome = Literal["pass", "fail", "tamper", "ungradable"]


class CallLogEntry(Value):
    """One call and the pack's own result. A rule may have blocked the call (never stepped)
    or replaced what the agent was shown (`shown`); replay reproduces `result` (note 026)."""

    seq: int = Field(ge=0)
    call: ToolCall
    result: ToolResult
    before: str
    after: str
    prev: str
    hash: str
    effect: Effect | None = Field(default=None, exclude_if=_unset)
    shown: ToolResult | None = Field(default=None, exclude_if=_unset)
    # Design note 133: the team's agent that made the call; outside the entry's hash, so the
    # chain and the gateway's witness hold. Omitted outside a team.
    agent: str | None = Field(default=None, exclude_if=_unset)


def entry_hash(
    seq: int,
    call: ToolCall,
    result: ToolResult,
    before: str,
    after: str,
    prev: str,
    effect: Effect | None = None,
    shown: ToolResult | None = None,
) -> str:
    body: dict[str, object] = {
        "seq": seq,
        "call": call.model_dump(mode="json"),
        "result": result.model_dump(mode="json"),
        "before": before,
        "after": after,
        "prev": prev,
    }
    if effect is not None:
        body["effect"] = effect
    if shown is not None:
        body["shown"] = shown.model_dump(mode="json")
    return sha256_hex(canonical_json(body))


def append_call(
    log: tuple[CallLogEntry, ...],
    call: ToolCall,
    result: ToolResult,
    before: str,
    after: str,
    effect: Effect | None = None,
    shown: ToolResult | None = None,
    agent: str | None = None,
) -> tuple[CallLogEntry, ...]:
    seq = len(log)
    prev = log[-1].hash if log else CALL_GENESIS
    entry = CallLogEntry(
        seq=seq,
        call=call,
        result=result,
        before=before,
        after=after,
        prev=prev,
        hash=entry_hash(seq, call, result, before, after, prev, effect, shown),
        effect=effect,
        shown=shown,
        agent=agent,
    )
    return (*log, entry)


def chain_problems(log: tuple[CallLogEntry, ...], initial: str) -> Problems:
    """Every break in the call log: order, links, hashes, and state continuity."""
    problems: list[Problem] = []
    prev, state = CALL_GENESIS, initial
    for expected, entry in enumerate(log):
        if entry.seq != expected:
            problems.append(
                Problem(code="seq_gap", message=f"expected call {expected}", seq=entry.seq)
            )
            break
        if entry.prev != prev:
            problems.append(
                Problem(code="chain_broken", message="prev does not match", seq=entry.seq)
            )
        computed = entry_hash(
            entry.seq,
            entry.call,
            entry.result,
            entry.before,
            entry.after,
            entry.prev,
            entry.effect,
            entry.shown,
        )
        if computed != entry.hash:
            problems.append(
                Problem(code="hash_mismatch", message="content does not match", seq=entry.seq)
            )
        if entry.before != state:
            problems.append(
                Problem(
                    code="state_gap",
                    message="before differs from the previous state",
                    seq=entry.seq,
                )
            )
        prev, state = entry.hash, entry.after
    return tuple(problems)


class Usage(Value):
    role: str
    calls: int = Field(ge=0)
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    # Added for v1 (design notes 069 and 071): each call's latency in seconds, in order; the
    # throttled answers (HTTP 429) the calls got; the seconds they waited in backoff.
    latencies: tuple[float, ...] = Field(default=(), exclude_if=_unset)
    throttled: int | None = Field(default=None, ge=0, exclude_if=_unset)
    waited: float | None = Field(default=None, ge=0, exclude_if=_unset)
    # Added for the baseline condition's fingerprint (design note 119): the distinct model
    # versions the provider returned for the role's calls, in first-seen order.
    returned_models: tuple[str, ...] = Field(default=(), exclude_if=_unset)
    # Added in L4 (design note 124): each timed call's input tokens, in order, beside
    # `latencies`, so a role's later calls compare with its first per input token.
    prompts: tuple[int, ...] = Field(default=(), exclude_if=_unset)


class EpisodeRecord(Value):
    """What the environment runtime saw: the conversation, every tool call, the states."""

    session_id: str
    task: TaskRef
    pack: str
    domain: str
    seed: int
    counterpart: CounterpartKind
    customer_model: str | None = None
    transcript: tuple[Turn, ...]
    calls: tuple[CallLogEntry, ...]
    deltas: tuple[tuple[StateChange, ...], ...] = ()
    initial: str
    final: str
    termination: Termination
    # Added in Phase 3 (design note 026): the variant the episode ran on, if any.
    environment: str | None = Field(default=None, exclude_if=_unset)
    base: str | None = Field(default=None, exclude_if=_unset)
    setup: tuple[ToolCall, ...] = Field(default=(), exclude_if=_unset)
    touches: tuple[Touch, ...] = Field(default=(), exclude_if=_unset)
    component_errors: tuple[str, ...] = Field(default=(), exclude_if=_unset)
    writes_applied: bool = Field(default=False, exclude_if=_unset)
    # Added in Phase 5 (design note 041): the retrieval variant the session ran, if chosen.
    retrieval: str | None = Field(default=None, exclude_if=_unset)
    # Added for v1 (design note 093): the customer simulator's model calls on its role (calls,
    # tokens, latencies, throttling); none for a replayed, scripted or human customer.
    customer_usage: Usage | None = Field(default=None, exclude_if=_unset)
    # Design note 122 §2: the simulator pool's member the customer ran on, if any.
    customer_member: str | None = Field(default=None, exclude_if=_unset)
    # Design note 127 §4: the note the customer's agent wrote for its next visits, when a
    # journey's step asked for one.
    customer_note: str | None = Field(default=None, exclude_if=_unset)
    # Design note 132 §1: the customer wrote an end marker the conversation went on after.
    deferred: bool = Field(default=False, exclude_if=_unset)
    # Design note 133: a team episode's seats in order, the front desk first.
    seats: tuple[str, ...] = Field(default=(), exclude_if=_unset)
    # Design note 143 (B143.7): a team episode's agent-side tools per seat, so a missing write
    # can be told apart from a misroute; omitted outside a team.
    seat_tools: dict[str, tuple[str, ...]] = Field(
        default_factory=dict[str, tuple[str, ...]], exclude_if=_unset
    )


class GradeReport(Value):
    outcome: Outcome
    basis: tuple[str, ...]
    verdict: Verdict | None = None
    reported: tuple[Check, ...] = ()
    alarm: TamperAlarm | None = None
    reason: str = ""
    initial: str
    replayed: str | None = None
    gold: str | None = None
    reported_final: str
    diff: tuple[StateChange, ...] = ()
    # Added in v1 (design note 077): the gateway spans witness 1 compared; absent when the
    # runtime's log alone was the first witness (an ungoverned episode, no trace store).
    gateway_spans: int | None = Field(default=None, ge=0, exclude_if=_unset)
    # Added for v1 (design note 059): whether the task's gold contains a handoff, which only
    # the grader knows; none when the reward names no handoff tools (then omitted).
    handoff_warranted: bool | None = Field(default=None, exclude_if=_none)
    # Design note 141 §1 (B141.9): a graded pass's or fail's located turn, from the expected
    # actions only the grader holds; omitted when unset, so recorded grades keep their hashes.
    turn: LocatedTurn | None = Field(default=None, exclude_if=_none)


class Veto(Value):
    """A write the verifier stopped (design note 065): the tool, the reason the agent saw, and
    whether the verifier's answer could be read. An unreadable answer vetoes too."""

    tool: str
    reason: str
    readable: bool = True


class PluginState(Value):
    """A version 2 plugin's state over an episode (design note 108 §2): how often its hooks
    changed it, the digest of the last, and the last itself when it is at most 2 KiB."""

    transitions: int = Field(ge=0)
    digest: str
    final: dict[str, JsonValue] | None = None


class EpisodeSummary(Value):
    """What the rollout worker reports about the agent's side of an episode."""

    agent: str
    harness: str
    steps: int = Field(ge=0)
    tool_calls: int = Field(ge=0)
    termination: Termination | None = None
    intent: str | None = None
    usage: tuple[Usage, ...] = ()
    error: str = ""
    # Added in Phase 5 (design note 041): how often each middleware or sub-agent changed
    # what happened (a repaired call, a held-back reply, a vetoed write).
    interventions: dict[str, int] = Field(default_factory=dict[str, int], exclude_if=_unset)
    # Added in Phase 8 (design note 051): plugin hook calls through the sandbox, their
    # wall-clock seconds, and the plugins switched off for the episode, with why.
    plugin_calls: int | None = Field(default=None, ge=0, exclude_if=_unset)
    plugin_seconds: float | None = Field(default=None, ge=0, exclude_if=_unset)
    plugin_errors: tuple[str, ...] = Field(default=(), exclude_if=_unset)
    # Added for v1 (design note 065): every write the verifier stopped, and why.
    vetoes: tuple[Veto, ...] = Field(default=(), exclude_if=_unset)
    # Added in L2 (design note 107 §3): the playbook items and exemplars the episode was
    # delivered, and each delivered section's estimated tokens.
    context_items: tuple[str, ...] = Field(default=(), exclude_if=_unset)
    context_tokens: dict[str, int] = Field(default_factory=dict[str, int], exclude_if=_unset)
    # Added in L3 (design note 108 §2, §3): each version 2 plugin's state transitions and its
    # final state (or its digest), and the broker's audit, chained.
    plugin_states: dict[str, PluginState] = Field(
        default_factory=dict[str, PluginState], exclude_if=_unset
    )
    broker_audit: tuple[AuditEntry, ...] = Field(default=(), exclude_if=_unset)
    # Added in L4 (design note 124 §2): tool calls naming a tool the session does not offer,
    # and steps with neither a reply nor a call; together, the episode's malformed calls.
    rejected_calls: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)
    empty_steps: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)


# Errors that say the infrastructure failed, not the agent (notes 036 and 069): a dropped or
# refused connection, a timeout, a service that was down, a model that stayed throttled.
TRANSPORT_ERRORS: tuple[str, ...] = (
    "ConnectError",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "ReadError",
    "WriteError",
    "RemoteProtocolError",
    "APIConnectionError",
    "ServiceUnavailableError",
    "ThrottledError",
    "ModelConnectionError",
)


def transient_summary(summary: EpisodeSummary | None) -> bool:
    """A rollout that stopped because it could not reach a model or a tool: retried, never
    graded."""
    if summary is None or summary.termination != "harness_error":
        return False
    return summary.error.startswith(TRANSPORT_ERRORS) or any(
        name in summary.error for name in ("Connection refused", "Connection reset")
    )


# Design note 103: how a rollout's summary names a spent gateway budget; control neither grades
# nor retries such an episode, and a layers run stops for its budget.
GATEWAY_BUDGET_ERROR = "GatewayBudgetError"


def budget_summary(summary: EpisodeSummary | None) -> bool:
    """An agent's model call met a key past its gateway budget (B103.5)."""
    return (
        summary is not None
        and summary.termination == "harness_error"
        and summary.error.startswith(GATEWAY_BUDGET_ERROR)
    )


def budget_record(record: EpisodeRecord) -> bool:
    """The customer's model call met a key past its gateway budget (B103.5)."""
    return record.termination == "counterpart_budget"


def transient_record(record: EpisodeRecord) -> bool:
    """A session whose customer's model stayed throttled or unreachable (note 069): retried,
    never graded."""
    return record.termination == "counterpart_unavailable"


class EpisodeArchive(Value):
    episode_id: str
    agent: str
    governed: bool
    record: EpisodeRecord
    grade: GradeReport
    summary: EpisodeSummary | None = None
    # Added for v1 (design note 071): wall-clock seconds from opening the session to closing
    # it, and the agent's token cost in US dollars (none when a role has no price).
    seconds: float | None = Field(default=None, ge=0, exclude_if=_unset)
    cost_usd: float | None = Field(default=None, ge=0, exclude_if=_unset)


def recorded_usage(summary: EpisodeSummary | None, record: EpisodeRecord) -> tuple[Usage, ...]:
    """Every model call an episode's records hold (notes 093 and 100): the agent's roles from
    the rollout's summary, then the customer simulator's from the env runtime's record."""
    agent = summary.usage if summary is not None else ()
    customer = record.customer_usage
    return (*agent, customer) if customer is not None else agent


def archive_json(archive: EpisodeArchive) -> str:
    return canonical_json(archive.model_dump(mode="json"))


def archive_digest(archive: EpisodeArchive) -> str:
    return "sha256:" + sha256_hex(archive_json(archive))
