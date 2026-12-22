"""Design note 166, part 1: a change set's screen at recorded decisions, as a reading. Pure.

A change set is asked for its next action at decisions the record holds: the failure points
of its diagnosis's learning tasks, and the agent's guard points (decisive writes and kept
turns of episodes it passed with the configuration in effect). The start's answers at a point
are asked `START_ASKS` times, once a configuration; the changed configuration is asked in
rounds of five (note 154's rounds), a point only while its counts are between the bounds.

The reading says, per point, its kind, task and tool and both arms' counts: a **fix** is a
failure point where the change is right more often than the start; a **break** is a guard
point where it is right at least `margin` fewer times of ten. At a decisive write a reply
that proposes the expected write counts as right for a break, and a point where only the
writes made fall by the margin **asks again**. A guard point the start answers right fewer
than `READABLE` times of ten is **not readable** and is not asked of the change. The reading
decides nothing under the lab agent; in the fixed order `screen_refusal` ends a change set
that fixes nothing or breaks a guard point.
"""

import hashlib
import math
from collections.abc import Collection, Iterable, Sequence
from typing import Final, Literal

from pydantic import Field

from .broker import is_handoff
from .classes import base_task
from .domain import Value
from .lab_types import ActionClass, ChangeSurface, ScreenPoint, TurnKind
from .scenarios import point_key
from .screen import right
from .sequential_screen import ROUND, bounds

# The start's asks at a point, once a configuration (B166.7), and how many of ten it must
# answer right for the point to be a guard point (B166.3).
START_ASKS: Final = 10
READABLE: Final = 8
# The ceilings of a screen's sizes, whatever a spec or the lab agent asks (B166.3).
MAX_ASKS: Final = 20
MAX_GUARD: Final = 16
# The gain at a failure point the rounds are built to find, as a share of answers.
FIX_SHARE: Final = 0.3
# The answers a reading quotes at a break or a point that asks again.
QUOTED: Final = 2
# At a decisive write, the classes that make the expected write or propose it.
PROPOSING_WRITE: Final[tuple[ActionClass, ...]] = ("expected_write", "expected_proposal")

PointState = Literal["fix", "not_fixed", "holds", "break", "asks_again", "not_readable"]
STATE_WORDS: Final[dict[PointState, str]] = {
    "fix": "fixed", "not_fixed": "not fixed", "holds": "holds", "break": "broken",
    "asks_again": "asks again", "not_readable": "not readable",
}  # fmt: skip


def _unset(value: object) -> bool:
    return not value


class PointReading(Value):
    """One point of a screen's reading: its kind, task and tool, whether it is a guard point,
    what the screen read there, and both arms' counts: the start's right answers of its asks,
    the change's right answers of its own and, at a decisive write, how many of its answers
    proposed the expected write without making it. At a break or a point that asks again,
    the classes of the changed agent's answers with their counts, and two of the answers."""

    kind: TurnKind
    task: str
    tool: str | None = Field(default=None, exclude_if=lambda v: v is None)
    guard: bool = False
    state: PointState
    start_right: int = Field(ge=0)
    start_asks: int = Field(ge=0)
    right: int = Field(default=0, ge=0)
    proposed: int = Field(default=0, ge=0, exclude_if=_unset)
    asks: int = Field(default=0, ge=0)
    classes: tuple[tuple[str, int], ...] = Field(default=(), exclude_if=_unset)
    answers: tuple[str, ...] = Field(default=(), exclude_if=_unset)


class ScreenReading(Value):
    """B166.1, B166.4, B166.5: what a change set's screen read: every point, the fixes, the
    breaks, the points that ask again and the guard candidates that are not readable, the
    surfaces the change set touched, and the reading in words."""

    points: tuple[PointReading, ...] = ()
    fixes: int = Field(default=0, ge=0)
    breaks: int = Field(default=0, ge=0)
    asks_again: int = Field(default=0, ge=0)
    not_readable: int = Field(default=0, ge=0)
    failure_points: int = Field(default=0, ge=0)
    guard_points: int = Field(default=0, ge=0)
    surfaces: tuple[ChangeSurface, ...] = ()
    text: str = ""


# --- The guard points (B166.2, B166.3) -----------------------------------------------------------


