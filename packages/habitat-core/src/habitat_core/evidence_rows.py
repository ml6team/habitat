"""Design note 167: the harness's recorded events as rows of evidence.

A survey is the source (a fixed benchmark sample) and the first observation of the start's
configuration; a later observe is an observation of the configuration it was played on; a
replay is an experiment's arm. Pure: the shell gives the events and each task's partition.
"""

from collections.abc import Iterable, Mapping, Sequence

from .classes import base_task
from .events import ObservationRecorded, SurveyRecorded, VisitsReplayed
from .evidence import (
    ArmName,
    EvaluationRegister,
    EvidenceRow,
    ObservationKey,
    Origin,
    Part,
    WorkKey,
    reduce_evidence,
)
from .lab_types import LabConfig, VisitRecord, lab_config_id

Parts = Mapping[str, str]


def agent_digest(config: LabConfig, agent: str) -> str:
    """The digest of what one agent runs with: another agent's change leaves it the same."""
    return lab_config_id(config.of_agent(agent))


def part_of(parts: Parts, task: str) -> Part | None:
    """A task's partition, by its base task; none when control assigned it none."""
    found = parts.get(base_task(task)) or parts.get(task)
    if found == "learning":
        return "learning"
    if found == "held_out":
        return "held_out"
    return "sealed" if found == "sealed" else None


def _row(
    visit: VisitRecord,
    origin: Origin,
    *,
    environment: str,
    parts: Parts,
    digest: str,
    replicate: int = 0,
    batch: int = 0,
    agent: str = "",
    experiment: str = "",
    purpose: str = "",
    candidate: str = "",
    arm: ArmName | None = None,
    look: int | None = None,
) -> EvidenceRow:
    kind = visit.failure.turn.kind if visit.failure is not None else ""
    failed = visit.outcome != "pass"
    return EvidenceRow(
        origin=origin,
        key=ObservationKey(
            run=visit.run, case_id=visit.task, episode=visit.episode, replicate=replicate
        ),
        work=WorkKey(environment=environment, department=visit.store, family=base_task(visit.task)),
        part=part_of(parts, visit.task), agent=agent or visit.agent,
        outcome="fail" if failed else "pass",
        symptoms=(kind,) if failed and kind else (), failure=kind if failed else "",
        digest=digest, batch=batch, experiment=experiment, purpose=purpose,
        candidate=candidate, arm=arm, look=look,
    )  # fmt: skip


def survey_rows(survey: SurveyRecorded, *, environment: str, parts: Parts) -> list[EvidenceRow]:
    """A survey's visits as source rows. A survey recorded without its configuration (before
    11 Dec 2026) has no digest: its plays are then current for no configuration."""
    digest = agent_digest(survey.config, survey.agent) if survey.config is not None else ""
    return [
        _row(v, "source", environment=environment, parts=parts, digest=digest, agent=survey.agent)
        for v in survey.visits
    ]


def observation_rows(
    observed: ObservationRecorded, *, environment: str, parts: Parts, batch: int
) -> list[EvidenceRow]:
    """A later observe's visits as observation rows of the batch `batch` (from 1)."""
    digest = agent_digest(observed.config, observed.agent)
    return [
        _row(
            v, "observation", environment=environment, parts=parts, digest=digest,
            batch=batch, agent=observed.agent,
        )
        for v in observed.visits
    ]  # fmt: skip


def replay_rows(
    replayed: VisitsReplayed,
    *,
    environment: str,
    parts: Parts,
    experiment: str,
    start: LabConfig | None = None,
) -> list[EvidenceRow]:
    """A replay's two arms as experiment rows, each play its target's replicate from 1. An
    arm read from the record (`unchanged_from`) was played by another replay and adds no
    row here. `start` is the configuration of the arm without the change, when known.

    Design note 169 (B169.7): a replay that records its assignments (`assigned`) names each
    play's replicate, so a later look's plays are replicates 2 and 3, not 1 again."""
    candidate = lab_config_id(replayed.candidate)
    found: list[EvidenceRow] = []
    arms: Sequence[tuple[ArmName, tuple[tuple[VisitRecord, ...], ...], str]] = (
        ("changed", replayed.changed, agent_digest(replayed.candidate, replayed.agent)),
        (
            "unchanged",
            () if replayed.unchanged_from else replayed.unchanged,
            agent_digest(start, replayed.agent) if start is not None else "",
        ),
    )
    for arm, plays, digest in arms:
        for t, target in enumerate(plays):
            numbers = (
                replayed.assigned[t] if t < len(replayed.assigned)
                else tuple(range(1, len(target) + 1))
            )  # fmt: skip
            for replicate, visit in zip(numbers, target, strict=False):
                found.append(
                    _row(
                        visit, "experiment", environment=environment, parts=parts,
                        digest=digest, replicate=replicate, agent=replayed.agent,
                        experiment=experiment, purpose=replayed.purpose or "",
                        candidate=candidate, arm=arm, look=replayed.look,
                    )
                )  # fmt: skip
    return found


def experiment_rows(
    replayed: VisitsReplayed, parts: Parts, experiment: str, start: LabConfig | None
) -> list[EvidenceRow]:
    """Design note 169, part 1 (B169.1, B169.17): a replay as rows of the experiment history.
    A held-out replay's tasks are held-out work whatever the partition map says: a class may
    hold out tasks of the learning partition, and every use of them is registered. Design note
    170 (B170.20): a confirmation's replays are held-out uses the same way."""
    if replayed.purpose in ("held_out", "confirmation"):
        parts = {**parts, **{base_task(t.task): "held_out" for t in replayed.targets}}
    return replay_rows(replayed, environment="", parts=parts, experiment=experiment, start=start)


def register_of(replays: Iterable[tuple[str, VisitsReplayed]]) -> EvaluationRegister:
    """B169.17: control's evaluation register over replays, each with the experiment it was
    played for: per held-out group, every use with its experiment, purpose, candidate and
    look. A pure reading of the logs, for the report and the CLI; no agent reads it."""
    rows = [row for experiment, r in replays for row in experiment_rows(r, {}, experiment, None)]
    return reduce_evidence(rows).evaluation


def dominant_symptom(visits: Sequence[VisitRecord]) -> str | None:
    """The located kind most of `visits`' failures share, the first by name on a tie; none
    when no failure is located. A plan's symptom is this over the failed learning visits of
    its diagnosis's class on the survey it was made from."""
    counts: dict[str, int] = {}
    for visit in visits:
        if visit.outcome != "pass" and visit.failure is not None:
            kind = visit.failure.turn.kind
            counts[kind] = counts.get(kind, 0) + 1
    if not counts:
        return None
    return min(counts, key=lambda kind: (-counts[kind], kind))
