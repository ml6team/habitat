"""Design note 157 §3 and §5: sets of plays of a layout read visit by visit.

A play is every journey of a layout played once with one configuration. A visit is a journey's
scenario and a store (`scenario/store`). Its passes over a set of plays carry a Wilson 95%
interval; two sets compare by a one-sided Fisher exact test in each direction, and each visit
reads one of four words: broken or fixed at p < 0.05, else unchanged when the two rates are less
than 0.2 apart, else unclear.
"""

from collections.abc import Sequence
from math import comb, sqrt

from .lab_types import JourneyRecord, VisitPasses, VisitVerdict, VisitWord

# The normal quantile of a two-sided 95% interval.
Z = 1.959964
# Broken and fixed: one-sided Fisher exact p below this.
SIGNIFICANT = 0.05
# Unchanged: the two rates less than this apart.
SAME = 0.2

Plays = Sequence[Sequence[JourneyRecord]]


def wilson(passes: int, n: int) -> tuple[float, float]:
    """The Wilson score 95% interval of `passes` of `n`; (0, 1) with no play."""
    if n <= 0:
        return (0.0, 1.0)
    p = passes / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return (max(0.0, centre - half), min(1.0, centre + half))


def fisher_higher(a: int, n1: int, b: int, n2: int) -> float:
    """One-sided Fisher exact p that the second arm passes more often: P(it passes at least
    `b` of `n2` | the margins), hypergeometric. 1 when either arm has no play."""
    if n1 <= 0 or n2 <= 0:
        return 1.0
    total, passed = n1 + n2, a + b
    found = sum(comb(n2, x) * comb(n1, passed - x) for x in range(b, min(passed, n2) + 1))
    return min(1.0, found / comb(total, passed))


def fisher_lower(a: int, n1: int, b: int, n2: int) -> float:
    """One-sided Fisher exact p that the second arm passes less often: the same test on the
    failures."""
    return fisher_higher(n1 - a, n1, n2 - b, n2)


def _visits(plays: Plays) -> dict[str, list[bool]]:
    """Each visit's outcomes over the plays, in the order the visits first appear."""
    found: dict[str, list[bool]] = {}
    for play in plays:
        for journey in play:
            for visit in journey.visits:
                found.setdefault(f"{journey.scenario}/{visit.store}", []).append(
                    visit.outcome == "pass"
                )
    return found


def visit_passes(plays: Plays) -> tuple[VisitPasses, ...]:
    """B157.19: each visit's passes over the plays it was played in, with its interval."""
    found: list[VisitPasses] = []
    for visit, outcomes in _visits(plays).items():
        low, high = wilson(sum(outcomes), len(outcomes))
        found.append(
            VisitPasses(visit=visit, passes=sum(outcomes), plays=len(outcomes), low=low, high=high)
        )
    return tuple(found)


def play_range(plays: Plays) -> tuple[int, int, int]:
    """Design note 157 §5: the fewest and most visits a play passed, and the most visits a play
    held: (0, 0, 0) with no play."""
    passed = [sum(v.outcome == "pass" for j in play for v in j.visits) for play in plays]
    held = [sum(len(j.visits) for j in play) for play in plays]
    if not passed:
        return (0, 0, 0)
    return (min(passed), max(passed), max(held))


def verdict_word(before: int, n: int, after: int, m: int) -> tuple[VisitWord, float, float]:
    """B157.19: one visit's word and both one-sided p values, `after` of `m` against `before`
    of `n`."""
    lower = fisher_lower(before, n, after, m)
    higher = fisher_higher(before, n, after, m)
    if lower < SIGNIFICANT:
        word: VisitWord = "broken"
    elif higher < SIGNIFICANT:
        word = "fixed"
    elif n > 0 and m > 0 and abs(after / m - before / n) < SAME:
        word = "unchanged"
    else:
        word = "unclear"
    return word, lower, higher


def visit_verdicts(before: Plays, after: Plays) -> tuple[VisitVerdict, ...]:
    """B157.19: each visit both sets played, read in the earlier set's order."""
    earlier, later = _visits(before), _visits(after)
    found: list[VisitVerdict] = []
    for visit, outcomes in earlier.items():
        theirs = later.get(visit)
        if not theirs:
            continue
        word, lower, higher = verdict_word(sum(outcomes), len(outcomes), sum(theirs), len(theirs))
        found.append(
            VisitVerdict(
                visit=visit, before=sum(outcomes), before_plays=len(outcomes), after=sum(theirs),
                after_plays=len(theirs), verdict=word, p_lower=lower, p_higher=higher,
            )
        )  # fmt: skip
    return tuple(found)


def can_read_broken(before: int, n: int, m: int) -> bool:
    """Design note 162 §2 (B162.1, B162.2): whether some reading of `m` plays is broken
    against `before` of `n`: the most extreme one, no play passed."""
    return n > 0 and m > 0 and fisher_lower(before, n, 0, m) < SIGNIFICANT


