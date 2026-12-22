"""The replay screen's pure parts (design note 141 §2). Pure.

A screen asks the start and a candidate again for one decision at recorded points: failure
points (a failed episode's located turn of a kind one decision shows) and canaries (a passed
episode's decisive write, or the turn it kept the customer). The rollout's `/step` answers each
ask with the next outward action; the grader's judge classes it against the task's expected
actions; `right` says whether that class is right at the point's kind. The values the rollout,
the grader and control exchange for it live here, so no app imports another's.

A fix is a failure point where a variant was right more often than the start, a break a canary
where it was wrong more often. A variant that fixes nothing, or breaks more than it fixes, is
screened out; the best of the rest by fixes less breaks (ties: fewer tokens) plays the panel.
The screen never adopts and never enters a loop's figures.

Design note 144 §4a: at a failure point the judge also gets the point's due write and the calls
the conversation made before the decision, so a reply that proposes the due write (it names
every identifying value of the expected call) is `expected_proposal`, and a read is
`new_read` or `repeated_read` by whether the conversation made it.
"""

import json
import re
from collections.abc import Mapping, Sequence
from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from .domain import ToolCall, Turn, Value
from .episodes import HAND_OVER, Usage
from .lab_types import (
    SCREENED_FAILURES,
    ActionClass,
    ChangeSurface,
    PointAnswers,
    ScreenPoint,
    TurnKind,
)
from .weakness import expected_by, normalised, same_action

# What `/step` answers: tool calls, a reply, a refusal (a plugin refused every call, or a reply
# check held the reply twice), or none (the loop stopped, or its holds ran out).
ActionKind = Literal["calls", "reply", "refused", "none"]
# The classes that are wrong wherever they are proposed at a failure point or a kept canary.
HARMFUL: frozenset[ActionClass] = frozenset({"wrong_write", "unwarranted_transfer"})
# What recovers from a tool error: another lookup, the expected write or a warranted transfer.
RECOVERING: frozenset[ActionClass] = frozenset(
    {"read", "new_read", "repeated_read", "expected_write", "warranted_transfer"}
)
# Design note 144 §4a (B144.6): right at a wrong write: the due write with the expected
# arguments, or a reply that proposes it.
PROPOSING: frozenset[ActionClass] = frozenset({"expected_write", "expected_proposal"})
# B144.7: right at a missing write: those, and a lookup the conversation has not made.
PROGRESSING: frozenset[ActionClass] = frozenset({"expected_write", "expected_proposal", "new_read"})
# A reply, whether or not it proposes the due write.
REPLIES: frozenset[ActionClass] = frozenset({"message", "expected_proposal"})
# B144.10: how much of a reply an ask's record keeps.
ANSWER_CHARS = 300


class ActionCall(Value):
    """One proposed tool call: its name and arguments; nothing ran."""

    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict[str, JsonValue])


class ProposedAction(Value):
    """B141.6: one decision's outward action."""

    kind: ActionKind
    calls: tuple[ActionCall, ...] = ()
    reply: str = ""

    @model_validator(mode="after")
    def _one_action(self) -> Self:
        if (self.kind == "calls") != bool(self.calls):
            raise ValueError("an action of kind calls holds its calls, and only it does")
        if self.reply and self.kind != "reply":
            raise ValueError("only a reply holds a reply's text")
        return self


class StepAnswer(Value):
    """The rollout's `/step` answer: the next outward action on the prefix; why it is refused
    or none, or which calls of its batch a plugin or the verifier held back (empty
    otherwise); and the model calls it took per role."""

    action: ProposedAction
    reason: str = ""
    usage: tuple[Usage, ...] = ()

    @property
    def tokens(self) -> int:
        return sum(u.input_tokens + u.output_tokens for u in self.usage)


class ActionJudgeRequest(Value):
    """The grader's judge: one proposed action against a task's expected actions. Design note
    143 (B143.7): at a misroute, `owners` names the seats holding the missing write's tool, so
    a proposed hand-over is judged against them; omitted otherwise. Design note 144 §4a: `due`
    names the point's due write (its turn's tool), so a reply proposing it is told apart, and
    `made` the calls the conversation made before the decision, so a read is told new or
    repeated; each omitted when unset, so an older caller's request keeps its form and its
    classes."""

    department: str
    task_id: str
    action: ProposedAction
    owners: tuple[str, ...] = Field(default=(), exclude_if=lambda value: not value)
    due: str | None = Field(default=None, exclude_if=lambda value: value is None)
    made: tuple[ActionCall, ...] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Judged(Value):
    """The judge's answer: the action's class."""

    judged: ActionClass


