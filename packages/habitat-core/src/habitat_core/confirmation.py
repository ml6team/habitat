"""Design note 170, parts 1, 3, 4 and 6: one registered confirmation an experiment run.

Control registers, before any play, everything a claim depends on: the parent and the
candidate by digest, the workload, the membership predicate, the fresh groups drawn, the
outcome, the tolerances, the seeds and each group's first arm, the cap, one terminal look, the
family and the design. The reading pairs both arms group by group, aggregates within a group,
and tests the untied groups by the exact one-sided sign test at the registered threshold,
which holds the family-wise false-claim limit for every number of untied groups up to the
cap. Note 166's line is read beside it on the same groups; neither replaces the other. Pure.
"""

import hashlib
from collections.abc import Mapping, Sequence
from typing import Final, Literal

from pydantic import Field

from .canonical import canonical_json, sha256_hex
from .claim_calibration import (
    DETECTION_TARGET,
    FALSE_CLAIM_LIMIT,
    crossing,
    family_rate,
    sign_p,
    thresholds,
)
from .domain import Value
from .evidence import EvaluationRegister
from .membership import FeatureValue, Predicate, members
from .paired_stats import holm, tango_lower
from .protection import SliceReading

ConfirmClaim = Literal[
    "confirmed", "not confirmed", "insufficient evidence", "stopped before its look", "withdrawn"
]
Arm = Literal["change", "start"]
GroupState = Literal["won", "lost", "tied", "missing"]
# Note 166's line, read beside the registered threshold on the same groups.
NOTE_166_ALPHA: Final = 0.10
STOPPING_RULE: Final = "one terminal look"
OUTCOME: Final = (
    "a visit passed by the grader: pass is a success; fail and tamper are failures; "
    "ungradable is unknown and counts for neither arm"
)
UNKNOWN: Final = frozenset({"ungradable"})
# How far the design searches for a cap that would meet the detection target.
SEARCH_TO: Final = 64
NOT_ADDED: Final = "per-loop gains are not added into a claim"


# --- The design: a threshold for every number of untied groups up to the cap ------------------


def registered_threshold(
    cap: int, *, family: int = 1, limit: float = FALSE_CLAIM_LIMIT
) -> float | None:
    """B170.8: the largest sign-test threshold whose family-wise false-claim rate is within
    `limit` at one look, whatever the number of untied groups from 1 to `cap` turns out to
    be. Ties are not known in advance, so a threshold calibrated for the cap alone would not
    hold at fewer untied groups."""
    best: float | None = None
    for alpha in thresholds(cap):
        worst = max(family_rate(crossing([m], alpha), family) for m in range(1, cap + 1))
        if worst > limit:
            break
        best = alpha
    return best


def least_to_claim(alpha: float | None) -> int | None:
    """The fewest groups, all won, that cross `alpha`; none when nothing can."""
    if alpha is None:
        return None
    n = 1
    while sign_p(n, 0) > alpha:
        n += 1
        if n > SEARCH_TO:
            return None
    return n


class ConfirmDesign(Value):
    """B170.8, B170.11: the registered threshold for `groups` and `family`, its worst
    false-claim rate over the untied counts, its detection of a change that wins `effect_win`
    of untied groups (every group untied), whether that meets the target, the cap that would,
    and note 166's line beside."""

    groups: int = Field(ge=0)
    family: int = Field(default=1, ge=1)
    limit: float = FALSE_CLAIM_LIMIT
    effect_win: float
    alpha: float | None
    false_claim: float = 0.0
    detection: float = 0.0
    target: float = DETECTION_TARGET
    meets_at: int | None = None
    least: int | None = None

    @property
    def sufficient(self) -> bool:
        return self.alpha is not None and self.detection >= self.target

    @property
    def text(self) -> str:
        if self.alpha is None:
            return (
                f"{self.groups} fresh groups, {self.family} finalist: no threshold keeps the "
                f"false-claim rate within {self.limit:.0%}: insufficient evidence"
            )
        said = (
            f"{self.groups} fresh groups, {self.family} finalist, one look: threshold "
            f"{self.alpha:.4f}, false-claim rate at most {self.false_claim:.2%} whatever the "
            f"ties, detection {self.detection:.0%} of a change that wins "
            f"{self.effect_win:.0%} of untied groups; note 166's line beside: "
            f"{NOTE_166_ALPHA:g} a look, uncalibrated"
        )
        if self.sufficient:
            return said
        meets = (
            f"; {self.meets_at} groups would meet it" if self.meets_at is not None
            else f"; no cap up to {SEARCH_TO} groups meets it"
        )  # fmt: skip
        return f"{said}: below the {self.target:.0%} target{meets}; the threshold is not relaxed"


