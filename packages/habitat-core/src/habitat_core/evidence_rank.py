"""Design note 167, part 6: the ranking of candidates on a source snapshot.

A candidate's score is its affected source work per 1,000 times the plausible absolute
improvement within that work, less the expected harm on other work per 1,000, divided by the
expected minutes, confirmation included. Each factor is a range and every one is shown. The
simple ranking, severity times frequency, is computed beside it so the two can be compared
(B167.20). Pure.
"""

from collections.abc import Callable, Collection, Sequence
from itertools import pairwise, product
from typing import Final, Literal, Self

from pydantic import Field, model_validator

from .claim_calibration import sign_p
from .domain import Value
from .evidence import Case, SourceSnapshot

Purpose = Literal["improve", "replicate"]
TriedOutcome = Literal["adopted", "refused", "reverted", "inconclusive"]


class Range(Value):
    low: float
    high: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.low > self.high:
            raise ValueError("a range's low is at most its high")
        return self

    @property
    def middle(self) -> float:
        return (self.low + self.high) / 2

    @property
    def text(self) -> str:
        return f"{round(self.low, 2)} to {round(self.high, 2)}"

    def overlaps(self, other: "Range") -> bool:
        return self.low <= other.high and other.low <= self.high


NONE = Range(low=0.0, high=0.0)


class Proposal(Value):
    """A candidate for the lab's next work: what it would change (`intervention`), why
    (`hypothesis`), on which work (`scope`), and its factors. `severity` is set only where
    the environment defines one. `telling` is the cheapest observation that would settle its
    place, with its minutes."""

    name: str = Field(min_length=1)
    agent: str = ""
    affected_per_1000: float = Field(ge=0)
    improvement: Range
    harm_per_1000: Range = NONE
    minutes: Range
    severity: float | None = Field(default=None, gt=0)
    intervention: str = ""
    hypothesis: str = ""
    scope: str = ""
    purpose: Purpose = "improve"
    under_sampled: bool = False
    telling: str = ""
    telling_minutes: float = Field(default=0.0, ge=0)

    @model_validator(mode="after")
    def _timed(self) -> Self:
        if self.minutes.low <= 0:
            raise ValueError("a candidate takes more than no minutes")
        return self


class Tried(Value):
    """An intervention the experiment history holds, with what it came to."""

    intervention: str
    hypothesis: str = ""
    scope: str = ""
    outcome: TriedOutcome


class Ranked(Value):
    proposal: Proposal
    score: Range

    @property
    def text(self) -> str:
        p = self.proposal
        weight = f", severity {p.severity}" if p.severity is not None else ""
        return (
            f"{p.name}: affected {p.affected_per_1000} per 1,000{weight}, improvement "
            f"{p.improvement.text}, harm {p.harm_per_1000.text}, minutes {p.minutes.text}; "
            f"score {self.score.text} a minute"
        )


class LeftOut(Value):
    name: str
    why: str


class Ranking(Value):
    """The candidates in order, those not ranked with why, the neighbours whose ranges
    overlap, the observation that would decide the first such pair, the candidates kept for
    the exploration budget, and the simple ranking's order."""

    ranked: tuple[Ranked, ...] = ()
    left_out: tuple[LeftOut, ...] = ()
    undecided: tuple[tuple[str, str], ...] = ()
    next_observation: str = ""
    explore: tuple[str, ...] = ()
    simple: tuple[str, ...] = ()


def score(proposal: Proposal) -> Range:
    """The score's range over the corners of the factors' ranges."""
    weight = proposal.severity if proposal.severity is not None else 1.0
    found = [
        (weight * proposal.affected_per_1000 * gain - harm) / minutes
        for gain, harm, minutes in product(
            (proposal.improvement.low, proposal.improvement.high),
            (proposal.harm_per_1000.low, proposal.harm_per_1000.high),
            (proposal.minutes.low, proposal.minutes.high),
        )
    ]
    return Range(low=min(found), high=max(found))


def retry_problem(proposal: Proposal, tried: Sequence[Tried]) -> str | None:
    """B167.10: why a candidate that repeats a reverted intervention is not ranked. A changed
    hypothesis, a new scope or a stated replication makes it a candidate again."""
    if proposal.purpose == "replicate" or not proposal.intervention:
        return None
    for before in tried:
        if before.outcome != "reverted" or before.intervention != proposal.intervention:
            continue
        if before.hypothesis == proposal.hypothesis and before.scope == proposal.scope:
            return (
                "the same intervention on the same hypothesis and scope was reverted: a "
                "retry needs a changed hypothesis, a new scope or replication as its purpose"
            )
    return None


def simple_order(proposals: Sequence[Proposal]) -> tuple[str, ...]:
    """Severity times frequency on the same snapshot, most first, ties in the order given."""
    return tuple(
        p.name
        for p in sorted(
            proposals,
            key=lambda p: -(p.severity if p.severity is not None else 1.0) * p.affected_per_1000,
        )
    )