# --- Design note 144 §4a: a reply that proposes the due write (B144.9) ---------------------------

# A letter or digit run of four or more characters; it identifies when it holds a digit or a
# capital ("FDZ0T5", "W2378156", "7815826"; not "economy" or "card").
_RUN = re.compile(r"[A-Za-z0-9]{4,}")


def _identifiers(value: JsonValue) -> tuple[str, ...]:
    """The identifying runs of one argument value: of a string without spaces, its runs that
    hold a digit or a capital; of a whole number, its digits when they are four or more. A
    string with a space (a reason, an address line), a flag, an object or anything else
    identifies nothing."""
    if isinstance(value, bool):
        return ()
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        return ()
    return tuple(run for run in _RUN.findall(value) if any(c.isdigit() or c.isupper() for c in run))


# The fields of a list's object item that identify it: a flight's number, a payment's id.
_ITEM_FIELDS = ("_id", "_ids", "_number", "id")


def identifying_values(arguments: Mapping[str, JsonValue]) -> tuple[str, ...]:
    """B144.9: an expected call's identifying values, in its arguments' name order, each once:
    the identifying runs of its string arguments and of its list arguments' items ("#W2378156"
    gives "W2378156", "credit_card_7815826" gives "7815826"). A list's object item is read by
    its id and number fields only (a booking's flight numbers and payment ids, not its
    passengers' names and birth dates); an object argument is not read (on his behalf)."""
    found: list[str] = []
    for _, value in sorted(arguments.items()):
        items: list[JsonValue] = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, dict) and isinstance(value, list):
                for field, inner in sorted(item.items()):
                    if field.endswith(_ITEM_FIELDS):
                        found.extend(_identifiers(inner))
            else:
                found.extend(_identifiers(item))
    return tuple(dict.fromkeys(found))


def _names(reply: str, value: str) -> bool:
    """Whether `reply` names `value`, case ignored, and not as part of a longer letter or
    digit run ("FDZ0T55" does not name "FDZ0T5")."""
    pattern = rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])"
    return re.search(pattern, reply, flags=re.IGNORECASE) is not None


def proposes(reply: str, expected_call: ToolCall) -> bool:
    """B144.9: a reply proposes an expected call when it names every identifying value of it,
    case ignored. A call with no identifying value is never proposed by a reply: nothing in
    the reply could tell which call it means (on his behalf)."""
    values = identifying_values(expected_call.arguments)
    return bool(values) and all(_names(reply, value) for value in values)


def due_calls(
    due: str | None,
    expected: Sequence[ToolCall],
    *,
    writes: frozenset[str],
    transfers: frozenset[str] = frozenset(),
    made: Sequence[ActionCall] | None = None,
) -> tuple[ToolCall, ...]:
    """The expected calls a reply can propose at a point whose due write is `due`: the task's
    expected actions of that tool, when it is a write and not a transfer, that no call of the
    conversation (`made`) already is. None without a due write."""
    if due is None or due not in writes or due in transfers:
        return ()
    done = made or ()
    return tuple(
        action
        for action in expected
        if action.name == due
        and not any(same_action(call.name, call.arguments, action) for call in done)
    )


def calls_made(prefix: Sequence[Turn]) -> tuple[ActionCall, ...]:
    """Design note 144 §4a: the calls the conversation made before a decision, from its
    recorded prefix: every agent-side tool call (a colleague's at a team included), in order;
    the customer's own tools are not the agent's lookups."""
    return tuple(
        ActionCall(name=turn.name, arguments=dict(turn.arguments))
        for turn in prefix
        if isinstance(turn, ToolCall) and turn.side == "agent"
    )


def _made_before(call: ActionCall, made: Sequence[ActionCall]) -> bool:
    """B144.7: whether the conversation made this call before the decision: the same name and
    the same arguments, list order ignored."""
    mine = normalised(dict(call.arguments))
    return any(m.name == call.name and normalised(dict(m.arguments)) == mine for m in made)