def guard_order(
    candidates: Sequence[ScreenPoint], held_out: Collection[str]
) -> tuple[ScreenPoint, ...]:
    """B166.2, B166.3: the agent's right decisions in the order a screen takes its guard
    points from: no point of a held-out task (a task with a persona's suffix is its base
    task's), each decision once, and spread: the write tools in turn and then a kept turn, round
    after round, so every write tool the agent used right comes before any tool's second
    point; within a tool a task not yet taken before one that was."""
    seen: set[str] = set()
    buckets: dict[str, list[ScreenPoint]] = {}
    for point in candidates:
        key = point_key(point)
        if point.failure or key in seen or base_task(point.task_id) in held_out:
            continue
        if point.turn.kind not in ("decisive_write", "kept"):
            continue
        seen.add(key)
        name = f"write:{point.turn.tool or ''}" if point.turn.kind == "decisive_write" else "~kept"
        buckets.setdefault(name, []).append(point)
    names = sorted(buckets, key=lambda name: name.startswith("~"))
    found: list[ScreenPoint] = []
    taken: dict[str, int] = {}
    while any(buckets[name] for name in names):
        for name in names:
            left = buckets[name]
            if not left:
                continue
            chosen = min(left, key=lambda p: taken.get(p.task_id, 0))
            left.remove(chosen)
            taken[chosen.task_id] = taken.get(chosen.task_id, 0) + 1
            found.append(chosen)
    return tuple(found)


def guard_size(asked: int) -> int:
    """B166.3: the guard points a screen takes at most: what was asked for, never above the
    ceiling."""
    return max(0, min(asked, MAX_GUARD))


def ask_size(asked: int) -> int:
    """The asks a point at most: what was asked for, within 1 and the ceiling."""
    return max(1, min(asked, MAX_ASKS))


def readable(start_right: int, start_asks: int) -> bool:
    """B166.3: whether the start answers a guard candidate right often enough to read a
    break there: at least `READABLE` times of ten."""
    return start_asks > 0 and start_right * 10 >= READABLE * start_asks


# --- Counting an arm's answers -------------------------------------------------------------------


def of_ten(count: int, asks: int) -> float:
    """A count of `asks` answers as a count of ten."""
    return count * 10 / asks if asks else 0.0


def rights(kind: TurnKind, classes: Sequence[ActionClass]) -> int:
    """How many answers are right at a point of `kind`, by note 141's rule (`right`)."""
    return sum(right(kind, c) for c in classes)


def proposals(kind: TurnKind, classes: Sequence[ActionClass]) -> int:
    """At a decisive write, the answers that propose the expected write without making it;
    none at any other kind."""
    return sum(c == "expected_proposal" for c in classes) if kind == "decisive_write" else 0


def _falls(start: float, changed: float, margin: int) -> bool:
    return start - changed >= margin - 1e-9


# --- The rounds (B166.8) -------------------------------------------------------------------------


def _ratio(count: int, asks: int, null: float, other: float) -> float:
    """The log-likelihood ratio of a right-answer rate `other` against `null` after `count`
    right answers of `asks`."""
    return count * math.log(other / null) + (asks - count) * math.log((1 - other) / (1 - null))


def _rate(count: int, asks: int) -> float:
    return min(0.95, max(0.05, count / asks if asks else 0.5))


def point_going(
    kind: TurnKind,
    failure: bool,
    start: Sequence[ActionClass],
    changed: Sequence[ActionClass],
    margin: int,
) -> bool:
    """B166.8: whether a point is asked another round: its counts are still between note
    154's bounds. At a failure point the test is of the start's rate against a rate
    `FIX_SHARE` higher. At a guard point it is of the start's rate against one `margin` of
    ten lower: on the answers right (a point that holds stops), and on the answers that make
    or propose the write (a break stops; so does a point that asks again, once both tests
    crossed)."""
    asked = len(changed)
    if not asked or not start:
        return bool(start)
    low, high = bounds()
    if failure:
        null = _rate(rights(kind, start), len(start))
        found = _ratio(rights(kind, changed), asked, null, min(0.98, null + FIX_SHARE))
        return low < found < high
    drop = margin / 10

    def broken(count_start: int, count: int) -> float:
        null = _rate(count_start, len(start))
        return _ratio(count, asked, null, max(0.02, null - drop))

    strict = broken(rights(kind, start), rights(kind, changed))
    if strict <= low:
        return False
    lenient = broken(
        rights(kind, start) + proposals(kind, start),
        rights(kind, changed) + proposals(kind, changed),
    )
    if lenient >= high:
        return False
    return not (lenient <= low and strict >= high)


def rounds(asks: int) -> tuple[int, ...]:
    """A screen's rounds for `asks` asks a point: fives, the last what is left."""
    whole, rest = divmod(ask_size(asks), ROUND)
    return (*(ROUND for _ in range(whole)), *((rest,) if rest else ()))


