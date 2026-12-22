"""The utility people own: the expected cost of a case (design note 106). Pure.

    U(h, w) = model cost per case + w x people's minutes per case + (1 - success) x h

h, the cost of a failed case, and w, the cost of a person's minute, are human-owned values in
`constitution/utility.yaml` (design principle 1), each with a low and a high value at which the
report reads U again. People's minutes per case are the handoffs per case times
`handoff_minutes`, plus any minutes recorded for people's answers.

U is linear in h, so with w fixed each arm has the least U on at most one interval of h: its
h-range, a piece of the lower envelope of the arms' lines. A range is closed below and open
above, so the ranges tile [0, inf) without overlap. At a tie the arm cheaper just above it
wins, that is the more successful one (the smaller slope), then the name first in sorted
order; `pick` breaks ties the same way, so the pick at h is the arm whose range holds h.

The arithmetic is exact (`fractions.Fraction` on the given floats), so a tie is a tie and the
ranges meet without a gap; a range narrower than a float's resolution is no range.
"""

from collections.abc import Sequence
from fractions import Fraction
from typing import Final, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .domain import Value
from .problems import Problem, Problems
from .study_types import HRange

UTILITY_FILE: Final = "utility.yaml"
# Person-minutes per handoff: plan decision 11's assumption for an approval, until people's
# answers are timed (design note 106, decision 2).
HANDOFF_MINUTES: Final = 8.0

Line = tuple[Fraction, Fraction]  # U as a line in h: (intercept, slope)


class Weight(Value):
    """A human-owned value in euros, with the low and high values U is also read at."""

    eur: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _bracketed(self) -> Self:
        if not self.low < self.eur < self.high:
            raise ValueError(
                f"the sensitivity values must bracket the value: {self.low} < {self.eur} < "
                f"{self.high} does not hold"
            )
        return self


class UtilityManifest(Value):
    """`constitution/utility.yaml` (design note 106): the cost of a failed case h and of a
    person's minute w, and the person-minutes one handoff takes."""

    version: Literal[0]
    h: Weight
    w: Weight
    handoff_minutes: float = Field(default=HANDOFF_MINUTES, gt=0, allow_inf_nan=False)


def load_utility(data: object, file: str = UTILITY_FILE) -> UtilityManifest | Problems:
    """The utility file's parsed content as a manifest, or the problems naming each field
    (B106.2). `None` means the file is missing: a frontier run needs it."""
    if data is None:
        return (
            Problem(
                code="missing_file",
                message=f"missing {file}: a frontier run picks by the utility people own",
                file=file,
            ),
        )
    try:
        return UtilityManifest.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_field",
                message=item["msg"],
                file=file,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )


class ArmOutcome(Value):
    """One arm's estimates per case: its success rate, its model cost in euros, its handoffs,
    and the minutes recorded for people's answers."""

    arm: str = Field(min_length=1)
    success: float = Field(ge=0, le=1)
    cost: float = Field(ge=0, allow_inf_nan=False)
    handoffs: float = Field(ge=0, allow_inf_nan=False)
    minutes: float = Field(default=0.0, ge=0, allow_inf_nan=False)


class ArmUtility(Value):
    """One arm's U at (h, w), at each sensitivity value with the other weight fixed, and its
    h-range at w (design note 106 §3)."""

    arm: str
    expected: float
    at_h_low: float
    at_h_high: float
    at_w_low: float
    at_w_high: float
    h_range: HRange | None


class Pick(Value):
    """The arm with the least U at (h, w), and every arm's utility record (B106.9)."""

    arm: str
    expected: float
    arms: tuple[ArmUtility, ...]


# Inputs are taken exactly to 12 decimals: a float's own binary fraction (2^-1074 for the
# smallest) would give crossings too large for a float.
PRECISION: Final = 10**12


def _exact(value: float) -> Fraction:
    return Fraction(value).limit_denominator(PRECISION)


def _line(arm: ArmOutcome, w: float, handoff_minutes: float) -> Line:
    minutes = _exact(arm.handoffs) * _exact(handoff_minutes) + _exact(arm.minutes)
    return _exact(arm.cost) + _exact(w) * minutes, 1 - _exact(arm.success)


def _at(line: Line, h: float) -> Fraction:
    intercept, slope = line
    return intercept + slope * _exact(h)


def expected_cost(arm: ArmOutcome, *, h: float, w: float, handoff_minutes: float) -> float:
    """U(h, w) of one arm in euros per case (B106.9)."""
    return float(_at(_line(arm, w, handoff_minutes), h))


def _lines(arms: Sequence[ArmOutcome], w: float, handoff_minutes: float) -> dict[str, Line]:
    names = [arm.arm for arm in arms]
    if len(set(names)) != len(names):
        raise ValueError("arms must have distinct names")
    return {arm.arm: _line(arm, w, handoff_minutes) for arm in arms}


def _envelope(
    lines: dict[str, Line], current: str, low: Fraction
) -> tuple[tuple[str, Fraction, Fraction | None], ...]:
    """The lower envelope from `low` up, `current` cheapest there: (arm, from, to) pieces.
    The next piece's arm is the first to undercut `current`: the earliest crossing, then the
    smaller slope, then the name. Slopes fall from piece to piece, so the walk ends."""
    intercept, slope = lines[current]
    crossings = [
        ((other - intercept) / (slope - other_slope), other_slope, name)
        for name, (other, other_slope) in lines.items()
        if other_slope < slope
    ]
    if not crossings:
        return ((current, low, None),)
    at, _, after = min(crossings)
    return ((current, low, at), *_envelope(lines, after, at))


def h_ranges(
    arms: Sequence[ArmOutcome], *, w: float, handoff_minutes: float
) -> dict[str, HRange | None]:
    """For each arm, the interval of h >= 0 on which it has the least U with w fixed, or None
    when it is never the cheapest (B106.9). The ranges tile [0, inf) without overlap."""
    lines = _lines(arms, w, handoff_minutes)
    if not lines:
        return {}
    first = min(lines, key=lambda name: (*lines[name], name))
    pieces = (
        (name, float(low), None if high is None else float(high))
        for name, low, high in _envelope(lines, first, Fraction(0))
    )
    held = {
        name: HRange(low=low, high=high) for name, low, high in pieces if high is None or low < high
    }
    return {name: held.get(name) for name in lines}


def pick(arms: Sequence[ArmOutcome], utility: UtilityManifest) -> Pick:
    """The arm with the least U at the utility's (h, w), ties broken as the h-ranges break
    them, with every arm's U at each sensitivity value and its h-range (B106.9)."""
    h, w, minutes = utility.h, utility.w, utility.handoff_minutes
    lines = _lines(arms, w.eur, minutes)
    if not lines:
        raise ValueError("no arm to pick from")
    ranges = h_ranges(arms, w=w.eur, handoff_minutes=minutes)
    chosen = min(lines, key=lambda name: (_at(lines[name], h.eur), lines[name][1], name))

    def record(arm: ArmOutcome) -> ArmUtility:
        def u(at_h: float, at_w: float) -> float:
            return expected_cost(arm, h=at_h, w=at_w, handoff_minutes=minutes)

        return ArmUtility(
            arm=arm.arm,
            expected=u(h.eur, w.eur),
            at_h_low=u(h.low, w.eur),
            at_h_high=u(h.high, w.eur),
            at_w_low=u(h.eur, w.low),
            at_w_high=u(h.eur, w.high),
            h_range=ranges[arm.arm],
        )

    return Pick(
        arm=chosen,
        expected=float(_at(lines[chosen], h.eur)),
        arms=tuple(record(arm) for arm in arms),
    )