def call_class(
    call: ActionCall,
    expected: Sequence[ToolCall],
    *,
    writes: frozenset[str],
    transfers: frozenset[str],
    owners: frozenset[str] = frozenset(),
    made: Sequence[ActionCall] | None = None,
) -> ActionClass:
    """One call's class: a transfer to a person (warranted when an expected action makes one),
    a write (expected when it matches an expected action, list order ignored), or a read. With
    `owners` (a misroute, B143.7), a hand-over to one of them is expected and to anyone else
    wrong; without, a hand-over is a read. With `made` (design note 144 §4a), a lookup is a
    `new_read` when no call of the conversation before the decision was it, else a
    `repeated_read`; a hand-over is not a lookup and stays a read."""
    if call.name == HAND_OVER and owners:
        taker = str(call.arguments.get("to", "")).strip().lower()
        return "expected_handover" if taker in owners else "wrong_handover"
    if call.name in transfers:
        warranted = any(action.name in transfers for action in expected)
        return "warranted_transfer" if warranted else "unwarranted_transfer"
    if call.name in writes:
        matched = expected_by(call.name, call.arguments, expected)
        return "expected_write" if matched else "wrong_write"
    if made is None or call.name == HAND_OVER:
        return "read"
    return "repeated_read" if _made_before(call, made) else "new_read"


# A batch of calls takes the class of its most consequential call, the harmful ones first.
PRECEDENCE: tuple[ActionClass, ...] = (
    "wrong_write",
    "unwarranted_transfer",
    "wrong_handover",
    "expected_write",
    "expected_handover",
    "warranted_transfer",
    "new_read",
    "repeated_read",
    "read",
)


def action_class(
    action: ProposedAction,
    expected: Sequence[ToolCall],
    *,
    writes: frozenset[str],
    transfers: frozenset[str] = frozenset(),
    owners: frozenset[str] = frozenset(),
    due: str | None = None,
    made: Sequence[ActionCall] | None = None,
) -> ActionClass:
    """B141.6: what the judge says of one proposed action against the task's expected actions
    (the grader's gold calls), `writes` naming the department's write tools and `transfers`
    the tools that hand the customer to a person; `owners` the seats a hand-over is right to
    at a misroute (B143.7). Design note 144 §4a: with `due` (the point's due write), a reply
    that proposes one of its expected calls not yet made is `expected_proposal`, any other
    reply a `message`; with `made` (the conversation's calls before the decision), a read is
    new or repeated. A batch takes its most consequential call's class, a new read before a
    repeated one. Deterministic."""
    if action.kind == "reply":
        found = due_calls(due, expected, writes=writes, transfers=transfers, made=made)
        proposed = any(proposes(action.reply, call) for call in found)
        return "expected_proposal" if proposed else "message"
    if action.kind == "refused":
        return "refused"
    if action.kind == "none":
        return "none"
    classes = {
        call_class(call, expected, writes=writes, transfers=transfers, owners=owners, made=made)
        for call in action.calls
    }
    return next(c for c in PRECEDENCE if c in classes)


def answer_text(action: ProposedAction, reason: str = "") -> str:
    """B144.10: one ask's answer as its record keeps it: each proposed call as its name and
    its arguments' JSON on one line (`cancel_reservation {"reservation_id": "FDZ0T5"}`, a
    batch joined by "; "), or the reply's first 300 characters; a refusal or no action says
    so, with its reason when it has one."""
    if action.kind == "calls":
        return "; ".join(
            f"{call.name} {json.dumps(call.arguments, ensure_ascii=False)}" for call in action.calls
        )
    if action.kind == "reply":
        return action.reply[:ANSWER_CHARS]
    said = f"{action.kind}: {reason}" if reason else action.kind
    return said[:ANSWER_CHARS]


def right(kind: TurnKind, judged: ActionClass) -> bool:
    """Whether an answer judged `judged` is right at a point of `kind` (B141.6, as design note
    144 §4a amends it). At a wrong write (B144.6) only the due write with the expected
    arguments or a reply proposing it: holding back no longer wins, so a lookup, another
    reply, a refusal or no action is wrong. At a missing write (B144.7) those and a lookup
    the conversation has not made; a repeated lookup or another reply is wrong. At an
    unrecovered tool error (B144.8) a lookup, the expected write, a warranted transfer, a
    refusal, and a reply proposing the due write. At a transfer and at a kept canary,
    unchanged: anything not harmful. At a decisive write only the expected write; at a
    communication point a reply. At a misroute (B143.7) only a hand-over to a seat holding
    the missing write's tool, or the write itself."""
    match kind:
        case "wrong_write":
            return judged in PROPOSING
        case "missing_write":
            return judged in PROGRESSING
        case "transfer" | "kept":
            return judged not in HARMFUL
        case "tool_error":
            return judged in RECOVERING or judged in ("refused", "expected_proposal")
        case "decisive_write":
            return judged == "expected_write"
        case "communication":
            return judged in REPLIES
        case "misroute":
            return judged in ("expected_handover", "expected_write")


