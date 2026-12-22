"""The dev panel and its report (design note 124 §3 and §4).

A dev check plays 8 to 10 fixed train episodes within a time budget. Its report shows each
arm's passes, malformed calls, wall time per episode, and per role whether later calls reuse
the prompt the server kept: a role whose later calls cost more than half its first call per
input token re-reads its prompt. It is a dev check, never a result.
"""

import statistics
from collections.abc import Collection, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .draws import uniform
from .episodes import Usage
from .problems import Problem, Problems
from .splits import SplitLock, split_of

REREAD_RATIO = 0.5
# A dev run's id begins with this (`habitat dev`), so the Overview can tell it apart (note 055).
DEV_RUN_PREFIX = "dev-"
PER_DEPARTMENT = (2, 3)


class _Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class DevEpisode(_Value):
    department: str
    task_id: str
    seed: int = Field(default=0, ge=0)


class DevPanel(_Value):
    """`constitution/dev-panel.yaml`: the episodes a dev check plays and its time budget."""

    version: Literal[0]
    budget_minutes: int = Field(ge=1, le=60)
    episodes: tuple[DevEpisode, ...] = Field(min_length=8, max_length=10)


def dev_panel_problems(panel: DevPanel, lock: SplitLock) -> Problems:
    """B124.3: every episode is a train task of its department."""
    return tuple(
        Problem(
            code="dev_panel_task",
            message=(
                f"{e.department} task {e.task_id!r} is "
                + (f"a {found} task" if found else "not in the split lock")
                + "; a dev panel holds train tasks only"
            ),
            file="constitution/dev-panel.yaml",
            path=f"episodes.{index}",
        )
        for index, e in enumerate(panel.episodes)
        if (found := split_of(lock, e.department, e.task_id)) != "train"
    )


def draw_dev_panel(
    lock: SplitLock,
    *,
    seed: int,
    size: int,
    budget_minutes: int = 10,
    skip: Collection[str] = (),
) -> DevPanel:
    """B124.7: `size` train tasks, two or three per department, by a seeded order of each
    department's train tasks; departments that get the third task are chosen by the seed.
    `skip` leaves out departments, such as an environment's process department (note 126),
    whose episodes are journeys, too long for the quick check."""
    departments = sorted(d for d in lock.departments if d not in skip)
    low, high = PER_DEPARTMENT
    if not low * len(departments) <= size <= high * len(departments):
        raise ValueError(f"{size} episodes cannot be split two or three per department")
    extra = size - low * len(departments)
    favoured = set(sorted(departments, key=lambda d: uniform(seed, "dev-panel", d))[:extra])
    episodes: list[DevEpisode] = []
    for department in departments:
        train = lock.departments[department].train
        ordered = sorted(train, key=lambda t: (uniform(seed, "dev-panel", department, t), t))
        count = low + (1 if department in favoured else 0)
        episodes.extend(DevEpisode(department=department, task_id=t) for t in ordered[:count])
    return DevPanel(version=0, budget_minutes=budget_minutes, episodes=tuple(episodes))


class DevEpisodeResult(_Value):
    """One dev episode as the report reads it."""

    arm: str
    department: str
    task_id: str
    passed: bool | None
    seconds: float = Field(ge=0)
    rejected_calls: int = Field(default=0, ge=0)
    empty_steps: int = Field(default=0, ge=0)
    usage: tuple[Usage, ...] = ()


class RoleTiming(_Value):
    """A role's first call against its later calls, in seconds per 1,000 input tokens."""

    role: str
    first: float
    later: float
    ratio: float
    cached_input_tokens: int


class ArmReport(_Value):
    arm: str
    episodes: int
    passed: int
    ungraded: int
    malformed: int
    median_seconds: float
    longest_seconds: float
    roles: tuple[RoleTiming, ...]
    rereads: tuple[str, ...]


class DevReport(_Value):
    arms: tuple[ArmReport, ...]
    wall_seconds: float
    budget_seconds: float
    within: bool
    over_seconds: float


def _per_kilo(latency: float, prompt: int) -> float:
    return latency / prompt * 1000 if prompt else 0.0


