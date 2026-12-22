"""Design note 167 in control: the record of an experiment read as evidence.

A thin adapter. It gathers what the experiment recorded (surveys, later observes), asks the
executor for each task's partition, and gives the rows to `habitat_core.evidence`. Everything
it returns is a function of the logs, so a run stopped anywhere reads the same.
"""

# pyright: reportPrivateUsage=false

from collections.abc import Mapping, Sequence

from habitat_core.events import (
    ClassNamed,
    ObservationRecorded,
    PlanRecorded,
    SurveyRecorded,
    VisitsReplayed,
)
from habitat_core.evidence import (
    Evidence,
    EvidenceRow,
    reduce_evidence,
    residual,
)
from habitat_core.evidence_rows import (
    agent_digest,
    dominant_symptom,
    experiment_rows,
    observation_rows,
    survey_rows,
)
from habitat_core.harness_loop import PlanResidual, plans_in_effect
from habitat_core.lab_types import VisitRecord

from habitat_control.shell.lab_harness import _Loop
from habitat_control.shell.lab_scenarios import _scenarios


def enabled(loop: _Loop) -> bool:
    """B167.9: whether the spec sets `harness.evidence`."""
    harness = loop.spec.harness
    return harness is not None and harness.evidence is not None


def _of[T](payloads: Sequence[object], kind: type[T]) -> list[T]:
    return [p for p in payloads if isinstance(p, kind)]


def evidence_of(loop: _Loop, history: Sequence[object]) -> Evidence:
    """The experiment's surveys and later observes as the four records, each named agent on
    its digest of the configuration in effect."""
    harness = loop.spec.harness
    assert harness is not None
    executor = _scenarios(loop.runner)
    parts: dict[str, str] = {}
    surveys = _of(history, SurveyRecorded)
    for agent in harness.agents:
        found = dict(executor.partitions(agent, loop.plan.stores[agent]))
        if not found:
            # A record with no partitions holds out nothing (B159.46): the agent's surveyed
            # tasks are learning work, as its observes play them.
            found = {t: "learning" for s in surveys if s.agent == agent for t in s.tasks}
        parts |= found
    rows: list[EvidenceRow] = []
    for survey in surveys:
        rows += survey_rows(survey, environment="", parts=parts)
    for batch, observed in enumerate(_of(history, ObservationRecorded), start=1):
        rows += observation_rows(observed, environment="", parts=parts, batch=batch)
    if (harness.evidence or 1) >= 2:
        # Design note 169, part 1 (B169.1): every play of the lab is a row of the experiment
        # history, so no replay can be read as source work.
        for replayed in _of(history, VisitsReplayed):
            rows += experiment_rows(replayed, parts, loop.experiment, loop.start.config)
    return reduce_evidence(
        rows,
        incumbent={agent: agent_digest(loop.start.config, agent) for agent in harness.agents},
    )


def _symptom(
    plan: PlanRecorded, history: Sequence[object], surveys: Mapping[str, SurveyRecorded]
) -> tuple[str, str] | None:
    """The agent a plan is about and its symptom: the located kind most of the failed
    learning visits of its diagnosis's class share on the survey the plan was made from."""
    diagnosis = plan.answers[0] if plan.answers else ""
    named = [c for c in _of(history, ClassNamed) if c.diagnosis == diagnosis]
    if not named:
        return None
    found = named[-1].failure_class
    survey = surveys.get(found.agent)
    if survey is None:
        return None
    learning = set(found.learning)
    mine: list[VisitRecord] = [v for v in survey.visits if v.task in learning]
    symptom = dominant_symptom(mine) or dominant_symptom(survey.visits)
    return (found.agent, symptom) if symptom is not None else None


def plan_residuals(
    loop: _Loop, history: Sequence[object], surveys: Mapping[str, SurveyRecorded]
) -> tuple[PlanResidual, ...]:
    """B167.6, B167.17: the residual reading of each plan in effect. A plan whose class or
    symptom cannot be read has none, and is then not continued."""
    plans = {p.record: p for p in _of(history, PlanRecorded)}
    effect = [plans[record] for record in plans_in_effect(history) if record in plans]
    if not effect:
        return ()
    evidence = evidence_of(loop, history)
    found: list[PlanResidual] = []
    for plan in effect:
        named = _symptom(plan, history, surveys)
        if named is None:
            continue
        read = residual(evidence, *named)
        found.append(PlanResidual(plan=plan.record, reading=read.reading, text=read.text))
    return tuple(found)


def observed(
    loop: _Loop, agent: str, plays: int, visits: Sequence[VisitRecord]
) -> ObservationRecorded:
    """B167.23: a later observe of one agent as a batch of its own, on the configuration it
    was played on."""
    return ObservationRecorded(
        loop=loop.number, experiment_run=loop.experiment_run, agent=agent,
        store=loop.plan.stores[agent], config=loop.start.config, plays=plays,
        visits=tuple(visits),
    )  # fmt: skip


def stale_agents(loop: _Loop) -> tuple[str, ...]:
    """B169.10: the spec's agents whose learning plays are all of a configuration no longer
    in effect: a class counted on them waits for an observe."""
    return tuple(agent for agent, plays, stale in current_plays(loop) if not plays and stale)


def current_plays(loop: _Loop) -> tuple[tuple[str, int, int], ...]:
    """B169.22: each of the spec's agents with its learning plays on the configuration in
    effect and its plays of an earlier one."""
    harness = loop.spec.harness
    assert harness is not None
    from habitat_control.shell.lab_moves import _history

    now = evidence_of(loop, _history(loop)).current
    return tuple((agent, len(now.of(agent).plays), now.of(agent).stale) for agent in harness.agents)