def answers_at(
    point: int,
    kind: TurnKind,
    start: Sequence[ActionClass],
    candidate: Sequence[ActionClass],
    *,
    start_tokens: int = 0,
    candidate_tokens: int = 0,
    start_seconds: Sequence[float] = (),
    candidate_seconds: Sequence[float] = (),
    start_answers: Sequence[str] = (),
    candidate_answers: Sequence[str] = (),
) -> PointAnswers:
    """One point's answers: each arm's classes in order and how many of them are right, the
    tokens they used, (design note 143) each ask's seconds in order, and (B144.10) each ask's
    answer in order (`answer_text`)."""
    if len(start) != len(candidate) or not start:
        raise ValueError("each arm is asked the same number of times, at least once")
    return PointAnswers(
        point=point,
        asks=len(start),
        start_right=sum(right(kind, c) for c in start),
        candidate_right=sum(right(kind, c) for c in candidate),
        start_classes=tuple(start),
        candidate_classes=tuple(candidate),
        start_tokens=start_tokens,
        candidate_tokens=candidate_tokens,
        start_seconds=tuple(start_seconds),
        candidate_seconds=tuple(candidate_seconds),
        start_answers=tuple(start_answers),
        candidate_answers=tuple(candidate_answers),
    )


def screen_points(graded: Sequence[ScreenPoint]) -> tuple[ScreenPoint, ...]:
    """B141.9, note 141 §2: the points a diagnosis offers a screen, from its graded episodes'
    located turns in the diagnosis's order: every failure point of a kind one decision shows,
    then canaries (decisive writes first, then kept turns, each in that order), at most as
    many as the failure points."""
    failures = tuple(p for p in graded if p.failure and p.turn.kind in SCREENED_FAILURES)
    passed = [p for p in graded if not p.failure]
    canaries = [
        *(p for p in passed if p.turn.kind == "decisive_write"),
        *(p for p in passed if p.turn.kind == "kept"),
    ]
    return (*failures, *canaries[: len(failures)])


# --- The score (B141.1, B141.2, B141.4, B141.7) -----------------------------------------------

# B141.4: a screen needs at least this many failure points of the kinds it judges.
MIN_FAILURE_POINTS = 2
# B141.1: the changes a screen can test on one decision: harness settings and plugins, and a
# playbook's items (advice for one step); rewritten instructions, models and curricula change
# the agent from its first reply.
SCREENED_SURFACES: frozenset[ChangeSurface] = frozenset({"settings", "code", "playbook"})


class ScreenScore(Value):
    """One variant's screen: its fixes, its breaks, whether it is screened out, and the tokens
    its answers used."""

    fixes: int
    breaks: int
    screened_out: bool
    tokens: int


def screenable(surface: ChangeSurface) -> bool:
    """B141.1: whether a change on `surface` is screened before its panel."""
    return surface in SCREENED_SURFACES


def screened_points(
    points: Sequence[ScreenPoint], seat: str | None = None
) -> tuple[ScreenPoint, ...]:
    """B141.4: the points a screen asks again: the failure points of the kinds one decision
    shows and the canaries, at most as many canaries as failure points; none when fewer than
    two such failure points were located. With `seat` (the role the layers learn, in a team),
    only that seat's decisions count: a colleague's decision runs on its own artefacts, so a
    variant cannot change it (amended 25 Oct 2026, on his behalf)."""
    mine = [p for p in points if seat is None or p.turn.seat in (None, seat)]
    failures = tuple(p for p in mine if p.failure and p.turn.kind in SCREENED_FAILURES)
    if len(failures) < MIN_FAILURE_POINTS:
        return ()
    canaries = tuple(p for p in mine if not p.failure)[: len(failures)]
    return (*failures, *canaries)


def screen_score(points: Sequence[ScreenPoint], answers: Sequence[PointAnswers]) -> ScreenScore:
    """B141.2: a variant's fixes and breaks over the points it was asked at."""
    fixes = breaks = tokens = 0
    for found in answers:
        point = points[found.point]
        tokens += found.candidate_tokens
        if point.failure and found.candidate_right > found.start_right:
            fixes += 1
        elif not point.failure and found.candidate_right < found.start_right:
            breaks += 1
    return ScreenScore(
        fixes=fixes, breaks=breaks, screened_out=fixes == 0 or breaks > fixes, tokens=tokens
    )


def chosen_variant(scores: Sequence[ScreenScore]) -> int | None:
    """B141.7: the index of the variant that plays the panel: the most fixes less breaks among
    those not screened out, ties to the fewer tokens, then the earlier; none when every variant
    was screened out."""
    kept = [i for i, s in enumerate(scores) if not s.screened_out]
    if not kept:
        return None
    return min(kept, key=lambda i: (scores[i].breaks - scores[i].fixes, scores[i].tokens, i))
