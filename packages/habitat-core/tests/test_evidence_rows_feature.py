"""Step definitions for features/evidence_rows.feature (design note 167: surveys, later
observes and replays read as rows of evidence). The counts are the aggregates of the review
of 16 Dec 2026; every visit is made here."""

from dataclasses import dataclass, field
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.events import ObservationRecorded, SurveyRecorded, VisitsReplayed
from habitat_core.evidence import Evidence, EvidenceRow, learner_view, reduce_evidence, residual
from habitat_core.evidence_rows import (
    agent_digest,
    dominant_symptom,
    observation_rows,
    replay_rows,
    survey_rows,
)
from habitat_core.lab_types import (
    AgentPieces,
    LabConfig,
    ReplayVerdict,
    VisitRecord,
    VisitTarget,
)

scenarios("../features/evidence_rows.feature")

START = LabConfig(
    agents={"dev": AgentPieces(context="sha256:dev-0"), "kai": AgentPieces(context="sha256:kai-0")}
)
VERDICT = ReplayVerdict.model_validate(
    {"replays": 1, "passed_with": 0, "passed_without": 0, "wins": 0, "losses": 0,
     "seconds_with": None, "seconds_without": None, "adopted": False, "route": "quality",
     "text": "made here"}
)  # fmt: skip


@dataclass
class Ctx:
    config: LabConfig = START
    surveys: list[SurveyRecorded] = field(default_factory=list[SurveyRecorded])
    observed: list[ObservationRecorded] = field(default_factory=list[ObservationRecorded])
    replays: list[tuple[str, VisitsReplayed]] = field(
        default_factory=list[tuple[str, VisitsReplayed]]
    )
    parts: dict[str, str] = field(default_factory=dict[str, str])
    evidence: Evidence | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _visit(agent: str, task: str, run: str, kind: str = "", n: int = 0) -> VisitRecord:
    failure: dict[str, Any] | None = (
        {"agent": agent, "turn": {"kind": kind, "action": 3, "turn": 5, "text": "made here"}}
        if kind
        else None
    )
    return VisitRecord.model_validate(
        {"store": "airline", "task": task, "agent": agent, "episode": f"{run}-{task}-{n}",
         "run": run, "outcome": "fail" if kind else "pass", "failure": failure}
    )  # fmt: skip


def _found(ctx: Ctx) -> Evidence:
    assert ctx.evidence is not None
    return ctx.evidence


@given(
    parsers.parse(
        'a survey of "{agent}" with {visits:d} learning visits, {failed:d} failed at a transfer'
    )
)
def survey(ctx: Ctx, agent: str, visits: int, failed: int) -> None:
    tasks = [f"{agent}-{n}" for n in range(visits)]
    ctx.parts |= dict.fromkeys(tasks, "learning")
    ctx.surveys.append(
        SurveyRecorded(
            agent=agent, store="airline", tasks=tuple(tasks), config=START,
            visits=tuple(
                _visit(agent, task, "survey", "transfer" if n < failed else "")
                for n, task in enumerate(tasks)
            ),
        )
    )  # fmt: skip


@given(parsers.parse('a survey of "{agent}" recorded without its configuration'))
def survey_bare(ctx: Ctx, agent: str) -> None:
    survey(ctx, agent, 11, 6)
    ctx.surveys[-1] = ctx.surveys[-1].model_copy(update={"config": None})


@given(parsers.parse("the survey also played {count:d} held-out tasks"))
def survey_held(ctx: Ctx, count: int) -> None:
    last = ctx.surveys[-1]
    tasks = [f"held-{n}" for n in range(count)]
    ctx.parts |= dict.fromkeys(tasks, "held_out")
    ctx.surveys[-1] = last.model_copy(
        update={
            "visits": (*last.visits, *(_visit(last.agent, t, "survey", "transfer") for t in tasks))
        }
    )


def _replay(experiment: int, tasks: list[str], *, from_record: bool = False) -> VisitsReplayed:
    run = f"exp-{experiment}"
    targets = tuple(
        VisitTarget(
            scenario="survey", journey="survey", visit=0, store="airline", task=task,
            run="survey", episode=f"survey-{task}-0", agent="dev",
        )
        for task in tasks
    )  # fmt: skip
    return VisitsReplayed(
        step=0, layer="prompt", agent="dev",
        candidate=START.with_pieces("dev", AgentPieces(context=f"sha256:dev-{experiment}")),
        targets=targets,
        changed=tuple((_visit("dev", t, run, "transfer", 1),) for t in tasks),
        unchanged=tuple((_visit("dev", t, run, "transfer", 2),) for t in tasks),
        verdict=VERDICT, purpose="held_out", look=1,
        unchanged_from=("exp-0",) if from_record else (),
    )  # fmt: skip


