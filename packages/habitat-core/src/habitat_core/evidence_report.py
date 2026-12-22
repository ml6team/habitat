"""Design note 167, part 9: what a report may say.

Three small rules. Coverage is by risk: a guard that holds says nothing of a risk it did not
guard (B167.24). The tokens an experiment's moves recorded are reconciled with the tokens of
its model calls, work performed apart from evidence read from the record (B167.25). And a
gain is called verified only on held-out groups no experiment used before, under a covering
check; anything else is exploratory, and no evidence is not evidence of no effect (B167.26).
Pure.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import Field

from .domain import Value

ClaimKind = Literal["verified", "exploratory", "no evidence"]


class Coverage(Value):
    """The risks a change puts at stake, those a guard that held covers, and those nothing
    guarded."""

    covered: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()

    @property
    def preserved(self) -> bool:
        """Only a change whose every risk was guarded may be reported as preserving them."""
        return not self.missing

    @property
    def text(self) -> str:
        if self.preserved:
            return f"every named risk guarded: {', '.join(self.covered) or 'none named'}"
        return (
            f"guards hold at {', '.join(self.covered) or 'no named risk'}; not covered, and "
            f"not shown preserved: {', '.join(self.missing)}"
        )


def coverage(risks: Sequence[str], guards: Mapping[str, int]) -> Coverage:
    """B167.24: `risks` against the guard points that held, by the risk each guards."""
    return Coverage(
        covered=tuple(r for r in risks if guards.get(r, 0) > 0),
        missing=tuple(r for r in risks if guards.get(r, 0) == 0),
    )


class Reconciliation(Value):
    """B167.25: an experiment's tokens by its moves and by its model calls. `reused` is
    evidence read from the record, which a move counted and no call made here. `outside` are
    calls no move holds: control's checks among them (`checks`)."""

    move_tokens: int = Field(ge=0)
    reused: int = Field(ge=0)
    call_tokens: int = Field(ge=0)
    checks: int = Field(default=0, ge=0)

    @property
    def performed(self) -> int:
        return self.move_tokens - self.reused

    @property
    def outside(self) -> int:
        """Tokens of calls that are in no move and no check: retries, late calls, the
        customers' and judges' calls a move's count left out."""
        return max(self.call_tokens - self.performed - self.checks, 0)

    @property
    def excess_percent(self) -> int:
        return round(100 * (self.call_tokens - self.move_tokens) / self.move_tokens) if (
            self.move_tokens
        ) else 0  # fmt: skip

    @property
    def text(self) -> str:
        return (
            f"moves {self.move_tokens} tokens ({self.performed} performed, {self.reused} read "
            f"from the record); model calls {self.call_tokens} ({self.checks} in checks, "
            f"{self.outside} in no move): the calls are {self.excess_percent}% above the moves"
        )


class Claim(Value):
    kind: ClaimKind
    points: float = 0.0
    verified_points: float = 0.0
    why: str = ""

    @property
    def text(self) -> str:
        return f"{self.kind}: {self.why}" if self.why else self.kind


def claim(points: float, groups: int, used_before: int, covering_check: bool) -> Claim:
    """B167.26: what a held-out result may be called. Verified needs groups no experiment
    used before and a covering check; with neither play nor group there is no evidence."""
    if groups == 0:
        return Claim(
            kind="no evidence",
            why="nothing was measured: zero verified credit is not evidence of zero effect",
        )
    lacks: list[str] = []
    if used_before:
        lacks.append(f"{used_before} of {groups} held-out groups were used before")
    if not covering_check:
        lacks.append("no check of the processes covered it")
    if lacks:
        return Claim(kind="exploratory", points=points, why="; ".join(lacks))
    return Claim(kind="verified", points=points, verified_points=points)
