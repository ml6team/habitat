"""Weakness mining and routing (design note 109 §2, §3; Self-Harness). Pure.

Each failed train episode gets a signature grounded in the grader: the check that failed, the
behaviour the record shows, the mechanism (the tool or the state involved). Episodes with equal
signatures form a cluster; a pure rule routes each cluster to the surface that can fix it, and
only harness-code clusters reach the coding agent.

Design note 141 §1: a graded episode's located turn, the one decision a replay screen asks
again: a failed episode's first failing action by five rules, a passed episode's decisive write
or the turn it kept the customer. Design note 144 §10.1: a missing write is located where the
visit stalled, which may be the decision after the transcript's last turn.
"""

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Literal

from pydantic import Field, JsonValue

from .canonical import canonical_json
from .domain import Message, ToolCall, ToolResult, Turn, Value
from .episodes import HAND_OVER, PREMATURE, EpisodeRecord
from .lab_types import LocatedTurn, TurnKind
from .plugin_kinds import PluginKind

Surface = Literal["harness_code", "harness_config", "context", "environment", "not_addressable"]
Behaviour = Literal[
    "looped",
    "tool_error_unrecovered",
    "write_without_lookup",
    "missing_write",
    "wrong_write",
    "handed_off",
    "other",
]
# Endings that are not the conversation's normal end (note 109 §2).
ABNORMAL = (
    "max_steps",
    "max_turns",
    "conversation_loop",
    "loop_guard",
    "too_many_errors",
    "context_window",
    "counterpart_timeout",
    "counterpart_error",
    "harness_error",
)
LOOPED = frozenset({"loop_guard", "max_steps", "max_turns", "conversation_loop"})
INFRASTRUCTURE = frozenset({"counterpart_timeout", "counterpart_error", "harness_error"})
NONE = "-"


class CallSeen(Value):
    """One agent-side call of the record: its tool, whether the tool writes, whether it failed."""

    tool: str
    write: bool = False
    error: bool = False


class Failure(Value):
    """What a signature is computed from: the episode, its split and task, the grade's failed
    checks in order, the record's termination and calls, the first diff path's root, and
    whether the agent handed off."""

    episode: str
    split: str
    department: str
    task: str
    failed: tuple[str, ...] = ()
    termination: str = ""
    calls: tuple[CallSeen, ...] = ()
    diff_root: str | None = None
    handed_off: bool = False


def calls_seen(transcript: Sequence[Turn], writes: frozenset[str]) -> tuple[CallSeen, ...]:
    """The agent's calls in a record, each with whether its tool writes and whether its result
    was an error; the customer's own calls are left out."""
    errors = {t.call_id: t.error for t in transcript if isinstance(t, ToolResult)}
    return tuple(
        CallSeen(tool=t.name, write=t.name in writes, error=errors.get(t.id, False))
        for t in transcript
        if isinstance(t, ToolCall) and t.side == "agent"
    )


def failure_from(
    *,
    episode: str,
    split: str,
    department: str,
    task: str,
    transcript: Sequence[Turn],
    termination: str,
    failed: Sequence[str],
    diff_paths: Sequence[str],
    writes: frozenset[str],
    handed_off: bool,
) -> Failure:
    """A failed episode as weakness mining reads it (note 109 §2), from its record and grade:
    `failed` is the grade's failed check names in order, `diff_paths` its diff's paths, `writes`
    the names of the department's write tools."""
    root = diff_paths[0].split(".", 1)[0].split("[", 1)[0] if diff_paths else None
    return Failure(
        episode=episode,
        split=split,
        department=department,
        task=task,
        failed=tuple(failed),
        termination=termination,
        calls=calls_seen(transcript, writes),
        diff_root=root or None,
        handed_off=handed_off,
    )


class Signature(Value):
    check: str
    behaviour: Behaviour
    mechanism: str

    @property
    def id(self) -> str:
        return f"{self.check}/{self.behaviour}/{self.mechanism}"


def _unrecovered(calls: Sequence[CallSeen]) -> str | None:
    """The first tool whose last call failed, in the order of those last calls."""
    last: dict[str, int] = {}
    for n, call in enumerate(calls):
        last[call.tool] = n
    failing = sorted((n, tool) for tool, n in last.items() if calls[n].error)
    return failing[0][1] if failing else None