def smallest_reference(m: int, most: int = 10) -> int | None:
    """B162.1: the fewest reference plays against which `m` plays can read a visit broken (a
    visit the reference passed every time); none up to `most`."""
    return next((n for n in range(1, most + 1) if can_read_broken(n, n, m)), None)


def could_change(before: int, n: int, after: int, played: int, m: int) -> bool:
    """Design note 162 §4 (B162.12): whether a visit that passed `after` of the `played` plays
    so far could still read otherwise once all `m` are played: broken where it is not now, or
    no longer broken where it is. False once every completion reads as the plays so far do."""
    left = m - played
    if left <= 0:
        return False
    now = played > 0 and fisher_lower(before, n, after, played) < SIGNIFICANT
    worst = fisher_lower(before, n, after, m) < SIGNIFICANT
    best = fisher_lower(before, n, after + left, m) < SIGNIFICANT
    return not (now == worst == best)


def may_read_broken(before: int, n: int, want: int, m: int) -> bool:
    """Design note 162, the amendment of 14 Dec 2026 (B162.23): whether a visit that passed
    `before` of the reference's `n` plays so far could be readable by `m` plays once the
    reference has `want`: with every play it lacks passed. With none lacking it is
    `can_read_broken`."""
    lacking = max(want - n, 0)
    return can_read_broken(before + lacking, n + lacking, m)


def readable_scenarios(reference: Plays, m: int, want: int = 0) -> tuple[str, ...]:
    """B162.21, B162.23: the scenarios a check of `m` plays is to play, in the reference's
    order: those that hold a visit the check could read broken, or could once the reference
    has `want` plays. None when no visit is readable (B162.22)."""
    found: dict[str, None] = {}
    for visit, outcomes in _visits(reference).items():
        if may_read_broken(sum(outcomes), len(outcomes), want, m):
            found.setdefault(visit.partition("/")[0])
    return tuple(found)


def check_verdicts(
    before: Plays, after: Plays, m: int, *, whole: bool = False
) -> tuple[VisitVerdict, ...]:
    """Design note 162 §2 (B162.2): a check's verdicts: each visit as `visit_verdicts` reads
    it, but a visit whose reference count lets no reading of the check's `m` plays be broken
    is "not readable", never "unchanged". With `whole` (B162.21), a visit of the reference
    that is not readable and was not played is named too, "not readable" with no play; a
    withdrawal's repeat reads without it and names only what it played (B162.24)."""
    played = {v.visit: v for v in visit_verdicts(before, after)}
    found: list[VisitVerdict] = []
    for visit, outcomes in _visits(before).items():
        verdict = played.get(visit)
        readable = can_read_broken(sum(outcomes), len(outcomes), m)
        if verdict is None:
            if whole and not readable:
                found.append(
                    VisitVerdict(
                        visit=visit, before=sum(outcomes), before_plays=len(outcomes), after=0,
                        after_plays=0, verdict="not_readable", p_lower=1.0, p_higher=1.0,
                        readable=False,
                    )
                )  # fmt: skip
        elif readable:
            found.append(verdict)
        else:
            found.append(verdict.model_copy(update={"verdict": "not_readable", "readable": False}))
    return tuple(found)


def check_line(verdicts: Sequence[VisitVerdict]) -> str:
    """B162.2: a check's line leads with what it could read: "5 of 7 visits readable; none
    broken"."""
    readable = [v for v in verdicts if v.readable]
    broken = [v for v in readable if v.verdict == "broken"]
    said = f"{len(broken)} broken" if broken else "none broken"
    return f"{len(readable)} of {len(verdicts)} visits readable; {said}"


def broken_visits(
    verdicts: Sequence[VisitVerdict], already: Sequence[VisitVerdict] = ()
) -> tuple[VisitVerdict, ...]:
    """Design note 157 §3 (B157.15, B157.16): the visits read broken, but those `already`
    read broken (the loop's start against the same reference)."""
    before = {v.visit for v in already if v.verdict == "broken"}
    return tuple(v for v in verdicts if v.verdict == "broken" and v.visit not in before)


def learning_shows(verdicts: Sequence[VisitVerdict]) -> tuple[str, ...]:
    """B157.21: the visits learning shows at: those fixed, and none when any is broken."""
    if any(v.verdict == "broken" for v in verdicts):
        return ()
    return tuple(v.visit for v in verdicts if v.verdict == "fixed")


def p_words(p: float) -> str:
    """A p value as the record's words say it: two places, three below 0.01."""
    return f"p {p:.3f}" if p < 0.01 else f"p {p:.2f}"


def verdict_words(verdict: VisitVerdict) -> str:
    """One visit's comparison in words: "0 of 3 against 10 of 13 (broken, p 0.04 lower)"."""
    after = f"{verdict.after} of {verdict.after_plays}"
    said = f"{after} against {verdict.before} of {verdict.before_plays}"
    if verdict.verdict == "broken":
        return f"{said} (broken, {p_words(verdict.p_lower)} lower)"
    if verdict.verdict == "fixed":
        return f"{said} (fixed, {p_words(verdict.p_higher)} higher)"
    return f"{said} ({verdict.verdict.replace('_', ' ')})"