def _detection(groups: int, alpha: float, effect_win: float) -> float:
    return crossing([groups], alpha, effect_win) if groups else 0.0


def confirm_design(
    groups: int,
    *,
    effect_win: float,
    family: int = 1,
    limit: float = FALSE_CLAIM_LIMIT,
    target: float = DETECTION_TARGET,
) -> ConfirmDesign:
    """B170.8: the design of one look at `groups` fresh groups."""
    alpha = registered_threshold(groups, family=family, limit=limit) if groups else None
    if alpha is None:
        return ConfirmDesign(
            groups=groups, family=family, limit=limit, effect_win=effect_win, alpha=None,
            target=target,
        )  # fmt: skip
    worst = max(family_rate(crossing([m], alpha), family) for m in range(1, groups + 1))
    detection = _detection(groups, alpha, effect_win)
    meets: int | None = None
    if detection < target:
        for cap in range(groups + 1, SEARCH_TO + 1):
            found = registered_threshold(cap, family=family, limit=limit)
            if found is not None and _detection(cap, found, effect_win) >= target:
                meets = cap
                break
    return ConfirmDesign(
        groups=groups, family=family, limit=limit, effect_win=effect_win, alpha=alpha,
        false_claim=worst, detection=detection, target=target, meets_at=meets,
        least=least_to_claim(alpha),
    )  # fmt: skip


# --- The registration (part 1) ------------------------------------------------------------------


class GroupSeeds(Value):
    """B170.13: a group's customer seeds, the same in both arms, and which arm plays first."""

    group: str
    seeds: tuple[int, ...]
    first: Arm


class Tolerance(Value):
    slice: str
    tolerance: float
    hard: bool = False


class ConfirmationRegistration(Value):
    """B170.11: everything a claim depends on, recorded before any play."""

    experiment: str
    experiment_run: int = Field(ge=1)
    parent: str
    candidate: str
    environment: str = ""
    agents: tuple[str, ...]
    departments: tuple[str, ...] = ()
    predicate: Predicate
    predicate_digest: str
    unit: str = "group"
    manifest: tuple[str, ...] = ()
    manifest_digest: str = ""
    outcome: str = OUTCOME
    tolerances: tuple[Tolerance, ...] = ()
    seeds: tuple[GroupSeeds, ...] = ()
    cap: int = Field(ge=1)
    plays: int = Field(default=1, ge=1)
    stopping: str = STOPPING_RULE
    family: tuple[str, ...] = ()
    design: ConfirmDesign
    draw_seed: int = 0
    fresh: int = Field(default=0, ge=0)
    # Why nothing will be played (a pool too small to claim, B170.3); empty when it is.
    insufficient: str = ""

    @property
    def digest(self) -> str:
        return "sha256:" + sha256_hex(canonical_json(self.model_dump(mode="json")))


def draw_seed(experiment: str, experiment_run: int) -> int:
    """B170.12: the draw's seed, a function of the experiment and its experiment run."""
    digest = hashlib.sha256(f"confirm|{experiment}|{experiment_run}".encode()).hexdigest()
    return int(digest[:12], 16)


def _order(seed: int, group: str) -> str:
    return hashlib.sha256(f"{seed}|{group}".encode()).hexdigest()


def first_arm(seed: int, group: str) -> Arm:
    """B170.13: which arm plays a group first, drawn from the registration's seed."""
    return "change" if int(_order(seed, f"first|{group}")[:8], 16) % 2 == 0 else "start"


def fresh_groups(held_out: Sequence[str], register: EvaluationRegister) -> tuple[str, ...]:
    """B170.1: the held-out groups no experiment in the record used."""
    used = {g.group for g in register.groups if g.uses}
    return tuple(sorted({g for g in held_out if g not in used}))


def draw(fresh: Sequence[str], cap: int, seed: int) -> tuple[str, ...]:
    """B170.12: up to `cap` of the fresh groups, in an order the seed alone decides."""
    return tuple(sorted(set(fresh), key=lambda g: _order(seed, g))[:cap])