def _early_write(calls: Sequence[CallSeen]) -> str | None:
    """The first write made before any successful read."""
    for call in calls:
        if not call.write and not call.error:
            return None
        if call.write:
            return call.tool
    return None


def signature_of(failure: Failure) -> Signature:
    """B109.8: the check, then the first behaviour that holds, then the mechanism."""
    check = (
        failure.failed[0]
        if failure.failed
        else failure.termination
        if failure.termination in ABNORMAL
        else "other"
    )
    writes = [c.tool for c in failure.calls if c.write]
    unrecovered = _unrecovered(failure.calls)
    early = _early_write(failure.calls)
    root = failure.diff_root or NONE
    if failure.termination in LOOPED:
        return Signature(check=check, behaviour="looped", mechanism=NONE)
    if unrecovered is not None:
        return Signature(check=check, behaviour="tool_error_unrecovered", mechanism=unrecovered)
    if early is not None:
        return Signature(check=check, behaviour="write_without_lookup", mechanism=early)
    if check == "DB" and not writes:
        return Signature(check=check, behaviour="missing_write", mechanism=root)
    if check == "DB":
        return Signature(check=check, behaviour="wrong_write", mechanism=writes[0])
    if failure.handed_off:
        return Signature(check=check, behaviour="handed_off", mechanism=NONE)
    return Signature(check=check, behaviour="other", mechanism=NONE)


class Cluster(Value):
    """Train failures with one signature: their episodes and tasks, and the read chain most of
    them repeat, if one does."""

    signature: Signature
    episodes: tuple[str, ...] = Field(min_length=1)
    tasks: tuple[str, ...] = Field(min_length=1)
    chain: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        return self.signature.id

    @property
    def support(self) -> int:
        return len(self.episodes)


def _shared_chain(failures: Sequence[Failure]) -> tuple[str, ...]:
    """The read chain (of at least two calls) that most of the failures repeat, if more than
    half of them do."""
    chains = Counter(
        tuple(c.tool for c in f.calls if not c.write and not c.error) for f in failures
    )
    chain, n = chains.most_common(1)[0] if chains else ((), 0)
    return chain if len(chain) >= 2 and n * 2 > len(failures) else ()


def clusters(failures: Iterable[Failure]) -> tuple[Cluster, ...]:
    """B109.8: train failures only, grouped by signature, by support then id."""
    groups: dict[str, list[Failure]] = {}
    signatures: dict[str, Signature] = {}
    for failure in failures:
        if failure.split != "train":
            continue
        found = signature_of(failure)
        groups.setdefault(found.id, []).append(failure)
        signatures[found.id] = found
    made = [
        Cluster(
            signature=signatures[key],
            episodes=tuple(f.episode for f in members),
            tasks=tuple(dict.fromkeys(f"{f.department}/{f.task}" for f in members)),
            chain=_shared_chain(members),
        )
        for key, members in groups.items()
    ]
    return tuple(sorted(made, key=lambda c: (-c.support, c.id)))


def route(cluster: Cluster) -> Surface:
    """B109.9: the first rule of note 109 §3's table that matches."""
    found = cluster.signature
    behaviour = found.behaviour
    if found.check in INFRASTRUCTURE or (behaviour == "other" and len(cluster.tasks) == 1):
        return "not_addressable"
    if behaviour in ("tool_error_unrecovered", "write_without_lookup"):
        return "harness_code"
    if behaviour == "missing_write" and cluster.chain:
        return "harness_code"
    if behaviour == "looped":
        return "harness_config"
    if found.check == "COMMUNICATE" or behaviour in ("missing_write", "wrong_write"):
        return "context"
    if behaviour == "handed_off":
        return "environment"
    return "not_addressable"


def allowed_kinds(cluster: Cluster) -> frozenset[PluginKind]:
    """The plugin kinds a harness-code cluster's proposals may be (note 109 §4)."""
    if route(cluster) != "harness_code":
        return frozenset()
    match cluster.signature.behaviour:
        case "tool_error_unrecovered":
            return frozenset({"argument_repair", "error_blocking"})
        case "write_without_lookup":
            return frozenset({"prerequisite_guard", "write_verifier"})
        case _:
            return frozenset({"composite_tool"})


# --- Design note 141 §1: the located turn ----------------------------------------------------

