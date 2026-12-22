"""Design note 170, part 4: affected work protected slice by slice, with a bound.

The slices a change puts at stake come from its diff (the write tools it touched), the
process graph (the visits of the processes its agent takes part in), past harms (visits a
check broke for an earlier adoption) and the plan's named risks. Each is read as preserved,
harm, hard failure or inconclusive coverage, with its counts and a one-sided bound on the
change in success. "Preserved" needs the lower bound to clear minus the slice's tolerance; a
slice with no pair is never preserved; harm and hard failures are reported apart from the
gain (B170.6, B170.15, B170.16). Pure.
"""

import math
from collections.abc import Sequence
from statistics import NormalDist
from typing import Final, Literal

from pydantic import Field

from .domain import Value
from .membership import Clause, Predicate
from .paired_stats import tango_lower

SliceSource = Literal["diff", "process", "past harm", "plan risk"]
SliceWord = Literal["preserved", "harm", "hard failure", "inconclusive coverage"]
# The one-sided level of every slice's bound (a proposal).
SLICE_ALPHA: Final = 0.05
# The drop a slice may show and still be preserved (a proposal); a hard invariant's is zero.
TOLERANCE: Final = 0.10
# The endings no change may make impossible: a required handoff and a valid denial.
HARD_RISKS: Final = {"a required handoff": "handoff", "a valid denial": "denial"}


class Slice(Value):
    """One piece of work a change puts at stake: its name, where it came from, its tolerance,
    whether it is a hard invariant, and the predicate that selects its groups (none for a
    visit of the processes, read from a check's plays)."""

    name: str
    source: SliceSource
    tolerance: float = Field(default=TOLERANCE, ge=0.0, le=1.0)
    hard: bool = False
    selects: Predicate | None = None


class SliceReading(Value):
    """B170.6, B170.16: a slice read: its word, its counts and its bound."""

    name: str
    source: SliceSource
    hard: bool = False
    reading: SliceWord
    won: int = Field(default=0, ge=0)
    lost: int = Field(default=0, ge=0)
    tied: int = Field(default=0, ge=0)
    lower: float | None = None
    upper: float | None = None
    tolerance: float = TOLERANCE
    counted: str = ""

    @property
    def text(self) -> str:
        bound = (
            f", change in success between {self.lower:+.2f} and {self.upper:+.2f}"
            if self.lower is not None and self.upper is not None else ""
        )  # fmt: skip
        hard = ", a hard invariant" if self.hard else ""
        return f"{self.name} ({self.source}{hard}): {self.reading}: {self.counted}{bound}"


def required_slices(
    *,
    tools: Sequence[str] = (),
    visits: Sequence[str] = (),
    past_harms: Sequence[str] = (),
    risks: Sequence[str] = (),
    tolerance: float = TOLERANCE,
) -> tuple[Slice, ...]:
    """B170.15: the slices of a change set, each once, in the order diff, process graph,
    past harms, plan risks; a visit of the processes that a check broke before is one slice,
    from its past harm. A risk that is an ending (a required handoff, a valid denial) is
    a hard invariant with no tolerance, selected by the ending; a risk or a touched tool that
    is a write tool is selected by the work that requires it."""
    found: dict[str, Slice] = {}

    def add(item: Slice) -> None:
        found.setdefault(item.name, item)

    for tool in tools:
        add(Slice(name=tool, source="diff", tolerance=tolerance, selects=_requires(tool)))
    for visit in visits:
        # A visit a check broke before is read as the past harm it is.
        if visit not in past_harms:
            add(Slice(name=visit, source="process", tolerance=tolerance))
    for harm in past_harms:
        add(Slice(name=harm, source="past harm", tolerance=tolerance))
    for risk in risks:
        ending = HARD_RISKS.get(risk)
        add(
            Slice(
                name=risk, source="plan risk", tolerance=0.0, hard=True,
                selects=Predicate(clauses=(Clause(feature="ending", op="eq", value=ending),)),
            )
            if ending is not None
            else Slice(name=risk, source="plan risk", tolerance=tolerance, selects=_requires(risk))
        )  # fmt: skip
    return tuple(found.values())


def _requires(tool: str) -> Predicate:
    return Predicate(clauses=(Clause(feature="requires", op="in", value=(tool,)),))


