"""Design note 173, experiment C: one historical change split into its context package and its
tool-visibility setting, each played alone, together and not at all, on matched learning
opportunities, with the arm without the change played twice to read the serving noise.

Pure: the arms, the learning tasks by family, the pilot that prices the design, the cap the
pilot allows once the check's minutes are reserved, the readings and the stop. The shell
(`habitat_control.shell.lab_mechanism`) plays and records.

Everything C plays is learning work, read after every round: its readings are exploratory and
never a verified gain (note 166). The lines are note 166's (0.10) and the registered one of
note 170 at 12 groups (0.0352), side by side; C is settled only when each component's
contrast passes both.
"""

from collections.abc import Mapping, Sequence
from math import comb, floor
from typing import Final, Literal

from pydantic import Field

from .domain import Value
from .lab_types import LabConfig, VisitRecord, VisitTarget

Arm = Literal["unchanged", "unchanged again", "context alone", "setting alone", "both"]
ARMS: Final[tuple[Arm, ...]] = (
    "unchanged", "unchanged again", "context alone", "setting alone", "both",
)  # fmt: skip
COMPONENTS: Final[tuple[Arm, ...]] = ("context alone", "setting alone", "both")
Family = Literal["handoff", "denial", "writes", "recovery", "passed", "other"]
# The families the plan asks C to include, and the one it adds: work the start passes, where a
# lost valid write would show.
WANTED: Final[tuple[Family, ...]] = ("handoff", "denial", "writes", "recovery")
FAMILIES: Final[tuple[Family, ...]] = (*WANTED, "passed", "other")
_WRITES: Final = frozenset({"wrong_write", "missing_write", "decisive_write", "misroute"})
NOTE_166: Final = 0.10
REGISTERED: Final = 0.0352
LINES: Final[tuple[tuple[str, float], ...]] = (
    ("note 166's line", NOTE_166), ("the registered line", REGISTERED),
)  # fmt: skip
STOP_AFTER: Final = 1.5
# The words of the three endings.
SETTLED: Final = "settled: every component's contrast passes both lines"
AT_THE_CAP: Final = "not settled at the cap"
PAST_THE_TIME: Final = "no verdict at 1.5 times the expected minutes"
NO_HANDOFF: Final = (
    "no learning task shows a required handoff: C cannot read whether the setting makes one "
    "impossible"
)


class MechanismSpec(Value):
    """A spec's `mechanism`: the agent, the run whose survey holds the learning opportunities,
    the change's context package and tool-visibility setting (artefact ids), and the design's
    sizes, all proposals."""

    agent: str = Field(min_length=1)
    source: str = Field(min_length=1)
    context: str = Field(min_length=1)
    harness: str = Field(min_length=1)
    per_family: int = Field(default=6, ge=1, le=12)
    pilot: int = Field(default=1, ge=1, le=4)
    replicates: int = Field(default=4, ge=1, le=10)
    budget_minutes: float = Field(default=480.0, gt=0)
    check_minutes: float = Field(default=45.0, ge=0)
    # The prior before the pilot: minutes of wall time a play, all of a round at once.
    minutes_per_play: float = Field(default=1.0, gt=0)


class MechanismArm(Value):
    arm: Arm
    config: LabConfig


def arms_of(start: LabConfig, agent: str, context: str, harness: str) -> tuple[MechanismArm, ...]:
    """B173.14: the five arms on the start: the agent's context package and harness setting
    replaced alone, together, and not at all (twice)."""
    pieces = start.pieces(agent)
    with_context = pieces.model_copy(update={"context": context})
    with_setting = pieces.model_copy(update={"harness": harness})
    both = pieces.model_copy(update={"context": context, "harness": harness})
    configs = {
        "unchanged": start, "unchanged again": start,
        "context alone": start.with_pieces(agent, with_context),
        "setting alone": start.with_pieces(agent, with_setting),
        "both": start.with_pieces(agent, both),
    }  # fmt: skip
    return tuple(MechanismArm(arm=a, config=configs[a]) for a in ARMS)