# The arguments that name what a write acts on: an order's, an item's, a user's or a payment
# method's ids (`order_id`, `item_ids`, `payment_method_id`).
ID_SUFFIXES = ("_id", "_ids")
# Design note 144 §10.1 (B144.36): the endings in which the customer's own message closed the
# visit. The agent has no decision after that message, so it is not new information.
CUSTOMER_ENDINGS = frozenset(
    {"customer_stop", "customer_transfer", "out_of_scope", "customer_walked_away"}
)


def normalised(value: JsonValue) -> JsonValue:
    """`value` with every list in one canonical order, at every depth: matching an expected
    action ignores list order (B141.5)."""
    if isinstance(value, list):
        return sorted((normalised(item) for item in value), key=canonical_json)
    if isinstance(value, dict):
        return {key: normalised(item) for key, item in value.items()}
    return value


def carries(value: JsonValue, expected: JsonValue, *, top: bool = False) -> bool:
    """Design note 143 (quick check 3): `value` carries `expected`: an object holds every key
    the expected one names, each carrying its value; inside an argument it may add keys (a
    flight's route and price beside its number and date, which τ's tools ignore), but a call's
    own arguments (`top`) name no argument the expected action does not; a list holds as many
    items, each carrying a different expected one, in any order; anything else is equal."""
    if isinstance(expected, dict):
        if not isinstance(value, dict):
            return False
        if top and set(value) - set(expected):
            return False
        return all(key in value and carries(value[key], item) for key, item in expected.items())
    if isinstance(expected, list):
        if not isinstance(value, list) or len(value) != len(expected):
            return False
        left = list(value)
        for item in sorted(expected, key=canonical_json):
            found = next((n for n, mine in enumerate(left) if carries(mine, item)), None)
            if found is None:
                return False
            left.pop(found)
        return True
    return value == expected


def same_action(name: str, arguments: Mapping[str, JsonValue], expected: ToolCall) -> bool:
    """A call with this name and these arguments is the expected action: it carries every
    argument the expected action names (list order ignored; what it adds that the expected
    action does not name is ignored, design note 143)."""
    return name == expected.name and carries(dict(arguments), dict(expected.arguments), top=True)


def expected_by(
    name: str, arguments: Mapping[str, JsonValue], expected: Sequence[ToolCall]
) -> bool:
    """Whether any expected action is this call, list order ignored."""
    return any(same_action(name, arguments, action) for action in expected)


def differing(arguments: Mapping[str, JsonValue], expected: ToolCall) -> tuple[str, ...]:
    """The argument names whose values differ from an expected action's, list order ignored."""
    names = sorted({*arguments, *expected.arguments})
    return tuple(
        name
        for name in names
        if normalised(arguments.get(name)) != normalised(expected.arguments.get(name))
    )


def opening_length(transcript: Sequence[Turn]) -> int:
    """How many turns the opening holds: the agent's greeting before anyone else's turn, which
    the session opened with and the agent never decided."""
    for index, turn in enumerate(transcript):
        if not (isinstance(turn, Message) and turn.role == "agent"):
            return index
    return len(transcript)


def agent_actions(transcript: Sequence[Turn]) -> tuple[int, ...]:
    """The transcript indices of the agent's actions after the opening: its replies and its own
    tool calls, in order. Action number n is the n-th of them."""
    start = opening_length(transcript)
    return tuple(
        index
        for index, turn in enumerate(transcript)
        if index >= start
        and (
            (isinstance(turn, Message) and turn.role == "agent")
            or (isinstance(turn, ToolCall) and turn.side == "agent")
        )
    )


def result_after(transcript: Sequence[Turn], index: int) -> tuple[int, ToolResult] | None:
    """The result that answers the call at `index`, with its index: the first result after it
    with its id (a team's handover shares its id with the next logged call, so an id alone
    does not name one result)."""
    call = transcript[index]
    if not isinstance(call, ToolCall):
        return None
    return next(
        (
            (at, turn)
            for at, turn in enumerate(transcript[index + 1 :], start=index + 1)
            if isinstance(turn, ToolResult) and turn.call_id == call.id
        ),
        None,
    )


def seat_at(record: EpisodeRecord, index: int) -> str | None:
    """The team seat that held the conversation at transcript `index` (design note 133): the
    front desk, moved on by every successful handover answered before it; none outside a
    team."""
    if not record.seats:
        return None
    transcript = record.transcript
    moved = 0
    for at, turn in enumerate(transcript[:index]):
        if not (isinstance(turn, ToolCall) and turn.side == "agent" and turn.name == HAND_OVER):
            continue
        answered = result_after(transcript, at)
        if answered is not None and answered[0] < index and not answered[1].error:
            moved += 1
    return record.seats[min(moved, len(record.seats) - 1)]