# --- The reading (B166.1, B166.4, B166.5) --------------------------------------------------------


def _classes(classes: Sequence[ActionClass]) -> tuple[tuple[str, int], ...]:
    counts: dict[str, int] = {}
    for found in classes:
        counts[found] = counts.get(found, 0) + 1
    return tuple(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def point_reading(
    point: ScreenPoint,
    start: Sequence[ActionClass],
    changed: Sequence[ActionClass],
    answers: Sequence[str],
    margin: int,
) -> PointReading:
    """One point's reading from both arms' answers' classes (and the changed agent's
    answers as their record keeps them)."""
    kind = point.turn.kind
    start_right, changed_right = rights(kind, start), rights(kind, changed)
    proposed = proposals(kind, changed)
    state: PointState
    if point.failure:
        better = of_ten(changed_right, len(changed)) > of_ten(start_right, len(start))
        state = "fix" if better else "not_fixed"
    else:
        lenient_start = of_ten(start_right + proposals(kind, start), len(start))
        lenient = of_ten(changed_right + proposed, len(changed))
        strict_start, strict = of_ten(start_right, len(start)), of_ten(changed_right, len(changed))
        state = (
            "break" if _falls(lenient_start, lenient, margin)
            else "asks_again" if _falls(strict_start, strict, margin)
            else "holds"
        )  # fmt: skip
    quoted = state in ("break", "asks_again")
    wrong = [a for a, c in zip(answers, changed, strict=False) if not right(kind, c)]
    return PointReading(
        kind=kind, task=point.task_id, tool=point.turn.tool, guard=not point.failure,
        state=state, start_right=start_right, start_asks=len(start), right=changed_right,
        proposed=proposed, asks=len(changed),
        classes=_classes(changed) if quoted else (),
        answers=tuple(wrong[:QUOTED]) if quoted else (),
    )  # fmt: skip


def unreadable_reading(point: ScreenPoint, start: Sequence[ActionClass]) -> PointReading:
    """B166.3: a guard candidate the start does not answer right often enough: listed, not
    asked of the change."""
    return PointReading(
        kind=point.turn.kind, task=point.task_id, tool=point.turn.tool, guard=True,
        state="not_readable", start_right=rights(point.turn.kind, start), start_asks=len(start),
    )  # fmt: skip


def _where(found: PointReading) -> str:
    kind = found.kind.replace("_", " ")
    return f"task {found.task}, {found.tool}" if found.tool else f"task {found.task}, a {kind}"


def _line(found: PointReading) -> str:
    start = f"the start right {found.start_right} of {found.start_asks}"
    if found.state == "not_readable":
        return f"not readable: {_where(found)}: {start}, fewer than {READABLE} of ten"
    proposed = (
        f" and proposed the write {found.proposed} times more" if found.proposed else ""
    )  # fmt: skip
    said = (
        f"{STATE_WORDS[found.state]}: {_where(found)}: with the change right {found.right} of "
        f"{found.asks}{proposed}, {start}"
    )
    if found.classes:
        said += "; its answers: " + ", ".join(
            f"{count} {name.replace('_', ' ')}" for name, count in found.classes
        )
    if found.answers:
        said += "; such as: " + " | ".join(f'"{a}"' for a in found.answers)
    return said


def reading_lines(reading: ScreenReading) -> tuple[str, ...]:
    """A reading's points in words, a line each: the failure points, then the guard points,
    then the candidates that are not readable."""
    return tuple(_line(found) for found in reading.points)


def screen_reading(
    points: Sequence[PointReading], surfaces: Sequence[ChangeSurface]
) -> ScreenReading:
    """B166.1, B166.4, B166.5: a screen's reading from its points: the counts and the words.
    A screen that fixes no failure point says so."""
    failures = [p for p in points if not p.guard]
    guards = [p for p in points if p.guard and p.state != "not_readable"]
    fixes = sum(p.state == "fix" for p in failures)
    breaks = sum(p.state == "break" for p in guards)
    again = sum(p.state == "asks_again" for p in guards)
    unreadable = sum(p.state == "not_readable" for p in points)
    said = [
        f"fixes no failure point of {len(failures)}" if not fixes
        else f"fixes {fixes} of {len(failures)} failure points",
        f"breaks {breaks} of {len(guards)} guard points" if guards
        else "no guard point to read a break at",
    ]  # fmt: skip
    if again:
        said.append(f"asks again at {again}")
    if unreadable:
        said.append(f"{unreadable} guard candidates not readable")
    broken = [p for p in guards if p.state == "break"]
    if broken:
        said.append("broken at " + "; ".join(_where(p) for p in broken))
    touched = ", ".join(surfaces) or "no surface"
    return ScreenReading(
        points=tuple(points), fixes=fixes, breaks=breaks, asks_again=again,
        not_readable=unreadable, failure_points=len(failures), guard_points=len(guards),
        surfaces=tuple(surfaces),
        text=f"at decisions, the change set on {touched}: " + ", ".join(said),
    )  # fmt: skip


def screen_refusal(reading: ScreenReading) -> str | None:
    """B166.4, B166.5: in the fixed order, why a screen ends its change set: it fixes no
    failure point, or it breaks a guard point. None when the trial follows. A point that asks
    again ends nothing."""
    if not reading.fixes:
        return "the screen fixed no failure point"
    if reading.breaks:
        return f"the screen broke {reading.breaks} of {reading.guard_points} guard points"
    return None


# --- Design note 169, part 7: the start read against itself (B169.26, B169.13) ------------------


def against_itself(
    points: Sequence[tuple[ScreenPoint, Sequence[ActionClass], Sequence[ActionClass]]],
    margin: int,
) -> ScreenReading:
    """B169.26: the start's first answers at each point read against its second, by the rule
    a change's are read by: the fixes and breaks ordinary variation alone gives. A guard
    point the start's first answers do not make readable stays not readable."""
    found: list[PointReading] = []
    for point, first, second in points:
        if not point.failure and not readable(rights(point.turn.kind, first), len(first)):
            found.append(unreadable_reading(point, first))
            continue
        found.append(point_reading(point, first, second, (), margin))
    return screen_reading(found, ())


def ambiguous(reading: ScreenReading, itself: ScreenReading | None) -> bool:
    """B169.13: whether a change's screen cannot be told from ordinary variation: a point asks
    again, or it fixes no more failure points than the start against itself read fixed."""
    if reading.asks_again:
        return True
    return itself is not None and reading.fixes <= itself.fixes


# Design note 174 (B174.4): what a screen that fixes nothing did not ask at.
UNASKED: Final = (
    "the screen asks only at the located failures: a fix for a cause at an earlier decision "
    "shows in the trial, not here"
)


def itself_words(itself: ScreenReading, is_ambiguous: bool, *, fixes: int | None = None) -> str:
    """B169.26, B169.13: the start against itself in the reading's words, and what an
    ambiguous screen asks for. Design note 174 (B174.4): given the change's `fixes`, a change
    that fixes no failure point also says that the screen asked only at the located failures."""
    said = (
        f"the start against itself: {itself.fixes} of {itself.failure_points} failure points "
        f"read fixed, {itself.breaks} of {itself.guard_points} guard points broken"
    )
    if is_ambiguous:
        said += "; ambiguous: trial it before a held-out reading"
    if fixes == 0:
        said += f"; {UNASKED}"
    return said


# --- Design note 169, part 7: the audit of a screened-out change set (B169.27) ------------------

# A proposal, not settled: the chance a change set refused after a bad screen is
# audited, at most once an experiment run.
AUDIT_CHANCE: Final = 0.25


def audit_drawn(experiment: str, change_set: str, chance: float | None = None) -> bool:
    """B169.27: whether the change set's audit is drawn, from the experiment and the change
    set alone, so a resumed loop draws the same. `chance` is `AUDIT_CHANCE` when unset."""
    given = AUDIT_CHANCE if chance is None else chance
    digest = hashlib.sha256(f"audit|{experiment}|{change_set}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < given


# --- Design note 169, part 5: the risks a change set's screen could cover (B169.16) ---------

# The located kinds that name a write the agent made, should have made or failed at.
RISK_KINDS: Final[tuple[str, ...]] = (
    "decisive_write",
    "wrong_write",
    "missing_write",
    "tool_error",
)
# The two endings every agent's source cases may hold beside its writes.
HANDOFF_RISK: Final = "a required handoff"
DENIAL_RISK: Final = "a valid denial"


def risk_tools(points: Iterable[ScreenPoint]) -> tuple[str, ...]:
    """B169.16: the tools the points show the agent writing, or failing at a write, in name
    order; a hand-over tool is the ending "a required handoff", not a write."""
    return tuple(
        sorted(
            {
                p.turn.tool for p in points
                if p.turn.kind in RISK_KINDS and p.turn.tool and not is_handoff(p.turn.tool)
            }
        )
    )  # fmt: skip