def arm_problem(start: LabConfig, agent: str, context: str, harness: str) -> str | None:
    """B173.10: a change whose context package or setting is the start's own isolates nothing."""
    pieces = start.pieces(agent)
    if pieces.context == context:
        return f"the context package is already {agent}'s at the start: nothing to isolate"
    if pieces.harness == harness:
        return f"the setting is already {agent}'s at the start: nothing to isolate"
    return None


class MechanismTarget(Value):
    target: VisitTarget
    family: Family


class StageMinutes(Value):
    stage: str
    minutes: float = Field(ge=0)


def family_of(visit: VisitRecord, transferred: bool = False) -> Family:
    """A learning task's family, from the start's own play of it: a pass that handed over is a
    required handoff, any other pass "passed"; a failure at a transfer no expected action makes
    asked for a denial, at a write for a write, at a tool error for a recovery; any other
    failure is "other"."""
    if visit.outcome == "pass":
        return "handoff" if transferred or visit.handovers else "passed"
    kind = visit.failure.turn.kind if visit.failure is not None else None
    if kind == "transfer":
        return "denial"
    if kind == "tool_error":
        return "recovery"
    return "writes" if kind in _WRITES else "other"


def _order(task: str) -> tuple[int, str]:
    return (int(task), task) if task.isdigit() else (1 << 30, task)


def chosen(
    visits: Sequence[VisitRecord],
    targets: Sequence[VisitTarget],
    parts: Mapping[str, str],
    transferred: frozenset[str],
    per_family: int,
) -> tuple[MechanismTarget, ...]:
    """The learning tasks C plays: those of the survey whose partition is learning, at most
    `per_family` a family, by family then task."""
    by: dict[Family, list[MechanismTarget]] = {f: [] for f in FAMILIES}
    pairs = sorted(zip(visits, targets, strict=True), key=lambda p: _order(p[0].task))
    for visit, target in pairs:
        if parts.get(visit.task) != "learning":
            continue
        family = family_of(visit, visit.task in transferred)
        if len(by[family]) < per_family:
            by[family].append(MechanismTarget(target=target, family=family))
    return tuple(t for f in FAMILIES for t in by[f])


def missing(targets: Sequence[MechanismTarget]) -> tuple[Family, ...]:
    """The wanted families no learning task holds."""
    held = {t.family for t in targets}
    return tuple(f for f in WANTED if f not in held)


def pilot_of(targets: Sequence[MechanismTarget], per_family: int) -> tuple[MechanismTarget, ...]:
    """The pilot's targets: the first `per_family` of each family."""
    seen: dict[Family, int] = {}
    found: list[MechanismTarget] = []
    for t in targets:
        if seen.get(t.family, 0) < per_family:
            found.append(t)
            seen[t.family] = seen.get(t.family, 0) + 1
    return tuple(found)


def expected(
    spec: MechanismSpec, targets: int, pilot: int, minutes_per_play: float, replicates: int
) -> tuple[StageMinutes, ...]:
    """The minutes by stage, stated before anything is played: the check's reservation, the
    pilot and the main rounds at `minutes_per_play`."""
    arms = len(ARMS)
    return (
        StageMinutes(stage="check, reserved", minutes=spec.check_minutes),
        StageMinutes(stage="pilot", minutes=round(pilot * arms * minutes_per_play, 1)),
        StageMinutes(
            stage="main rounds", minutes=round(replicates * targets * arms * minutes_per_play, 1)
        ),
    )


class Priced(Value):
    """What the pilot priced: its plays and minutes, the minutes a play, the minutes of a
    main round, the cap the budget allows once the check is reserved, and the minutes by
    stage C then expects."""

    plays: int = Field(ge=1)
    minutes: float = Field(ge=0)
    per_play: float = Field(ge=0)
    round_minutes: float = Field(ge=0)
    cap: int = Field(ge=0)
    expected: tuple[StageMinutes, ...]
    text: str


