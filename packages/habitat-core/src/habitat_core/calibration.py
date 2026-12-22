"""Principle 3: how much simulated customers overstate success (design note 058). Pure.

People play customers in the terminal (`habitat play --as customer`) and on the live floor
(visits). The calibration compares their episodes with simulated ones per department: both
rates with Beta intervals, and the gap paired per task over the tasks both played, with the
gate's paired interval. Without human episodes it claims nothing and says what to collect.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Literal

from pydantic import Field, ValidationError

from .domain import Value
from .environment import pass_interval
from .episodes import CounterpartKind, Outcome
from .events import Envelope, EpisodeGraded, EpisodeStarted
from .gate import paired_interval
from .problems import Problem, Problems

Counterpart = Literal["simulator", "human", "replay", "unknown"]
GRADED: frozenset[Outcome] = frozenset({"pass", "fail"})
DEFAULT_MIN_HUMAN = 10
WAYS_TO_PLAY = (
    "a task card on a live floor: make serve PORT=8090, open the room, take a seat",
    "the terminal: make play SEAT=customer DEPARTMENT=<department> TASK=<task>",
)


class Played(Value):
    episode_id: str
    department: str
    task_id: str
    counterpart: Counterpart
    outcome: Outcome


def _counterpart(found: CounterpartKind | None, visited: bool) -> Counterpart:
    if visited or found == "human":
        return "human"
    if found in ("simulator", "replay"):
        return found
    return "unknown"


def played(
    log: Iterable[Envelope], counterparts: Mapping[str, CounterpartKind]
) -> tuple[Played, ...]:
    """Every graded episode with who played the customer: a visit on its start, else its
    archive's counterpart (`counterparts`, by episode id), else unknown (B058.3, B058.4)."""
    visits: dict[tuple[str, str, str], bool] = {}
    found: list[Played] = []
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as s:
                visits[(s.agent, s.department, s.case or s.task_id)] = s.visit is not None
            case EpisodeGraded() as g:
                visited = visits.get((g.agent, g.department, g.case or g.task_id), False)
                found.append(
                    Played(
                        episode_id=g.episode_id,
                        department=g.department,
                        task_id=g.task_id,
                        counterpart=_counterpart(counterparts.get(g.episode_id), visited),
                        outcome=g.outcome,
                    )
                )
            case _:
                pass
    return tuple(found)


class Rate(Value):
    passes: int
    episodes: int
    rate: float | None
    low: float | None
    high: float | None


class CalibrationRow(Value):
    department: str
    simulated: Rate
    human: Rate
    # Simulated minus human success, paired per task over the tasks both played.
    gap: float | None
    gap_low: float | None
    gap_high: float | None
    paired_tasks: int


class CalibrationReport(Value):
    confidence: float
    rows: tuple[CalibrationRow, ...]
    human_episodes: int
    simulated_episodes: int
    unknown: int
    # Graded episodes whose calls replayed to the reported state, over all graded episodes.
    determinism: float | None
    deterministic: int
    graded: int
    advice: tuple[str, ...]


class CalibrationSpec(Value):
    """`constitution/experiments/principle-3.yaml`: human-owned, like every experiment."""

    version: Literal[0]
    kind: Literal["calibration"]
    principle: Literal[3] = 3
    departments: tuple[str, ...] = Field(min_length=1)
    min_human: int = Field(default=DEFAULT_MIN_HUMAN, ge=1)
    confidence: float = Field(default=0.95, gt=0, lt=1)
    # Runs to read; none means every run in the data directory but quarantined arms.
    runs: tuple[str, ...] | None = None


def load_calibration_spec(
    data: object, file: str, departments: Sequence[str]
) -> CalibrationSpec | Problems:
    try:
        spec = CalibrationSpec.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_experiment",
                message=item["msg"],
                file=file,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )
    unknown = [d for d in spec.departments if d not in departments]
    if unknown:
        return (
            Problem(
                code="invalid_experiment",
                message=f"departments the workspace lacks: {', '.join(unknown)}",
                file=file,
                path="departments",
            ),
        )
    return spec


def _rate(outcomes: Sequence[Outcome], confidence: float) -> Rate:
    graded = [o for o in outcomes if o in GRADED]
    passes = sum(1 for o in graded if o == "pass")
    if not graded:
        return Rate(passes=0, episodes=0, rate=None, low=None, high=None)
    low, high = pass_interval(passes, len(graded), mass=confidence)
    return Rate(passes=passes, episodes=len(graded), rate=passes / len(graded), low=low, high=high)


def _by_task(episodes: Sequence[Played]) -> dict[str, float]:
    tasks: dict[str, list[bool]] = {}
    for e in episodes:
        if e.outcome in GRADED:
            tasks.setdefault(e.task_id, []).append(e.outcome == "pass")
    return {task: sum(results) / len(results) for task, results in tasks.items()}


def _row(department: str, episodes: Sequence[Played], confidence: float) -> CalibrationRow:
    simulated = [e for e in episodes if e.counterpart == "simulator"]
    human = [e for e in episodes if e.counterpart == "human"]
    sim_tasks, human_tasks = _by_task(simulated), _by_task(human)
    paired = sorted(set(sim_tasks) & set(human_tasks))
    gap: tuple[float, float, float] | None = None
    if paired:
        gap = paired_interval([sim_tasks[t] - human_tasks[t] for t in paired], confidence)
    return CalibrationRow(
        department=department,
        simulated=_rate([e.outcome for e in simulated], confidence),
        human=_rate([e.outcome for e in human], confidence),
        gap=gap[0] if gap else None,
        gap_low=gap[1] if gap else None,
        gap_high=gap[2] if gap else None,
        paired_tasks=len(paired),
    )


def _advice(
    rows: Sequence[CalibrationRow], played_: Sequence[Played], minimum: int
) -> tuple[str, ...]:
    short = [r for r in rows if r.human.episodes < minimum]
    if not short:
        return ()
    lines: list[str] = []
    for row in short:
        tasks = sorted(
            {
                p.task_id
                for p in played_
                if p.department == row.department and p.counterpart == "simulator"
            }
        )
        covered = f" on tasks the simulator already played: {', '.join(tasks[:5])}" if tasks else ""
        lines.append(
            f"{row.department}: {row.human.episodes} human-played episodes; collect at least "
            f"{minimum - row.human.episodes} more{covered}"
        )
    return (*lines, *(f"play as a customer with {way}" for way in WAYS_TO_PLAY))


def calibration(
    played_: Sequence[Played],
    departments: Sequence[str],
    *,
    confidence: float = 0.95,
    min_human: int = DEFAULT_MIN_HUMAN,
) -> CalibrationReport:
    rows = tuple(
        _row(d, [p for p in played_ if p.department == d], confidence) for d in departments
    )
    # Determinism is about the replay, not about who played: every graded episode counts.
    deterministic = sum(1 for p in played_ if p.outcome in GRADED)
    return CalibrationReport(
        confidence=confidence,
        rows=rows,
        human_episodes=sum(1 for p in played_ if p.counterpart == "human"),
        simulated_episodes=sum(1 for p in played_ if p.counterpart == "simulator"),
        unknown=sum(1 for p in played_ if p.counterpart == "unknown"),
        determinism=deterministic / len(played_) if played_ else None,
        deterministic=deterministic,
        graded=len(played_),
        advice=_advice(rows, played_, min_human),
    )
