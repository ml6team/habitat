"""Identity in the experiment record (design note 150 §1). Pure.

One definition and one key each: a case is (`run`, `case`), a step (`run`, `case`, `step`), an
episode (`run`, `episode`); a learning loop is no key, it is the position of a run in its
experiment. The rules here read a log, so a log recorded before the case field reads the same
as one played from now on, and every store derives the same rows.
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Literal

from .domain import Value
from .events import (
    ComparisonRegistered,
    EpisodeStarted,
    ExperimentStarted,
    JourneyStarted,
    Log,
    ScenariosRan,
)

Part = Literal["baseline", "loop", "proof", "other"]
# An episode on this split is sealed: no read contract lists, counts by case or returns
# anything of it (note 150 §6, B150.5).
SEALED_SPLIT = "test"


class EpisodeKey(Value):
    """An episode's place in its run: its case, its step in the case from 0, and what its
    start recorded."""

    episode: str
    case: str
    step: int
    journey: str | None = None
    seq: int
    session: str | None = None
    agent: str
    department: str
    task: str
    split: str
    title: str | None = None


class ExperimentRun(Value):
    """One row of `experiment_runs`: a run's part in an experiment and its position (a loop's
    number, 0 for a baseline condition, else the order of start)."""

    experiment: str
    run: str
    part: Part
    position: int


class RunFacts(Value):
    """What the followed run's rule reads of a run."""

    run: str
    running: bool = False
    experiment: bool = False
    episodes: bool = False


def followed(runs: Sequence[RunFacts]) -> str | None:
    """The run control follows for the map (note 150 §6, B150.37), from the runs with the one
    that changed last first: the running run that holds an episode; else the newest experiment
    run that holds an episode; else the newest run that holds one; and only when no run holds
    an episode, the running run, else the newest. An empty run is never followed while another
    has an episode."""
    preferences: tuple[Callable[[RunFacts], bool], ...] = (
        lambda r: r.running and r.episodes,
        lambda r: r.experiment and r.episodes,
        lambda r: r.episodes,
        lambda r: r.running,
        lambda _: True,
    )
    for prefer in preferences:
        found = next((r.run for r in runs if prefer(r)), None)
        if found is not None:
            return found
    return None


def run_facts(run: str, log: Log, running: bool = False) -> RunFacts:
    return RunFacts(
        run=run,
        running=running,
        experiment=any(isinstance(e.payload, ExperimentStarted) for e in log),
        episodes=any(isinstance(e.payload, EpisodeStarted) for e in log),
    )


def journey_case(journey: str, seq: int) -> str:
    """The case of a journey played once: its id with the sequence number of its start."""
    return f"{journey}#{seq}"


def episode_keys(log: Log) -> tuple[EpisodeKey, ...]:
    """Every started episode's case and step, in order of start (note 150 §1): the case its
    start names; else, for a visit of a journey, the journey's id with the sequence number of
    the latest `JourneyStarted` of that journey before it; else the episode's own id. A step's
    index is the episode's position among its case's episodes."""
    latest: dict[str, int] = {}
    steps: dict[str, int] = {}
    found: list[EpisodeKey] = []
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, JourneyStarted):
            latest[payload.journey] = envelope.seq
        elif isinstance(payload, EpisodeStarted):
            episode = payload.episode_id or f"seq-{envelope.seq}"
            if payload.case is not None:
                case = payload.case
            elif payload.journey is not None and payload.journey in latest:
                case = journey_case(payload.journey, latest[payload.journey])
            else:
                case = episode
            step = steps.get(case, 0)
            steps[case] = step + 1
            found.append(
                EpisodeKey(
                    episode=episode,
                    case=case,
                    step=step,
                    journey=payload.journey,
                    seq=envelope.seq,
                    session=payload.session,
                    agent=payload.agent,
                    department=payload.department,
                    task=payload.task_id,
                    split=payload.split,
                    title=payload.title,
                )
            )
    return tuple(found)


def sealed_episodes(log: Log) -> frozenset[str]:
    """The ids of the log's episodes on the sealed split."""
    return frozenset(key.episode for key in episode_keys(log) if key.split == SEALED_SPLIT)


def _part(log: Log) -> tuple[str, Part, int] | None:
    started = next((e.payload for e in log if isinstance(e.payload, ExperimentStarted)), None)
    if started is None:
        return None
    if any(isinstance(e.payload, ComparisonRegistered) for e in log):
        return started.experiment, "proof", started.seed
    if any(isinstance(e.payload, ScenariosRan) for e in log):
        return started.experiment, "loop", started.seed + 1
    return started.experiment, "other", started.seed


def experiment_runs(logs: Mapping[str, Log]) -> tuple[ExperimentRun, ...]:
    """The runs of every experiment, by experiment and then position (note 150 §1 and §3). A
    run that names its experiment (`ExperimentStarted`) is a loop when it holds a run of the
    processes, a proof run when it registers a comparison, else `other`; a loop's number is its
    seed plus one, which is its order in a chained experiment. A run that names no experiment
    and is the source of a loop's start is that experiment's baseline condition."""
    rows: dict[tuple[str, str], ExperimentRun] = {}
    for run, log in logs.items():
        found = _part(log)
        if found is None:
            continue
        experiment, part, position = found
        rows[(experiment, run)] = ExperimentRun(
            experiment=experiment, run=run, part=part, position=position
        )
    named = {run for _, run in rows}
    for (experiment, run), row in tuple(rows.items()):
        if row.part != "loop":
            continue
        for envelope in logs[run]:
            payload = envelope.payload
            if not isinstance(payload, ScenariosRan) or payload.source is None:
                continue
            source = payload.source
            if source in logs and source not in named:
                rows.setdefault(
                    (experiment, source),
                    ExperimentRun(experiment=experiment, run=source, part="baseline", position=0),
                )
    order: dict[Part, int] = {"baseline": 0, "loop": 1, "proof": 2, "other": 3}
    return tuple(
        sorted(rows.values(), key=lambda r: (r.experiment, order[r.part], r.position, r.run))
    )