def priced(spec: MechanismSpec, targets: int, plays: int, minutes: float) -> Priced:
    """B173.16: the pilot's wall minutes over its plays price a play (the round's plays at once,
    never the sum of their latencies); the cap is the replicates the budget holds after the
    check's reservation and the pilot, at most the spec's."""
    per_play = minutes / plays
    round_minutes = targets * len(ARMS) * per_play
    left = spec.budget_minutes - spec.check_minutes - minutes
    # A round priced at no minutes (a pilot that took none) is held by any budget left.
    fits = floor(left / round_minutes) if round_minutes > 0 else spec.replicates if left > 0 else 0
    cap = max(0, min(spec.replicates, fits))
    stages = (
        StageMinutes(stage="check, reserved", minutes=spec.check_minutes),
        StageMinutes(stage="pilot", minutes=round(minutes, 1)),
        StageMinutes(stage="main rounds", minutes=round(cap * round_minutes, 1)),
    )
    text = (
        f"the pilot: {plays} plays in {minutes:.0f} minutes, {per_play:.2f} a play; a round of "
        f"{targets} tasks and {len(ARMS)} arms {round_minutes:.0f} minutes; the budget of "
        f"{spec.budget_minutes:g} minutes less {spec.check_minutes:g} reserved for the check "
        f"holds {cap} replicate{'s' if cap != 1 else ''}"
    )
    return Priced(
        plays=plays, minutes=round(minutes, 2), per_play=round(per_play, 3),
        round_minutes=round(round_minutes, 1), cap=cap, expected=stages, text=text,
    )  # fmt: skip


def in_flight(intervals: Sequence[tuple[float, float]]) -> float:
    """B173.22: the seconds any of a round's plays was in flight, the union of their
    intervals: a round an attempt left unfinished and a later attempt finished counts both
    attempts' plays and not the time between the attempts."""
    total = 0.0
    start = end = None
    for a, b in sorted(intervals):
        if end is None or a > end:
            if start is not None and end is not None:
                total += end - start
            start, end = a, b
        else:
            end = max(end, b)
    if start is not None and end is not None:
        total += end - start
    return total


# A recorded price whose pilot minutes differ from its plays' times by more than this is stale.
PRICE_SLACK: Final = 1.0


def stale(recorded: Priced, minutes: float) -> bool:
    """B173.22: whether a recorded price was made from other pilot minutes than its plays'
    times show (a pilot resumed in a later attempt, priced from that attempt alone)."""
    return abs(recorded.minutes - minutes) > PRICE_SLACK


def stop_minutes(stages: Sequence[StageMinutes]) -> float:
    """The 1.5x convention: the minutes past which C stops with no verdict (the stages played,
    the check's reservation left out)."""
    return STOP_AFTER * sum(s.minutes for s in stages if s.stage != "check, reserved")


# --- The readings --------------------------------------------------------------------------------

Plays = Mapping[Arm, Mapping[tuple[str, int], VisitRecord]]


def sign_p(won: int, lost: int) -> float:
    n = won + lost
    return 1.0 if n == 0 else sum(comb(n, k) for k in range(won, n + 1)) / 2**n


class Contrast(Value):
    """One arm against the arm without the change, paired by task and replicate (the
    customer's seed): pairs won, lost and tied, the one-sided p each way, and each line's
    word."""

    arm: Arm
    pairs: int = Field(ge=0)
    won: int = Field(ge=0)
    lost: int = Field(ge=0)
    p_gain: float
    p_loss: float
    words: tuple[str, ...]

    @property
    def settled(self) -> bool:
        return min(self.p_gain, self.p_loss) <= REGISTERED


def contrast(plays: Plays, arm: Arm, against: Arm = "unchanged") -> Contrast:
    keys = sorted(set(plays.get(arm, {})) & set(plays.get(against, {})))
    won = sum(plays[arm][k].outcome == "pass" and plays[against][k].outcome != "pass" for k in keys)
    lost = sum(
        plays[arm][k].outcome != "pass" and plays[against][k].outcome == "pass" for k in keys
    )
    up, down = sign_p(won, lost), sign_p(lost, won)
    words = tuple(
        f"{name} ({line:g}): "
        + ("gains" if up <= line else "loses" if down <= line else "no difference read")
        for name, line in LINES
    )
    return Contrast(
        arm=arm, pairs=len(keys), won=won, lost=lost, p_gain=round(up, 4), p_loss=round(down, 4),
        words=words,
    )  # fmt: skip