def register_confirmation(
    *,
    experiment: str,
    experiment_run: int,
    parent: str,
    candidate: str,
    agents: Sequence[str],
    predicate: Predicate,
    features: Mapping[str, Mapping[str, FeatureValue]],
    register: EvaluationRegister,
    cap: int,
    plays: int = 1,
    effect_win: float = 0.8,
    tolerances: Sequence[Tolerance] = (),
    environment: str = "",
    departments: Sequence[str] = (),
) -> ConfirmationRegistration:
    """B170.1, B170.3, B170.11 to B170.13: the registration. The members are the groups of
    the feature table the predicate selects; the fresh ones are those the register shows no
    use of; up to `cap` of them are drawn. A pool that cannot cross the registered threshold
    with every group won is registered as insufficient, with an empty manifest: nothing is
    played and no fresh group is spent."""
    seed = draw_seed(experiment, experiment_run)
    fresh = fresh_groups(members(predicate, features), register)
    drawn = draw(fresh, cap, seed)
    design = confirm_design(len(drawn), effect_win=effect_win)
    least = least_to_claim(registered_threshold(max(cap, 1)))
    insufficient = ""
    if design.alpha is None or (design.least is not None and len(drawn) < design.least):
        insufficient = (
            f"{len(drawn)} fresh groups: the calibrated line needs {least or '?'} even if every "
            "one is won"
        )
        drawn = ()
    manifest_digest = "sha256:" + sha256_hex(canonical_json(list(drawn)))
    return ConfirmationRegistration(
        experiment=experiment, experiment_run=experiment_run, parent=parent,
        candidate=candidate, environment=environment, agents=tuple(agents),
        departments=tuple(departments), predicate=predicate,
        predicate_digest=predicate.digest, manifest=drawn, manifest_digest=manifest_digest,
        tolerances=tuple(tolerances),
        seeds=tuple(
            GroupSeeds(group=g, seeds=tuple(range(1, plays + 1)), first=first_arm(seed, g))
            for g in drawn
        ),
        cap=cap, plays=plays, family=(candidate,), design=design, draw_seed=seed,
        fresh=len(fresh), insufficient=insufficient,
    )  # fmt: skip


def confirmation_problem(
    asked: ConfirmationRegistration,
    registered: Sequence[ConfirmationRegistration],
    read: Sequence[str] = (),
) -> str | None:
    """B170.4, B170.5: why a confirmation may not be played: another finalist was registered
    in the same experiment run, its registration changed since it was recorded, or it was
    read already. None when it may (registered and not read, or not yet registered)."""
    mine = [r for r in registered if r.experiment_run == asked.experiment_run]
    if not mine:
        return None
    recorded = mine[0]
    if recorded.candidate != asked.candidate:
        return (
            f"one finalist an experiment run: experiment run {asked.experiment_run} registered "
            f"{recorded.candidate[:19]}… already"
        )
    if recorded.digest != asked.digest:
        return (
            f"its registration has changed since it was recorded as {recorded.digest[:19]}…: a "
            "confirmation is played only under its registration"
        )
    if recorded.digest in read:
        return f"one terminal look: {recorded.digest[:19]}… was read already"
    return None


# --- The reading (part 3) -------------------------------------------------------------------------


class GroupOutcome(Value):
    """B170.13: one group's plays aggregated: its known pairs and each arm's passes on them."""

    group: str
    state: GroupState
    pairs: int = Field(ge=0)
    change_passed: int = Field(default=0, ge=0)
    start_passed: int = Field(default=0, ge=0)


def group_outcome(group: str, change: Sequence[str], start: Sequence[str]) -> GroupOutcome:
    """B170.10, B170.13: the replicates whose outcome both arms know, paired by replicate; a
    group is won when the change passed more of them, lost when fewer, tied otherwise, and
    missing with no known pair."""
    known = [
        (a == "pass", b == "pass")
        for a, b in zip(change, start, strict=False)
        if a not in UNKNOWN and b not in UNKNOWN
    ]
    if not known:
        return GroupOutcome(group=group, state="missing", pairs=0)
    mine = sum(a for a, _ in known)
    theirs = sum(b for _, b in known)
    state: GroupState = "won" if mine > theirs else "lost" if mine < theirs else "tied"
    return GroupOutcome(
        group=group, state=state, pairs=len(known), change_passed=mine, start_passed=theirs
    )


class ConfirmationReading(Value):
    """B170.14: the reading: the groups won, lost, tied and missing, the sign test, the
    registered threshold after Holm, Tango's bound, note 166's line beside, the gain, the
    slices, and the claim."""

    registration: str
    won: int = Field(ge=0)
    lost: int = Field(ge=0)
    tied: int = Field(ge=0)
    missing: int = Field(ge=0)
    p: float
    adjusted: float
    threshold: float | None
    lower: float | None = None
    note_166: bool = False
    gain_points: float = 0.0
    claim: ConfirmClaim
    slices: tuple[SliceReading, ...] = ()
    why: str = ""

    @property
    def groups(self) -> int:
        return self.won + self.lost + self.tied + self.missing

    @property
    def text(self) -> str:
        threshold = f"{self.threshold:.3g}" if self.threshold is not None else "none"
        said = (
            f"registered confirmation: {self.won} won, {self.lost} lost, {self.tied} tied of "
            f"{self.groups} fresh groups"
            + (f" ({self.missing} with no known pair)" if self.missing else "")
            + f", p {self.p:.3g} against {threshold}: {self.claim}"
            + (f" ({self.why})" if self.why else "")
        )
        verdict = "would verify" if self.note_166 else "would not"
        beside = (
            f"note 166's line on the same groups: {verdict}"
            f" (p {self.p:.3g} {'≤' if self.note_166 else '>'} {NOTE_166_ALPHA:g})"
        )
        return f"{said}; {beside}"


