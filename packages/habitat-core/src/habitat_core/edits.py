"""Edit plans before a model call (design note 108 §4). Pure.

A `compaction`, `plan_recitation` or `retrieval` plugin answers an edit plan over the turns
resolve is about to read. The rollout validates the plan as a whole, then applies it to that
step's view only: the record, the history other hooks see and the next step's turns never
change. Pinned turns (every customer message and the last `PINNED_TAIL` turns) are untouched,
only tool results may be cleared, a summarised span keeps calls with their results, and the
view's estimated tokens never rise beyond the notes the plan adds.
"""

from collections.abc import Sequence
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from .domain import Value

PINNED_TAIL = 4
NOTE_LIMIT = 500
CLEARED = "[cleared]"
CHARS_PER_TOKEN = 4

TurnKind = Literal["message", "call", "result"]


class TurnView(Value):
    """One turn as a plan sees it: its index, kind, role, text, the call id that pairs a call
    with its result, and whether it is pinned."""

    index: int = Field(ge=0)
    kind: TurnKind
    role: str
    text: str
    pair: str | None = None
    pinned: bool = False


class Clear(Value):
    op: Literal["clear"] = "clear"
    turn: int


class Summarise(Value):
    op: Literal["summarise"] = "summarise"
    start: int = Field(alias="from")
    end: int = Field(alias="to")
    text: Annotated[str, Field(min_length=1, max_length=NOTE_LIMIT)]


class Note(Value):
    op: Literal["note"] = "note"
    text: Annotated[str, Field(min_length=1, max_length=NOTE_LIMIT)]


Edit = Annotated[Clear | Summarise | Note, Field(discriminator="op")]
_EDITS = TypeAdapter[list[Edit]](list[Edit])


def pinned_turns(turns: Sequence[TurnView]) -> frozenset[int]:
    """Every customer message, the last `PINNED_TAIL` turns, and every turn marked pinned."""
    tail = {t.index for t in turns[-PINNED_TAIL:]}
    return frozenset(t.index for t in turns if t.pinned or t.role == "customer" or t.index in tail)


def parse_edits(answer: object) -> tuple[Edit, ...] | str:
    """An answer's edits, or why it is not an edit plan."""
    try:
        return tuple(_EDITS.validate_python(answer))
    except ValidationError as error:
        return f"not an edit plan: {error.errors()[0]['msg']}"


def _tokens(texts: Sequence[str]) -> int:
    return sum(len(t) for t in texts) // CHARS_PER_TOKEN


def edit_problems(turns: Sequence[TurnView], edits: Sequence[Edit]) -> tuple[str, ...]:
    """Why a plan may not be applied (B108.4); empty when it may."""
    count = len(turns)
    pinned = pinned_turns(turns)
    by_index = {t.index: t for t in turns}
    spans: list[tuple[int, int]] = []
    problems: list[str] = []
    for edit in edits:
        match edit:
            case Clear(turn=i):
                if i not in by_index:
                    problems.append(f"index {i} is out of range (0 to {count - 1})")
                elif i in pinned:
                    problems.append(f"turn {i} is pinned")
                elif by_index[i].kind != "result":
                    problems.append(f"turn {i} is not a tool result; only results are cleared")
                else:
                    spans.append((i, i))
            case Summarise(start=a, end=b):
                if a not in by_index or b not in by_index or a > b:
                    problems.append(f"the span {a} to {b} is out of range (0 to {count - 1})")
                    continue
                inside = [by_index[i] for i in range(a, b + 1)]
                if any(t.index in pinned for t in inside):
                    problems.append(f"the span {a} to {b} holds a pinned turn")
                held = {t.pair for t in inside if t.pair is not None}
                outside = {t.pair for t in turns if not a <= t.index <= b and t.pair is not None}
                if held & outside:
                    problems.append(f"the span {a} to {b} breaks a call's pairing with its result")
                spans.append((a, b))
            case Note():
                pass
    notes = sum(len(e.text) for e in edits if isinstance(e, Note))
    if notes > NOTE_LIMIT:
        problems.append(f"the plan's notes add {notes} characters, more than {NOTE_LIMIT}")
    ordered = sorted(spans)
    problems.extend(
        f"the edits at {first} and {second} overlap"
        for (first, first_end), (second, _) in pairwise(ordered)
        if second <= first_end
    )
    if not problems:
        before = _tokens([t.text for t in turns])
        after = _tokens([t.text for t in apply_edits(turns, edits, notes=False)])
        if after > before:
            problems.append(f"the plan raises the view's tokens from {before} to {after}")
    return tuple(problems)


def apply_edits(
    turns: Sequence[TurnView], edits: Sequence[Edit], *, notes: bool = True
) -> tuple[TurnView, ...]:
    """The view after a valid plan: cleared results, each span as one note in its place, then
    the plan's notes at the end (left out with `notes=False`, for the token check)."""
    cleared = {e.turn for e in edits if isinstance(e, Clear)}
    starts = {e.start: e for e in edits if isinstance(e, Summarise)}
    covered = {i for e in starts.values() for i in range(e.start, e.end + 1)}
    view: list[TurnView] = []
    for turn in turns:
        if turn.index in starts:
            span = starts[turn.index]
            view.append(TurnView(index=turn.index, kind="message", role="system", text=span.text))
        elif turn.index in covered:
            continue
        elif turn.index in cleared:
            view.append(turn.model_copy(update={"text": CLEARED}))
        else:
            view.append(turn)
    if notes:
        view.extend(
            TurnView(index=len(turns) + n, kind="message", role="system", text=e.text)
            for n, e in enumerate(e for e in edits if isinstance(e, Note))
        )
    return tuple(view)