class FamilyCount(Value):
    """One family under one arm: plays passed of played, and the pairs the arm lost against
    the arm without the change."""

    family: Family
    arm: Arm
    passed: int = Field(ge=0)
    played: int = Field(ge=0)
    lost: int = Field(ge=0)


def by_family(plays: Plays, targets: Sequence[MechanismTarget]) -> tuple[FamilyCount, ...]:
    family = {t.target.task: t.family for t in targets}
    found: list[FamilyCount] = []
    for f in FAMILIES:
        if f not in family.values():
            continue
        for arm in ARMS:
            mine = {k: v for k, v in plays.get(arm, {}).items() if family.get(k[0]) == f}
            base = plays.get("unchanged", {})
            lost = sum(v.outcome != "pass" and k in base and base[k].outcome == "pass"
                       for k, v in mine.items())  # fmt: skip
            found.append(
                FamilyCount(
                    family=f, arm=arm, passed=sum(v.outcome == "pass" for v in mine.values()),
                    played=len(mine), lost=lost,
                )
            )  # fmt: skip
    return tuple(found)


class MechanismReading(Value):
    """C after a round: the components' contrasts, the serving noise (the arm without the
    change against itself), the counts by family, the handoff line, and the ending once there
    is one."""

    round: int = Field(ge=0)
    contrasts: tuple[Contrast, ...]
    noise: Contrast
    disagree: float = Field(ge=0, le=1)
    families: tuple[FamilyCount, ...]
    handoff: str
    ending: str | None = None
    text: str


def handoff_line(families: Sequence[FamilyCount]) -> str:
    """B173.20: whether hiding the tool makes a required handoff impossible: every play of a
    handoff task the arm without the change passed is lost under both setting arms."""
    held = [f for f in families if f.family == "handoff"]
    if not held:
        return NO_HANDOFF
    base = next(f for f in held if f.arm == "unchanged")
    setting = [f for f in held if f.arm in ("setting alone", "both")]
    if base.passed and all(f.lost >= base.passed and f.played for f in setting):
        return (
            f"the setting makes a required handoff impossible: every one of the {base.passed} "
            "handoff plays the agent passed without it is lost with it; stop broad masking"
        )
    lost = max((f.lost for f in setting), default=0)
    return (
        f"required handoffs: {base.passed} of {base.played} passed without the change; the "
        f"setting arms lost at most {lost}"
    )


def reading(
    plays: Plays,
    targets: Sequence[MechanismTarget],
    round_: int,
    *,
    cap: int,
    minutes: float,
    stop_at: float,
) -> MechanismReading:
    """B173.17 to B173.20: the reading after round `round_` of `cap`, `minutes` into C: settled
    when every component's contrast passes both lines; otherwise not settled at the cap after
    the last round, or no verdict once the minutes pass the 1.5x line."""
    contrasts = tuple(contrast(plays, arm) for arm in COMPONENTS)
    noise = contrast(plays, "unchanged again")
    differ = noise.won + noise.lost
    families = by_family(plays, targets)
    ending = (
        SETTLED if all(c.settled for c in contrasts)
        else PAST_THE_TIME if minutes > stop_at
        else AT_THE_CAP if round_ >= cap
        else None
    )  # fmt: skip
    said = "; ".join(
        f"{c.arm}: won {c.won}, lost {c.lost} of {c.pairs} ({', '.join(c.words)})"
        for c in contrasts
    )
    text = (
        f"round {round_} of {cap}: {said}; the arm without the change against itself "
        f"disagreed on {differ} of {noise.pairs}; exploratory: learning work, read every round"
    )
    return MechanismReading(
        round=round_, contrasts=contrasts, noise=noise,
        disagree=round(differ / noise.pairs, 4) if noise.pairs else 0.0, families=families,
        handoff=handoff_line(families), ending=ending,
        text=text + (f"; {ending}" if ending else ""),
    )  # fmt: skip