def read_confirmation(
    registration: ConfirmationRegistration,
    outcomes: Sequence[GroupOutcome],
    *,
    slices: Sequence[SliceReading] = (),
    others: Mapping[str, float] | None = None,
) -> ConfirmationReading:
    """B170.10, B170.14: the one look. `others` are the family's other finalists' p-values
    (none: a family of one). Too few groups with a known pair to cross the threshold is
    insufficient evidence; a registration that was insufficient reads so."""
    won = sum(1 for o in outcomes if o.state == "won")
    lost = sum(1 for o in outcomes if o.state == "lost")
    tied = sum(1 for o in outcomes if o.state == "tied")
    missing = sum(1 for o in outcomes if o.state == "missing")
    p = sign_p(won, lost)
    family = {registration.candidate: p, **(others or {})}
    adjusted = holm(family, registration.design.alpha or 0.0).adjusted[registration.candidate]
    threshold = registration.design.alpha
    known = won + lost + tied
    pairs = sum(o.pairs for o in outcomes if o.state != "missing")
    change = sum(o.change_passed for o in outcomes)
    start = sum(o.start_passed for o in outcomes)
    gain = round(100 * (change - start) / pairs, 2) if pairs else 0.0
    claim: ConfirmClaim
    why = ""
    least = registration.design.least
    if registration.insufficient:
        claim, why = "insufficient evidence", registration.insufficient
    elif least is None or known < least:
        claim = "insufficient evidence"
        why = f"{known} groups with a known pair: the registered line needs {least or '?'}"
    elif threshold is not None and adjusted <= threshold:
        claim = "confirmed"
    else:
        claim = "not confirmed"
    return ConfirmationReading(
        registration=registration.digest, won=won, lost=lost, tied=tied, missing=missing, p=p,
        adjusted=adjusted, threshold=threshold,
        lower=round(tango_lower(won, lost, known, 0.05), 4) if known else None,
        note_166=known > 0 and p <= NOTE_166_ALPHA, gain_points=gain, claim=claim,
        slices=tuple(slices), why=why,
    )  # fmt: skip


# --- The claim as the configuration in effect leaves it (parts 4 and 6) --------------------------


class ClaimState(Value):
    claim: ConfirmClaim
    why: str = ""

    @property
    def text(self) -> str:
        return f"{self.claim}: {self.why}" if self.why else self.claim


def claim_state(
    registration: ConfirmationRegistration,
    reading: ConfirmationReading | None,
    in_effect: str,
    *,
    ended: bool,
) -> ClaimState | None:
    """B170.7, B170.10: a confirmation's claim now: stopped before its look when its
    experiment ended with no reading; withdrawn when the configuration it confirmed is no
    longer in effect; otherwise its reading's. None while its look is still to come."""
    if reading is None:
        return (
            ClaimState(
                claim="stopped before its look",
                why="the experiment ended after the registration and before the reading",
            )
            if ended
            else None
        )
    if registration.candidate != in_effect:
        return ClaimState(
            claim="withdrawn", why="the configuration confirmed is no longer in effect"
        )
    return ClaimState(claim=reading.claim, why=reading.why)


class Accounted(Value):
    """B170.21: the claim's gain: the confirmation's, never the loops' sum."""

    gain_points: float
    loops_sum: float
    text: str


def accounted(loop_gains: Sequence[float], reading: ConfirmationReading | None) -> Accounted:
    """B170.21: a claim is made of the one measurement; the loops' gains are shown beside,
    on their own classes, and not added into it."""
    summed = round(sum(loop_gains), 2)
    if reading is None or reading.claim != "confirmed":
        said = (
            f"no confirmed claim; the learning loops gained {summed:g} points on their own "
            f"classes, and {NOT_ADDED}"
        )
        return Accounted(gain_points=0.0, loops_sum=summed, text=said)
    return Accounted(
        gain_points=reading.gain_points, loops_sum=summed,
        text=(
            f"confirmed gain {reading.gain_points:g} points on the registered workload; the "
            f"learning loops gained {summed:g} points on their own classes, and {NOT_ADDED}"
        ),
    )  # fmt: skip