def _role_timings(results: Sequence[DevEpisodeResult]) -> tuple[RoleTiming, ...]:
    firsts: dict[str, list[float]] = {}
    laters: dict[str, list[float]] = {}
    cached: dict[str, int] = {}
    for result in results:
        for usage in result.usage:
            pairs = list(zip(usage.latencies, usage.prompts, strict=False))
            cached[usage.role] = cached.get(usage.role, 0) + usage.cached_input_tokens
            if len(pairs) < 2:
                continue
            firsts.setdefault(usage.role, []).append(_per_kilo(*pairs[0]))
            laters.setdefault(usage.role, []).extend(_per_kilo(*p) for p in pairs[1:])
    timings: list[RoleTiming] = []
    for role in sorted(firsts):
        first = statistics.median(firsts[role])
        later = statistics.median(laters[role])
        timings.append(
            RoleTiming(
                role=role, first=round(first, 4), later=round(later, 4),
                ratio=round(later / first, 3) if first else 0.0,
                cached_input_tokens=cached.get(role, 0),
            )
        )  # fmt: skip
    return tuple(timings)


def _arm(arm: str, results: Sequence[DevEpisodeResult]) -> ArmReport:
    seconds = [r.seconds for r in results]
    roles = _role_timings(results)
    return ArmReport(
        arm=arm,
        episodes=len(results),
        passed=sum(1 for r in results if r.passed),
        ungraded=sum(1 for r in results if r.passed is None),
        malformed=sum(r.rejected_calls + r.empty_steps for r in results),
        median_seconds=statistics.median(seconds) if seconds else 0.0,
        longest_seconds=max(seconds, default=0.0),
        roles=roles,
        rereads=tuple(t.role for t in roles if t.ratio > REREAD_RATIO),
    )


def dev_report(
    results: Sequence[DevEpisodeResult], *, budget_minutes: int, wall_seconds: float
) -> DevReport:
    """B124.8, B124.9: one row per arm, in first-seen order, and the verdict on the clock."""
    arms = tuple(dict.fromkeys(r.arm for r in results))
    budget = budget_minutes * 60.0
    return DevReport(
        arms=tuple(_arm(a, [r for r in results if r.arm == a]) for a in arms),
        wall_seconds=wall_seconds,
        budget_seconds=budget,
        within=wall_seconds <= budget,
        over_seconds=max(0.0, wall_seconds - budget),
    )


def _minutes(seconds: float) -> str:
    minutes = seconds / 60
    return f"{minutes:.0f}" if abs(minutes - round(minutes)) < 0.05 else f"{minutes:.1f}"


def render_dev_report(report: DevReport) -> str:
    lines = [
        "# Dev check",
        "",
        "A dev check, not a result: a fixed panel of train tasks, for speed and plumbing. "
        "Never quote its pass rates.",
        "",
        "| Arm | Episodes | Passed | Ungraded | Malformed calls | Median s per episode "
        "| Longest s |",
        "|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {a.arm} | {a.episodes} | {a.passed} | {a.ungraded} | {a.malformed} "
        f"| {a.median_seconds:.1f} | {a.longest_seconds:.1f} |"
        for a in report.arms
    )
    lines += [
        "",
        "## Prompt reuse per role",
        "",
        "Seconds per 1,000 input tokens, the first call against the later calls' median. "
        f"Above {REREAD_RATIO} the role re-reads its prompt on every call.",
        "",
        "| Arm | Role | First | Later | Ratio | Cached input tokens | Verdict |",
        "|---|---|---|---|---|---|---|",
    ]
    for a in report.arms:
        lines.extend(
            f"| {a.arm} | {t.role} | {t.first:.3f} | {t.later:.3f} | {t.ratio:.2f} "
            f"| {t.cached_input_tokens:,} | "
            + ("re-reads its prompt" if t.role in a.rereads else "reuses its prompt")
            + " |"
            for t in a.roles
        )
    lines += [""]
    if report.within:
        lines.append(
            f"Wall time {_minutes(report.wall_seconds)} minutes: within the budget of "
            f"{_minutes(report.budget_seconds)} minutes."
        )
    else:
        lines.append(
            f"Wall time {_minutes(report.wall_seconds)} minutes: over the budget by "
            f"{_minutes(report.over_seconds)} minutes."
        )
    return "\n".join(lines) + "\n"
