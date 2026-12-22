"""Design note 167, part 7: a measurement as a list of assignments, and the record read per
assignment.

An assignment is one play to make: a target, a replicate (the customer's seed, from 1) and an
arm. The list is built before any is played, from what was asked and what is already
assigned, so a pause and a resume change nothing (B167.21). The record is read per assignment:
a recorded play stands in only when everything the play depends on is the same and known, and
every miss says why (B167.22). Pure.
"""

from collections.abc import Collection, Sequence

from pydantic import Field

from .domain import Value
from .evidence import ArmName

# What a play depends on, in the order a miss names the first that differs.
IDENTITY: tuple[str, ...] = (
    "environment", "snapshot", "dependencies", "model", "decoding", "prompt", "harness",
    "tools", "policy", "customer", "initial_state", "prefix", "simulation", "grader",
    "cohort",
)  # fmt: skip


class Assignment(Value):
    target: str = Field(min_length=1)
    replicate: int = Field(ge=1)
    arm: ArmName


class Measurement(Value):
    """A measurement as asked and as sized: the targets it is of (those that exist), every
    assignment it holds, and those not yet made."""

    asked_tasks: int
    targets: tuple[str, ...]
    replicates: int
    assignments: tuple[Assignment, ...]
    missing: tuple[Assignment, ...]

    @property
    def adds_nothing(self) -> bool:
        """B167.11: nothing is left to play: the reading in hand is the answer."""
        return not self.missing

    @property
    def text(self) -> str:
        sized = (
            f"{len(self.targets)} tasks (of {self.asked_tasks} asked: {len(self.targets)} are "
            "available)"
            if self.asked_tasks > len(self.targets)
            else f"{len(self.targets)} tasks"
        )
        made = len(self.assignments) - len(self.missing)
        return (
            f"{sized} at {self.replicates} a side: {len(self.assignments)} assignments, "
            f"{made} made, {len(self.missing)} left"
        )


def _key(assignment: Assignment) -> tuple[str, int, str]:
    return (assignment.target, assignment.replicate, assignment.arm)


def measurement(
    available: Sequence[str],
    tasks: int,
    replicates: int,
    done: Collection[Assignment] = (),
    arms: Sequence[ArmName] = ("changed", "unchanged"),
) -> Measurement:
    """B167.11, B167.21: the measurement of `tasks` of the `available` targets, in their
    order, at `replicates` a side. Replicates are numbered from 1, so a larger ask adds the
    replicates the smaller one lacks and repeats none."""
    targets = tuple(available[: max(tasks, 0)])
    wanted = tuple(
        Assignment(target=target, replicate=replicate, arm=arm)
        for replicate in range(1, replicates + 1)
        for target in targets
        for arm in arms
    )
    made = {_key(a) for a in done}
    return Measurement(
        asked_tasks=tasks, targets=targets, replicates=replicates, assignments=wanted,
        missing=tuple(a for a in wanted if _key(a) not in made),
    )  # fmt: skip


class PlayIdentity(Value):
    """Everything a play's outcome depends on, each as a digest or a name. An empty value is
    unknown, and an unknown value never matches. `cohort` is the set of work the play was
    assigned for: the same artefacts on another cohort share no play (B167.12)."""

    environment: str = ""
    snapshot: str = ""
    dependencies: str = ""
    model: str = ""
    decoding: str = ""
    prompt: str = ""
    harness: str = ""
    tools: str = ""
    policy: str = ""
    customer: str = ""
    initial_state: str = ""
    prefix: str = ""
    simulation: str = ""
    grader: str = ""
    cohort: str = ""


class HeldPlay(Value):
    """A play the record holds: its assignment, its identity, the run and the archive that
    hold it, its outcome and what it cost when it was played."""

    assignment: Assignment
    identity: PlayIdentity
    run: str
    archive: str = ""
    passed: bool
    tokens: int = Field(default=0, ge=0)
    seconds: float | None = None


class Hit(Value):
    """An assignment read from the record. It is evidence at no new charge, and its recorded
    seconds are not a latency control: they were not measured under this measurement's
    load."""

    assignment: Assignment
    run: str
    archive: str = ""
    passed: bool
    recorded_tokens: int = 0

    @property
    def new_tokens(self) -> int:
        return 0

    @property
    def latency_control(self) -> bool:
        return False


class Miss(Value):
    assignment: Assignment
    why: str


def _differs(wanted: PlayIdentity, held: PlayIdentity) -> str | None:
    """The first part of a play's identity that is unknown or differs; none when all match."""
    for name in IDENTITY:
        asked = getattr(wanted, name)
        if not asked:
            return f"{name} is unknown"
        if asked != getattr(held, name):
            return f"{name} differs"
    return None


def read_record(
    wanted: Sequence[Assignment], identity: PlayIdentity, held: Sequence[HeldPlay]
) -> tuple[tuple[Hit, ...], tuple[Miss, ...]]:
    """B167.22: each wanted assignment read from the record or missed with the reason. The
    first recorded play of the same assignment whose identity matches stands in. When none
    matches, the miss names why the nearest one did not."""
    by_key: dict[tuple[str, int, str], list[HeldPlay]] = {}
    for play in held:
        by_key.setdefault(_key(play.assignment), []).append(play)
    hits: list[Hit] = []
    misses: list[Miss] = []
    for assignment in wanted:
        unknown = next(
            (f"{name} is unknown" for name in IDENTITY if not getattr(identity, name)), None
        )
        found = by_key.get(_key(assignment), [])
        if unknown is not None:
            misses.append(Miss(assignment=assignment, why=unknown))
            continue
        if not found:
            misses.append(
                Miss(assignment=assignment, why="no recorded play of this target and replicate")
            )
            continue
        reasons = [_differs(identity, play.identity) for play in found]
        match = next((play for play, why in zip(found, reasons, strict=True) if why is None), None)
        if match is None:
            misses.append(Miss(assignment=assignment, why=reasons[0] or ""))
        else:
            hits.append(
                Hit(
                    assignment=assignment, run=match.run, archive=match.archive,
                    passed=match.passed, recorded_tokens=match.tokens,
                )
            )  # fmt: skip
    return tuple(hits), tuple(misses)


# --- Design note 169, part 3: a measurement's plays by replicate, each under its own work -------


def cohort_of(targets: Sequence[str]) -> str:
    """B169.9: the cohort a measurement is of, as a short digest of its targets in order: the
    same artefacts on another cohort share no play."""
    import hashlib

    return hashlib.sha256("\n".join(targets).encode()).hexdigest()[:12]


def by_replicate(missing: Sequence[Assignment]) -> tuple[tuple[int, tuple[str, ...]], ...]:
    """B169.7: the assignments not yet made, grouped by replicate (the customer's seed), each
    with its targets in the order assigned, the lowest replicate first. One group is played
    as one batch, so a target is never asked for a replicate it holds."""
    found: dict[int, list[str]] = {}
    for assignment in missing:
        targets = found.setdefault(assignment.replicate, [])
        if assignment.target not in targets:
            targets.append(assignment.target)
    return tuple((replicate, tuple(found[replicate])) for replicate in sorted(found))


def assignment_work(prefix: str, cohort: str, replicate: int) -> str:
    """B169.7: the work name a replicate's batch is played under: a function of the change
    set (in `prefix`), the cohort and the replicate, so a resumed look finds the plays it
    already graded and charges nothing again."""
    return f"{prefix}-c{cohort}-r{replicate}"