def rank(proposals: Sequence[Proposal], tried: Sequence[Tried] = ()) -> Ranking:
    """B167.10, B167.20: the ranking of `proposals` against what was `tried`."""
    kept: list[Ranked] = []
    out: list[LeftOut] = []
    for proposal in proposals:
        why = retry_problem(proposal, tried)
        if why is None:
            kept.append(Ranked(proposal=proposal, score=score(proposal)))
        else:
            out.append(LeftOut(name=proposal.name, why=why))
    ranked = sorted(kept, key=lambda r: -r.score.middle)
    undecided = [(a, b) for a, b in pairwise(ranked) if a.score.overlaps(b.score)]
    telling = ""
    if undecided:
        pair = [r.proposal for r in undecided[0] if r.proposal.telling]
        if pair:
            telling = min(pair, key=lambda p: p.telling_minutes).telling
    return Ranking(
        ranked=tuple(ranked), left_out=tuple(out),
        undecided=tuple((a.proposal.name, b.proposal.name) for a, b in undecided),
        next_observation=telling,
        explore=tuple(r.proposal.name for r in ranked if r.proposal.under_sampled),
        simple=simple_order(proposals),
    )  # fmt: skip


# --- Design note 169, part 2: candidates ranked on the source snapshot --------------------------

# Proposals, not settled (note 169, "Thresholds and limits"). No verified gain exists to
# calibrate the improvement: the range is wide, so that only large differences in affected work
# decide an order.
PLAUSIBLE: Final = Range(low=0.1, high=0.5)
# The most of an agent's passing source work a change to it is taken to put at risk.
HARM_SHARE: Final = 0.1
# A loop's minutes, the check's included, when the record holds no earlier loop.
LOOP_MINUTES: Final = Range(low=60.0, high=150.0)
# The minutes of an observe of one agent when the record holds none.
OBSERVE_MINUTES: Final = 20.0
# Note 166's line: the one-sided sign test at this threshold verifies.
NOTE_166_ALPHA: Final = 0.10
# The calibrated line (note 167, part 10): the family-wise false-claim limit, one look.
CALIBRATED_LIMIT: Final = 0.05


def least_groups(alpha: float) -> int:
    """The fewest held-out groups, all won, at which the one-sided sign test reads at most
    `alpha`: the smallest a verified claim can rest on at that line."""
    n = 1
    while sign_p(n, 0) > alpha:
        n += 1
    return n


def groups_line(groups: int) -> str:
    """B169.18: what `groups` held-out groups can reach, by note 166's line and by the
    calibrated line, side by side. Note 166's decides; the calibrated is reported."""
    old, new = least_groups(NOTE_166_ALPHA), least_groups(CALIBRATED_LIMIT)
    p = sign_p(groups, 0)
    said = (
        f"note 166's line can be reached ({groups} won, none lost, p {p:.3g})"
        if groups >= old
        else f"note 166's line needs {old}: cannot reach a verified claim with {groups} "
        "held-out groups"
    )
    calibrated = (
        "the calibrated line can be reached"
        if groups >= new
        else f"the calibrated line needs {new}"
    )
    return f"{groups} held-out groups: {said}; {calibrated}"


class SourceCandidate(Value):
    """B169.18: a candidate as the source snapshot counts it: its agent and lever, the work
    keys it failed on the source, its held-out groups there, the agent's passing source work,
    and its purpose."""

    name: str = Field(min_length=1)
    agent: str = ""
    lever: str = ""
    failed_work: tuple[str, ...] = ()
    held_out_groups: int = Field(default=0, ge=0)
    passed_work: int = Field(default=0, ge=0)
    purpose: Purpose = "improve"
    # Design note 171 (B171.5): the symptom kind its diagnosis states: its hypothesis.
    mechanism: str = ""


class RevertedWork(Value):
    """B169.4: a reverted result as the retry rule reads it: the agent, the lever and the
    failed source work it was made for."""

    agent: str
    lever: str
    failed_work: tuple[str, ...]
    # Design note 171 (B171.5): the symptom kind its diagnosis stated: its hypothesis.
    mechanism: str = ""


def selected_by(keys: Collection[tuple[str, str]]) -> Callable[[Case], bool]:
    """B169.2: a class's membership at one grain: a case is in it when the class query
    selected that case itself, by its run and episode."""
    chosen = set(keys)
    return lambda case: (case.key.run, case.key.episode) in chosen


def source_candidate(
    snapshot: SourceSnapshot,
    *,
    name: str,
    agent: str,
    lever: str = "",
    chosen: Callable[[Case], bool],
    held_out_groups: int | None = None,
    purpose: Purpose = "improve",
) -> SourceCandidate:
    """B169.1, B169.2: a candidate counted on the source snapshot alone: the learning work of
    `agent` the class selects that failed, its held-out groups (the held-out work it selects,
    unless given), and the agent's passing learning work. No play of the lab's is a source
    case, so no replay changes any of it."""
    mine = [case for case in snapshot.cases if case.agent == agent]
    failed = sorted(
        {c.work.family for c in mine if c.part == "learning" and c.state == "fail" and chosen(c)}
    )
    passed = {c.work.family for c in mine if c.part == "learning" and c.state == "pass"}
    held = {c.work.family for c in mine if c.part == "held_out" and chosen(c)}
    return SourceCandidate(
        name=name, agent=agent, lever=lever, failed_work=tuple(failed),
        held_out_groups=len(held) if held_out_groups is None else held_out_groups,
        passed_work=len(passed - set(failed)), purpose=purpose,
    )  # fmt: skip