@given(
    parsers.parse(
        "{experiments:d} experiments' replays of {tasks:d} held-out tasks, each failed at a "
        "transfer"
    )
)
def replays(ctx: Ctx, experiments: int, tasks: int) -> None:
    named = [f"held-{n}" for n in range(tasks)]
    ctx.parts |= dict.fromkeys(named, "held_out")
    ctx.replays += [(str(e), _replay(e, named)) for e in range(1, experiments + 1)]


@given(
    parsers.parse(
        "a replay of {tasks:d} held-out tasks whose arm without the change was read from the record"
    )
)
def replay_read(ctx: Ctx, tasks: int) -> None:
    named = [f"held-{n}" for n in range(tasks)]
    ctx.parts |= dict.fromkeys(named, "held_out")
    ctx.replays.append(("1", _replay(1, named, from_record=True)))


@given(parsers.parse('an adoption that changes the configuration of "{agent}"'))
def adoption(ctx: Ctx, agent: str) -> None:
    ctx.config = START.with_pieces(agent, AgentPieces(context=f"sha256:{agent}-1"))


@given(
    parsers.parse(
        'a later observe of "{agent}" with {visits:d} visits: {wrong:d} wrong writes, '
        "{missing:d} missing write, {talk:d} communication"
    )
)
def observe(ctx: Ctx, agent: str, visits: int, wrong: int, missing: int, talk: int) -> None:
    kinds = ["wrong_write"] * wrong + ["missing_write"] * missing + ["communication"] * talk
    kinds += [""] * (visits - len(kinds))
    ctx.observed.append(
        ObservationRecorded(
            loop=2, experiment_run=1, agent=agent, store="airline", config=ctx.config, plays=1,
            visits=tuple(
                _visit(agent, f"{agent}-{n}", "observe-2", kind) for n, kind in enumerate(kinds)
            ),
        )
    )  # fmt: skip


@when("the events are read as evidence")
def read(ctx: Ctx) -> None:
    rows: list[EvidenceRow] = []
    for found in ctx.surveys:
        rows += survey_rows(found, environment="commerce", parts=ctx.parts)
    for batch, seen in enumerate(ctx.observed, start=1):
        rows += observation_rows(seen, environment="commerce", parts=ctx.parts, batch=batch)
    for experiment, replayed in ctx.replays:
        rows += replay_rows(
            replayed, environment="commerce", parts=ctx.parts, experiment=experiment, start=START
        )
    agents = {s.agent for s in ctx.surveys}
    ctx.evidence = reduce_evidence(
        rows, incumbent={agent: agent_digest(ctx.config, agent) for agent in agents}
    )


@then(parsers.parse("the source snapshot holds {cases:d} cases"))
def holds(ctx: Ctx, cases: int) -> None:
    assert len(_found(ctx).source.cases) == cases


@then(parsers.parse("the register counts {uses:d} uses of each of the {groups:d} held-out groups"))
def register_counts(ctx: Ctx, uses: int, groups: int) -> None:
    found = _found(ctx).evaluation.groups
    assert len(found) == groups
    assert {g.looks for g in found} == {uses}


@then("no held-out group is fresh")
def none_fresh(ctx: Ctx) -> None:
    assert _found(ctx).evaluation.fresh == ()


@then(parsers.parse("the learner view lists {cases:d} cases and counts {held:d} held out"))
def view(ctx: Ctx, cases: int, held: int) -> None:
    found = learner_view(_found(ctx))
    assert (len(found.cases), found.held_out) == (cases, held)
    assert "held-" not in found.model_dump_json()


@then(parsers.parse('the symptom of the survey\'s failed visits is "{kind}"'))
def symptom(ctx: Ctx, kind: str) -> None:
    assert dominant_symptom(ctx.surveys[0].visits) == kind


@then(parsers.parse('the residual of "{kind}" for "{agent}" reads "{reading}"'))
def reads(ctx: Ctx, kind: str, agent: str, reading: str) -> None:
    assert residual(_found(ctx), agent, kind).reading == reading


@then(parsers.parse('the residual\'s text says "{words}"'))
def text_says(ctx: Ctx, words: str) -> None:
    assert words in residual(_found(ctx), "dev", "transfer").text


@then(parsers.parse("the history holds {count:d} replicates"))
def replicates(ctx: Ctx, count: int) -> None:
    assert _found(ctx).history.reproducibility(lambda _: True)[1] == count