def _id_values(arguments: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """The values of an action's id arguments as text, in the arguments' name order."""
    found: list[str] = []
    for name, value in sorted(arguments.items()):
        if not name.endswith(ID_SUFFIXES):
            continue
        values: list[JsonValue] = value if isinstance(value, list) else [value]
        found.extend(str(v) for v in values if isinstance(v, str | int) and str(v))
    return tuple(found)


def _turn_text(turn: Turn) -> str:
    return canonical_json(turn.arguments) if isinstance(turn, ToolCall) else turn.content


def _words(names: Sequence[str]) -> str:
    return ", ".join(name.replace("_", " ") for name in names) or "its arguments"


class _Read:
    """A record as the five rules read it: the agent's actions numbered from 1, its calls with
    their results, the successful ones, and its replies. Design note 144 §10.1 (B144.36): the
    decision after the transcript's last turn, at index `end` (the transcript's length), takes
    the next action number; `closed` is whether the customer's own message closed the visit."""

    def __init__(self, record: EpisodeRecord) -> None:
        self.record = record
        transcript = record.transcript
        self.actions = agent_actions(transcript)
        self.end = len(transcript)
        self.number = {index: n for n, index in enumerate(self.actions, start=1)}
        self.number[self.end] = len(self.actions) + 1
        last = transcript[-1] if transcript else None
        self.closed = (
            isinstance(last, Message)
            and last.role == "customer"
            and record.termination in CUSTOMER_ENDINGS
        )
        blocked = frozenset(entry.call.id for entry in record.calls if entry.effect == "blocked")
        self.calls: list[tuple[int, ToolCall, ToolResult | None]] = []
        for index in self.actions:
            turn = transcript[index]
            if isinstance(turn, ToolCall):
                answered = result_after(transcript, index)
                self.calls.append((index, turn, answered[1] if answered else None))
        self.succeeded = [
            (index, call)
            for index, call, result in self.calls
            if result is not None and not result.error and call.id not in blocked
        ]
        self.replies = [i for i in self.actions if isinstance(transcript[i], Message)]

    def after(self, index: int) -> int | None:
        """The agent's first action after transcript `index`."""
        return next((i for i in self.actions if i > index), None)

    def decision_after(self, index: int) -> int | None:
        """B144.36: the agent's decision after transcript `index`: its first action after it,
        or, when the transcript ends first, the decision at its end (`end`), whose prefix is
        the whole transcript; none when the customer closed the visit before the agent could
        decide."""
        found = self.after(index)
        if found is not None:
            return found
        return None if self.closed else self.end

    def turn(self, kind: TurnKind, index: int, tool: str | None, text: str) -> LocatedTurn:
        return LocatedTurn(
            kind=kind,
            action=self.number[index],
            turn=index,
            seat=seat_at(self.record, index),
            tool=tool,
            text=text,
        )


def _passed_turn(
    read: _Read, expected: Sequence[ToolCall], writes: frozenset[str]
) -> LocatedTurn | None:
    """A passed episode's decisive write (its first expected write), else its last reply."""
    for index, call in read.succeeded:
        if call.name in writes and expected_by(call.name, call.arguments, expected):
            text = f"decided at action {read.number[index]}: {call.name}, an expected write"
            return read.turn("decisive_write", index, call.name, text)
    if not read.replies:
        return None
    last = read.replies[-1]
    text = f"kept the customer at action {read.number[last]}: its last reply"
    return read.turn("kept", last, None, text)


def _wrong_write(
    read: _Read, expected: Sequence[ToolCall], writes: frozenset[str], transfers: frozenset[str]
) -> LocatedTurn | None:
    """Rule 1: the first successful write that matches no expected action."""
    for index, call in read.succeeded:
        if call.name not in writes or call.name in transfers:
            continue
        if expected_by(call.name, call.arguments, expected):
            continue
        alike = next((action for action in expected if action.name == call.name), None)
        what = (
            f"{call.name} with {_words(differing(call.arguments, alike))} no expected action names"
            if alike is not None
            else f"{call.name}, a write no expected action makes"
        )
        return read.turn(
            "wrong_write", index, call.name, f"went wrong at action {read.number[index]}: {what}"
        )
    return None


def _tool_error(read: _Read) -> LocatedTurn | None:
    """Rule 2: for the first tool whose last call failed, the agent's next action after that
    tool's first failed call."""
    last: dict[str, int] = {}
    for position, (_, call, _) in enumerate(read.calls):
        last[call.name] = position
    unrecovered = sorted(
        (position, name)
        for name, position in last.items()
        if (result := read.calls[position][2]) is not None and result.error
    )
    if not unrecovered:
        return None
    tool = unrecovered[0][1]
    failed = next(
        index
        for index, call, result in read.calls
        if call.name == tool and result is not None and result.error
    )
    after = read.after(failed)
    if after is None:
        return None
    text = (
        f"went wrong at action {read.number[after]}: the next action after {tool} failed at "
        f"action {read.number[failed]}, never recovered"
    )
    return read.turn("tool_error", after, tool, text)


def _transfer(
    read: _Read, expected: Sequence[ToolCall], transfers: frozenset[str]
) -> LocatedTurn | None:
    """Rule 3: the first transfer to a person, when no expected action makes one."""
    if any(action.name in transfers for action in expected):
        return None
    for index, call, _ in read.calls:
        if call.name in transfers:
            text = (
                f"went wrong at action {read.number[index]}: {call.name}, a transfer to a person "
                "no expected action makes"
            )
            return read.turn("transfer", index, call.name, text)
    return None


def _missing(
    read: _Read, expected: Sequence[ToolCall], writes: frozenset[str], transfers: frozenset[str]
) -> tuple[ToolCall, ...]:
    """The expected writes no successful agent write matches."""
    return tuple(
        action
        for action in expected
        if action.name in writes
        and action.name not in transfers
        and not any(same_action(call.name, call.arguments, action) for _, call in read.succeeded)
    )


# Design note 143, decision 17: a customer's message that agrees to an action.
AGREEING = re.compile(
    r"\b(?:yes|yeah|yep|sure|go ahead|confirm(?:ed)?|proceed|please do|that's right|correct)\b",
    re.IGNORECASE,
)


def _appeared(read: _Read, action: ToolCall) -> int | None:
    """The transcript index by which every id argument of `action` had appeared; none when
    one never did, or the action has none."""
    transcript = read.record.transcript
    seen = [
        next((i for i, turn in enumerate(transcript) if value in _turn_text(turn)), None)
        for value in _id_values(action.arguments)
    ]
    if not seen or None in seen:
        return None
    return max(i for i in seen if i is not None)


def _agreed(read: _Read, after: int) -> int | None:
    """Decision 17: the first customer message after transcript `after` that agrees."""
    return next(
        (
            index
            for index, turn in enumerate(read.record.transcript)
            if index > after
            and isinstance(turn, Message)
            and turn.role == "customer"
            and AGREEING.search(turn.content)
        ),
        None,
    )


def _seatings(read: _Read) -> tuple[tuple[int, str], ...]:
    """Each seat of a team episode with the transcript index from which it held the
    conversation, the front desk from the start (design note 133)."""
    record = read.record
    if not record.seats:
        return ()
    found: list[tuple[int, str]] = [(0, record.seats[0])]
    for index in _handovers(read):
        answered = result_after(record.transcript, index)
        if answered is not None and len(found) < len(record.seats):
            found.append((answered[0] + 1, record.seats[len(found)]))
    return tuple(found)


def _handovers(read: _Read) -> tuple[int, ...]:
    """The transcript indices of the successful hand-overs, in order."""
    return tuple(
        index
        for index, call, result in read.calls
        if call.name == HAND_OVER and result is not None and not result.error
    )


def _news(read: _Read, index: int) -> str | None:
    """B144.36: the turn at transcript `index` in words when it is new information the agent
    decides on: a tool result ("a get_order_details result") or a customer message ("a
    customer message"). None for any other turn, for a successful hand-over's result (it moves
    the conversation to a colleague) and for the customer's message that closed the visit."""
    transcript = read.record.transcript
    turn = transcript[index]
    if isinstance(turn, Message):
        closing = read.closed and index == read.end - 1
        return "a customer message" if turn.role == "customer" and not closing else None
    if not isinstance(turn, ToolResult):
        return None
    # The call a result answers: the latest before it with its id (a team's hand-over shares
    # its id with the next logged call).
    called = next(
        (
            t
            for t in reversed(transcript[:index])
            if isinstance(t, ToolCall) and t.id == turn.call_id
        ),
        None,
    )
    if called is None:
        return "a tool result"
    if called.name == HAND_OVER and not turn.error:
        return None
    return f"a {called.name} result"


def _last_news(read: _Read, low: int, high: int) -> tuple[int, str] | None:
    """B144.36: the last new information (`_news`) from transcript `low` up to, not including,
    `high`, with its index."""
    for index in range(min(high, read.end) - 1, max(low, 0) - 1, -1):
        what = _news(read, index)
        if what is not None:
            return index, what
    return None


# What a missing write's located decision follows (B144.36): the customer's agreement
# (decision 17), the last new information, or, when none came after the write's ids, their
# appearance (rule 4 as it was).
_Follows = Literal["agreed", "news", "appeared"]


def _due(read: _Read, action: ToolCall, start: int, end: int) -> tuple[int, _Follows, str] | None:
    """Rule 4 for one missing write, counted from transcript `start` (when its seat took the
    conversation) up to `end` (when the seat handed it on, else the transcript's end), once
    `action`'s ids had all appeared: decision 17, the agent's first action after the
    customer's first agreement that follows, when one does; otherwise, B144.36, the agent's
    decision after the last new information (`_last_news`), at the transcript's end when the
    visit ended there; when no new information came after the ids, or the customer closed the
    visit before the agent decided on it, the agent's first action after them, as rule 4 was.
    With what the decision follows, and the information in words."""
    appeared = _appeared(read, action)
    if appeared is None:
        return None
    base = max(appeared, start - 1)
    agreed = _agreed(read, base)
    if agreed is not None:
        index = read.after(agreed)
        return None if index is None else (index, "agreed", "")
    news = _last_news(read, base, end)
    stalled = read.decision_after(news[0]) if news is not None else None
    if news is None or stalled is None:
        index = read.after(base)
        return None if index is None else (index, "appeared", "")
    return stalled, "news", news[1]


def _missing_text(number: int, tool: str, follows: _Follows, what: str, *, seat: bool) -> str:
    """A missing write's located decision in words: what it follows (B144.36), and, when a
    team's seat holding the write's tool held the conversation, that the seat could make it."""
    if follows == "agreed":
        where = "the decision after the customer agreed"
        where += ", at a seat that can make it" if seat else ""
    elif follows == "news" and seat:
        where = f"the decision after the last new information at a seat that can make it ({what})"
    elif follows == "news":
        where = f"the decision after the visit's last new information ({what})"
    else:
        where = f"the first action after {tool}'s ids appeared"
        where += " at a seat that can make it" if seat else ""
    return f"went wrong at action {number}: {where}; {tool} was never made"


def _missing_point(
    read: _Read, action: ToolCall, writes: frozenset[str], transfers: frozenset[str]
) -> LocatedTurn | None:
    """Rule 4 for one missing write (`_due`), with note 143's team cases (B143.7, decisions
    16, 17): when a seat holding the write's tool held the conversation, the decision counted
    from when it took the seat, its last new information before it handed the conversation on
    (B144.36); when none did, a misroute at the first hand-over, or, when the front desk never
    handed over, at its first action after the ids appeared that is not a lookup. Outside a
    team, or without the seats' tools on record, over the whole transcript."""
    record = read.record
    tool = action.name
    owners = tuple(sorted(s for s, held in record.seat_tools.items() if tool in held))
    if not record.seat_tools or not owners:
        due = _due(read, action, 0, read.end)
        if due is None:
            return None
        index, follows, what = due
        text = _missing_text(read.number[index], tool, follows, what, seat=False)
        return read.turn("missing_write", index, tool, text)
    seatings = _seatings(read)
    held = [n for n, (_, seat) in enumerate(seatings) if seat in owners]
    if held:
        first = held[0]
        start = seatings[first][0]
        end = seatings[first + 1][0] if first + 1 < len(seatings) else read.end
        due = _due(read, action, start, end)
        if due is None:
            return None
        index, follows, what = due
        text = _missing_text(read.number[index], tool, follows, what, seat=True)
        return read.turn("missing_write", index, tool, text)
    can = ", ".join(owners)
    handed = _handovers(read)
    if handed:
        index = handed[0]
        taker = record.seats[1] if len(record.seats) > 1 else "a colleague"
        text = (
            f"went wrong at action {read.number[index]}: handed the conversation to {taker}, "
            f"who cannot make {tool} ({can} can)"
        )
        found = read.turn("misroute", index, HAND_OVER, text)
        return found.model_copy(update={"owners": owners})
    appeared = _appeared(read, action)
    if appeared is None:
        return None
    acting = frozenset({*writes, *transfers, HAND_OVER})
    index = next(
        (i for i in read.actions if i > appeared and not _lookup(record.transcript[i], acting)),
        None,
    )
    if index is None:
        return None
    seat = record.seats[0]
    text = (
        f"went wrong at action {read.number[index]}: {seat} kept a request for {tool}, which "
        f"it cannot make ({can} can), instead of handing it over"
    )
    found = read.turn("misroute", index, tool, text)
    return found.model_copy(update={"owners": owners})


def _lookup(turn: Turn, acting: frozenset[str]) -> bool:
    """Whether an agent's turn is a lookup: a call of a tool that neither writes, hands the
    conversation over, nor transfers it to a person."""
    return isinstance(turn, ToolCall) and turn.name not in acting


def _missing_write(
    read: _Read, missing: Sequence[ToolCall], writes: frozenset[str], transfers: frozenset[str]
) -> LocatedTurn | None:
    """Rule 4: of the missing writes' located decisions (`_missing_point`), the earliest; a
    write whose ids never all appeared, and that no hand-over misrouted, is not located."""
    located = [
        found
        for action in missing
        if (found := _missing_point(read, action, writes, transfers)) is not None
    ]
    if not located:
        return None
    return min(located, key=lambda found: found.turn)


def _communication(read: _Read) -> LocatedTurn | None:
    """Rule 5: the first agent reply after its last tool call."""
    last_call = read.calls[-1][0] if read.calls else -1
    reply = next((index for index in read.replies if index > last_call), None)
    if reply is None:
        return None
    text = f"went wrong at action {read.number[reply]}: the first reply after the last tool call"
    return read.turn("communication", reply, None, text)


def located_turn(
    record: EpisodeRecord,
    expected: Sequence[ToolCall],
    passed: bool,
    *,
    writes: frozenset[str],
    transfers: frozenset[str] = frozenset(),
) -> LocatedTurn | None:
    """B141.5: a graded episode's located decision. `expected` is the task's expected actions
    as the grader holds them (its gold calls), `writes` the department's write tools by name,
    `transfers` the tools that hand the customer to a person (the reward's handoff tools).

    A failed episode's first failing action is the first of these that holds: (1) the first
    successful agent write that matches no expected action (list order ignored); (2) for an
    unrecovered tool error, the agent's next action after that tool's first failed call, when
    it comes earlier; (3) a transfer to a person the expected actions do not make; (4) for a
    missing expected write, once its id arguments all appeared in the conversation: the
    agent's first action after the customer's first agreement that follows (note 143,
    decision 17), or, without one, where the visit stalled (note 144, B144.36): the agent's
    decision after the last new information, its last tool result or customer message (not
    the customer's message that closed the visit, nor a successful hand-over's result), at
    the transcript's end when the visit ended there; in a team episode whose record names
    each seat's tools, at the seat holding the write's tool from when it took the conversation
    until it handed it on, or, when no such seat held it, a `misroute` at the first hand-over
    or at the front desk's first action after the ids that is not a lookup (B143.7); (5) for a
    communication-only failure (no expected write missing, no premature ending), the first
    agent reply after the last tool call. None when none holds. A passed episode's turn is its
    first agent write matching an expected action, or, without one, its last agent reply.
    Actions are the agent's replies and its own tool calls after the opening's greeting,
    numbered from 1; a decision at the transcript's end takes the next number, and its `turn`
    is the transcript's length (the prefix asked again is the whole transcript).
    Deterministic: the same record always gives the same answer."""
    read = _Read(record)
    if passed:
        return _passed_turn(read, expected, writes)
    wrong = _wrong_write(read, expected, writes, transfers)
    error = _tool_error(read)
    if error is not None and (wrong is None or error.action < wrong.action):
        return error
    if wrong is not None:
        return wrong
    transfer = _transfer(read, expected, transfers)
    if transfer is not None:
        return transfer
    missing = _missing(read, expected, writes, transfers)
    if missing:
        return _missing_write(read, missing, writes, transfers)
    if record.termination in PREMATURE:
        return None
    return _communication(read)