class SourceRanking(Value):
    """B169.3, B169.4, B169.18, B169.19: the ranking on the source and, per candidate, its
    line; the candidates for exploration with why; the candidates that share failed work."""

    ranking: Ranking
    lines: tuple[tuple[str, str], ...] = ()
    explore: tuple[tuple[str, str], ...] = ()
    shared: tuple[tuple[str, str, int], ...] = ()

    def line(self, name: str) -> str:
        return dict(self.lines).get(name, "")


def _scope(work: Collection[str]) -> str:
    return ",".join(sorted(work))


def rank_on_source(
    candidates: Sequence[SourceCandidate],
    *,
    work_total: int,
    minutes: Range = LOOP_MINUTES,
    observe_minutes: float = OBSERVE_MINUTES,
    reverted: Sequence[RevertedWork] = (),
) -> SourceRanking:
    """B169.3, B169.4, B169.18, B169.19: the candidates ranked by `rank`, each factor read from
    the source snapshot of `work_total` work keys. Two of one agent with the same failed work
    are one opportunity; one that repeats a reverted result is not ranked; overlapping ranges
    leave the order undecided, and the cheapest observation named is an observe of the agents
    of the undecided candidates. A candidate with fewer held-out groups than note 166's line
    needs is kept for exploration."""
    total = max(work_total, 1)
    proposals: list[Proposal] = []
    same: list[LeftOut] = []
    seen: dict[tuple[str, str], str] = {}
    for c in candidates:
        key = (c.agent, _scope(c.failed_work))
        if c.failed_work and key in seen and c.purpose != "replicate":
            same.append(LeftOut(name=c.name, why=f"the same failed work as {seen[key]}"))
            continue
        seen.setdefault(key, c.name)
        proposals.append(
            Proposal(
                name=c.name, agent=c.agent,
                affected_per_1000=round(1000 * len(c.failed_work) / total, 1),
                improvement=PLAUSIBLE,
                harm_per_1000=Range(
                    low=0.0, high=round(1000 * HARM_SHARE * c.passed_work / total, 1)
                ),
                minutes=minutes, intervention=f"{c.lever} of {c.agent}",
                hypothesis=c.mechanism, scope=_scope(c.failed_work), purpose=c.purpose,
                under_sampled=c.held_out_groups < least_groups(NOTE_166_ALPHA),
                telling=f"an observe of {c.agent}", telling_minutes=observe_minutes,
            )
        )  # fmt: skip
    tried = [
        Tried(
            intervention=f"{r.lever} of {r.agent}",
            hypothesis=r.mechanism,
            scope=_scope(r.failed_work),
            outcome="reverted",
        )
        for r in reverted
    ]
    found = rank(proposals, tried)
    undecided = {name for pair in found.undecided for name in pair}
    agents = sorted({r.proposal.agent for r in found.ranked if r.proposal.name in undecided})
    telling = (
        f"an observe of {', '.join(agents)}, about {round(observe_minutes * len(agents))} minutes"
        if agents
        else ""
    )
    found = found.model_copy(
        update={"left_out": (*found.left_out, *same), "next_observation": telling}
    )
    by_name = {c.name: c for c in candidates}
    lines: list[tuple[str, str]] = []
    for place, ranked in enumerate(found.ranked, start=1):
        c = by_name[ranked.proposal.name]
        order = "; order not decided" if c.name in undecided else ""
        # B171.5: a candidate on a reverted result's intervention and scope, ranked because
        # its hypothesis changed.
        changed = any(
            t.intervention == ranked.proposal.intervention and t.scope == ranked.proposal.scope
            and t.hypothesis != ranked.proposal.hypothesis
            for t in tried
        ) and ranked.proposal.purpose != "replicate"  # fmt: skip
        again = "; a changed hypothesis of a reverted result" if changed else ""
        lines.append(
            (c.name, f"{place}. {ranked.text}{order}{again}; {groups_line(c.held_out_groups)}")
        )
    explore = tuple(
        (r.proposal.name, groups_line(by_name[r.proposal.name].held_out_groups))
        for r in found.ranked
        if r.proposal.under_sampled
    )
    kept = [by_name[r.proposal.name] for r in found.ranked]
    shared = tuple(
        (a.name, b.name, len(set(a.failed_work) & set(b.failed_work)))
        for i, a in enumerate(kept)
        for b in kept[i + 1 :]
        if a.agent == b.agent and set(a.failed_work) & set(b.failed_work)
    )
    return SourceRanking(ranking=found, lines=tuple(lines), explore=explore, shared=shared)