def paired(
    item: Slice, won: int, lost: int, tied: int, *, alpha: float = SLICE_ALPHA
) -> SliceReading:
    """B170.6: a slice of groups read from paired plays: a hard invariant that lost a group
    is a hard failure; an upper bound below zero is harm; a lower bound at or above minus the
    tolerance is preserved; anything else, a slice with no pair among it, is inconclusive."""
    n = won + lost + tied
    counted = f"{won} won, {lost} lost, {tied} tied of {n} groups"
    base = SliceReading(
        name=item.name, source=item.source, hard=item.hard, reading="inconclusive coverage",
        won=won, lost=lost, tied=tied, tolerance=item.tolerance, counted=counted,
    )  # fmt: skip
    if n == 0:
        return base.model_copy(update={"counted": "no pair: nothing read this work"})
    lower = tango_lower(won, lost, n, alpha)
    upper = -tango_lower(lost, won, n, alpha)
    bounded = base.model_copy(update={"lower": round(lower, 4), "upper": round(upper, 4)})
    if item.hard and lost > 0:
        return bounded.model_copy(update={"reading": "hard failure"})
    if upper < 0:
        return bounded.model_copy(update={"reading": "harm"})
    if lower >= -item.tolerance:
        return bounded.model_copy(update={"reading": "preserved"})
    return bounded


def _wilson(passed: int, played: int, z: float) -> tuple[float, float]:
    p = passed / played
    spread = z * math.sqrt(p * (1 - p) / played + z * z / (4 * played * played))
    centre = p + z * z / (2 * played)
    return (centre - spread) / (1 + z * z / played), (centre + spread) / (1 + z * z / played)


def newcombe(
    passed: int, played: int, ref_passed: int, ref_played: int, alpha: float = SLICE_ALPHA
) -> tuple[float, float]:
    """Newcombe's hybrid score interval (1998, method 10) on the difference of two
    independent proportions, changed minus reference, one-sided at `alpha` each way."""
    z = NormalDist().inv_cdf(1 - alpha)
    low1, high1 = _wilson(passed, played, z)
    low2, high2 = _wilson(ref_passed, ref_played, z)
    p1, p2 = passed / played, ref_passed / ref_played
    lower = p1 - p2 - math.sqrt((p1 - low1) ** 2 + (high2 - p2) ** 2)
    upper = p1 - p2 + math.sqrt((high1 - p1) ** 2 + (p2 - low2) ** 2)
    return lower, upper


def unpaired(
    item: Slice,
    passed: int,
    played: int,
    ref_passed: int,
    ref_played: int,
    *,
    alpha: float = SLICE_ALPHA,
) -> SliceReading:
    """B170.16: a visit of the processes read from a check's plays against the reference's,
    by Newcombe's bound. A hard invariant that failed a play the reference never failed is a
    hard failure."""
    counted = (
        f"{passed} of {played} plays with the change, {ref_passed} of {ref_played} in the reference"
    )
    base = SliceReading(
        name=item.name, source=item.source, hard=item.hard, reading="inconclusive coverage",
        tolerance=item.tolerance, counted=counted,
    )  # fmt: skip
    if played == 0 or ref_played == 0:
        return base.model_copy(update={"counted": "no play: nothing read this visit"})
    lower, upper = newcombe(passed, played, ref_passed, ref_played, alpha)
    bounded = base.model_copy(update={"lower": round(lower, 4), "upper": round(upper, 4)})
    if item.hard and passed < played and ref_passed == ref_played:
        return bounded.model_copy(update={"reading": "hard failure"})
    if upper < 0:
        return bounded.model_copy(update={"reading": "harm"})
    if lower >= -item.tolerance:
        return bounded.model_copy(update={"reading": "preserved"})
    return bounded


def not_selectable(item: Slice, missing: str) -> SliceReading:
    """B170.6: a slice no feature of the table selects: inconclusive coverage, saying which
    feature the environment does not state."""
    return SliceReading(
        name=item.name, source=item.source, hard=item.hard, reading="inconclusive coverage",
        tolerance=item.tolerance,
        counted=f"no group can be selected: the environment does not state {missing}",
    )  # fmt: skip


def unreadable(item: Slice) -> SliceReading:
    """B170.16: a visit of the processes the end check's plays could not read against the
    reference (note 162's readable): inconclusive coverage, never "preserved"."""
    return SliceReading(
        name=item.name, source=item.source, hard=item.hard, reading="inconclusive coverage",
        tolerance=item.tolerance,
        counted="the end check's plays could not read this visit against the reference",
    )  # fmt: skip
