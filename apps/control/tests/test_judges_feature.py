"""Step definitions for features/judges.feature (design notes 079 and 081). Offline: fake
services, scripted judges, a scripted learner."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from habitat_core.context import context_id
from habitat_core.events import (
    Actor,
    EpisodeGraded,
    EpisodeReviewed,
    EpisodeStarted,
    EvaluationScored,
    GateDecided,
    PersonRequested,
    RequestSubject,
)
from habitat_core.gate import ArmSummary, Decision, Reason, SealedEvidence
from habitat_core.judging import rubric_digest
from habitat_core.registry import active_artefact, registry
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.shell.contexts import propose
from habitat_control.shell.gate import GateRun, run_gate
from habitat_control.shell.judges import read_rubrics, score_unjudged
from habitat_control.shell.runner import event_store, run_episode

# The shared steps register as fixtures in judge_steps' namespace; the star import brings
# them into this module.
from .fake_services import REFERENCE, REGISTRY, sealed_summary
from .judge_steps import *  # noqa: F403
from .judge_steps import CANDIDATE, RUN, SEED, JudgeCtx, behaves, candidate_id, scored_by

scenarios("judges.feature")

REPO = REFERENCE.parents[1]
# Every workspace in the repository: the environment, the test fixture and the template
# `habitat init` copies.
WORKSPACES = {
    "commerce-demo": REFERENCE,
    "library-desk": REPO / "fixtures" / "library-desk",
    "scaffold": REPO / "templates" / "scaffold",
}
PERSON = Actor(kind="human", id="operator")
SIMULATED = Actor(kind="simulated_person", id="person.desk_reviewer")
SYSTEM = Actor(kind="system", id="control")


def rubric_file(ctx: JudgeCtx, name: str) -> Path:
    return ctx.root / "constitution" / "judges" / f"{name}.yaml"


# --- Rubrics in the constitution -----------------------------------------------------------


@given(parsers.parse('the reference workspace with a completion rubric named "{name}"'))
def misnamed(ctx: JudgeCtx, name: str) -> None:
    path = rubric_file(ctx, "completion")
    data = yaml.safe_load(path.read_text())
    data["name"] = name
    path.write_text(yaml.safe_dump(data))


@given(parsers.parse('the reference workspace with a quality rubric judged by "{role}"'))
def unknown_role(ctx: JudgeCtx, role: str) -> None:
    path = rubric_file(ctx, "quality")
    data = yaml.safe_load(path.read_text())
    data["judge"] = role
    path.write_text(yaml.safe_dump(data))


@given("the reference workspace without a quality rubric")
def without_quality(ctx: JudgeCtx) -> None:
    rubric_file(ctx, "quality").unlink()


@when("the judges are checked")
def check(ctx: JudgeCtx) -> None:
    result = CliRunner().invoke(app, ["judges", "check", "--workspace", str(ctx.root)])
    ctx.extra["exit"] = result.exit_code
    ctx.output = result.output


@then(parsers.parse('the check fails naming "{first}" and "{second}"'))
def fails_naming_two(ctx: JudgeCtx, first: str, second: str) -> None:
    assert ctx.extra["exit"] == 2, ctx.output
    line = next(line for line in ctx.output.splitlines() if first in line)
    assert second in line
    assert "FAIL  judges" in ctx.output


@then(parsers.re(r'the check fails naming "(?P<text>[^"]+)"$'))
def fails_naming(ctx: JudgeCtx, text: str) -> None:
    assert ctx.extra["exit"] == 2, ctx.output
    assert text in ctx.output
    assert "FAIL  judges" in ctx.output


@when("the judges of every example workspace are checked")
def check_examples(ctx: JudgeCtx) -> None:
    found: dict[str, tuple[int, str]] = {}
    for name, root in WORKSPACES.items():
        result = CliRunner().invoke(app, ["judges", "check", "--workspace", str(root)])
        found[name] = (result.exit_code, result.output)
    ctx.extra["examples"] = found


@then(parsers.parse('each passes with the rubrics "{first}" and "{second}"'))
def examples_pass(ctx: JudgeCtx, first: str, second: str) -> None:
    for name, (code, output) in ctx.extra["examples"].items():
        assert code == 0, (name, output)
        assert f"ok    judges ({first}, {second})" in output, (name, output)


# --- Judging episodes ----------------------------------------------------------------------


@when(parsers.parse('agent "{agent}" runs train task "{task}" without judges'))
def run_unjudged(ctx: JudgeCtx, agent: str, task: str) -> None:
    ctx.finished = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent=agent, seed=1,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@when(parsers.parse('agent "{agent}" runs train task "{task}" with the judges'))
def run_judged(ctx: JudgeCtx, agent: str, task: str) -> None:
    ctx.finished = run_episode(
        ctx.settings(judged=True), REGISTRY, department="retail", task_id=task, agent=agent,
        seed=1, run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@then("no EvaluationScored is recorded")
def none_recorded(ctx: JudgeCtx) -> None:
    assert ctx.scores() == []


@then("the episode's result says the judges are off")
def judges_off(ctx: JudgeCtx) -> None:
    assert ctx.finished is not None
    assert ctx.finished.judge_host is None
    assert ctx.finished.judged == ()


@then(
    parsers.parse(
        "the log records {count:d} EvaluationScored for the episode by the system, after its "
        "EpisodeGraded"
    )
)
def recorded_after(ctx: JudgeCtx, count: int) -> None:
    assert ctx.finished is not None
    log = ctx.loaded().log
    graded = next(
        e.seq
        for e in log
        if isinstance(e.payload, EpisodeGraded) and e.payload.episode_id == ctx.finished.episode_id
    )
    found = [
        e
        for e in log
        if isinstance(e.payload, EvaluationScored)
        and e.payload.episode_id == ctx.finished.episode_id
    ]
    assert len(found) == count
    assert all(e.actor.kind == "system" and e.seq > graded for e in found)


@then(parsers.parse('each names its rubric\'s digest, its judge role and the host "{host}"'))
def names_digest(ctx: JudgeCtx, host: str) -> None:
    assert ctx.finished is not None
    rubrics = read_rubrics(ctx.root, ctx.settings().workspace)
    assert rubrics is not None
    assert not isinstance(rubrics, tuple)
    for score in scored_by(ctx.loaded().log, ctx.finished.episode_id):
        rubric = rubrics.get(score.rubric)
        assert rubric is not None
        assert score.rubric_digest == rubric_digest(rubric)
        assert score.judge == f"judge.{score.rubric}"
        assert score.host == host


@then(parsers.parse("the completion score is {value:g} with the scripted feedback"))
def completion_score(ctx: JudgeCtx, value: float) -> None:
    assert ctx.finished is not None
    found = next(
        s for s in scored_by(ctx.loaded().log, ctx.finished.episode_id) if s.rubric == "completion"
    )
    assert (found.score, found.feedback) == (value, "Handled and told.")


@then(parsers.parse('the episode\'s quality judge is unscored with a reason mentioning "{text}"'))
def quality_unscored(ctx: JudgeCtx, text: str) -> None:
    assert ctx.finished is not None
    quality = next(s for s in ctx.finished.judged if s.rubric == "quality")
    assert quality.score is None
    assert text in quality.reason


@then("every episode of the round has a completion and a quality EvaluationScored")
def round_scored(ctx: JudgeCtx) -> None:
    log = ctx.loaded().log
    round_episodes = [
        e.payload.episode_id
        for e in log
        if isinstance(e.payload, EpisodeGraded) and e.payload.task_id == "7"
    ]
    assert len(round_episodes) == 2
    for episode in round_episodes:
        assert sorted(s.rubric for s in scored_by(log, episode)) == ["completion", "quality"]


@then("every job result the learner received carried both judges' scores")
def results_carried(ctx: JudgeCtx) -> None:
    assert len(ctx.results) == 2
    for result in ctx.results:
        assert result.judge_host == "scripted"
        assert {(s.rubric, s.score) for s in result.judges} == {
            ("completion", 1.0),
            ("quality", 0.5),
        }


# --- The gate ------------------------------------------------------------------------------


@given(parsers.parse('a run in which "{agent}" has a proposed candidate context'))
def proposed_candidate(ctx: JudgeCtx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip
    propose(
        ctx.settings(), RUN, agent, CANDIDATE,
        parent=context_id(SEED), improver="gepa", round_id="r1",
    )  # fmt: skip


def judged_sealed() -> SealedEvidence:
    found = sealed_summary(0.62, 0.60)

    def judged(arm: ArmSummary) -> ArmSummary:
        return arm.model_copy(update={"completion": 0.9, "quality": 0.7})

    pooled = found.pooled.model_copy(
        update={
            "candidate": judged(found.pooled.candidate),
            "incumbent": judged(found.pooled.incumbent),
        }
    )
    return found.model_copy(update={"pooled": pooled})


@when("the gate decides on the candidate with the judges and a sealed answer with judged arms")
def gate_decides(ctx: JudgeCtx) -> None:
    ctx.fakes.sealed = judged_sealed()
    ctx.extra["gate"] = run_gate(
        ctx.settings(judged=True), REGISTRY, agent="ava", candidate=candidate_id(), run_id=RUN,
        approve=lambda _: None, person=PERSON, full=True, client=ctx.fakes.client,
    )  # fmt: skip


@then("every validation episode of the gate has a completion and a quality EvaluationScored")
def validation_scored(ctx: JudgeCtx) -> None:
    log = ctx.loaded().log
    splits = {
        (e.payload.department, e.payload.task_id): e.payload.split
        for e in log
        if isinstance(e.payload, EpisodeStarted)
    }
    validation = [
        e.payload.episode_id
        for e in log
        if isinstance(e.payload, EpisodeGraded)
        and splits[(e.payload.department, e.payload.task_id)] == "validation"
    ]
    assert len(validation) == 6  # retail 7 and 8, airline 28; two arms
    for episode in validation:
        assert sorted(s.rubric for s in scored_by(log, episode)) == ["completion", "quality"]


@then(
    parsers.parse(
        "the decision's validation evidence has completion {completion:g} and quality "
        "{quality:g} for both arms"
    )
)
def evidence_scored(ctx: JudgeCtx, completion: float, quality: float) -> None:
    ran: GateRun = ctx.extra["gate"]
    decided = next(e.payload for e in ctx.loaded().log if isinstance(e.payload, GateDecided))
    for summary in (ran.evidence.validation, decided.validation):
        assert summary is not None
        for arm in (summary.candidate, summary.incumbent):
            assert (arm.completion, arm.quality) == (completion, quality)


@then("the sealed request carried the scripted answers and no sealed score was recorded in the log")
def sealed_request(ctx: JudgeCtx) -> None:
    (request,) = ctx.fakes.sealed_requests
    answers = request["judges"]["scripted"]["answers"]
    assert {a["rubric"] for a in answers} == {"completion", "quality"}
    assert request["judges"]["endpoints"] == {}
    graded = {
        e.payload.episode_id for e in ctx.loaded().log if isinstance(e.payload, EpisodeGraded)
    }
    assert {s.episode_id for s in ctx.scores()} <= graded
    decided = next(e.payload for e in ctx.loaded().log if isinstance(e.payload, GateDecided))
    assert decided.sealed is not None
    assert decided.sealed.pooled.candidate.completion == 0.9


# --- Judging recorded episodes -------------------------------------------------------------


@given(
    parsers.parse(
        'a run in which "{agent}" ran train task "{train}" and validation task "{validation}" '
        "without judges"
    )
)
def ran_unjudged(ctx: JudgeCtx, agent: str, train: str, validation: str) -> None:
    for task in (train, validation):
        run_episode(
            ctx.settings(), REGISTRY, department="retail", task_id=task, agent=agent, seed=0,
            run_id=RUN, client=ctx.fakes.client,
        )  # fmt: skip


@when("the run's unscored episodes are judged")
def judge_recorded(ctx: JudgeCtx) -> None:
    assert ctx.judges is not None
    ctx.extra["judged"] = score_unjudged(
        ctx.settings(), REGISTRY, run_id=RUN, judges=ctx.judges, client=ctx.fakes.client
    )


@then("both episodes have a completion and a quality EvaluationScored")
def both_scored(ctx: JudgeCtx) -> None:
    log = ctx.loaded().log
    episodes = [e.payload.episode_id for e in log if isinstance(e.payload, EpisodeGraded)]
    assert len(episodes) == 2
    for episode in episodes:
        assert sorted(s.rubric for s in scored_by(log, episode)) == ["completion", "quality"]


@then("judging the run's unscored episodes again records nothing")
def again_nothing(ctx: JudgeCtx) -> None:
    assert ctx.judges is not None
    before = len(ctx.loaded().log)
    judged = score_unjudged(
        ctx.settings(), REGISTRY, run_id=RUN, judges=ctx.judges, client=ctx.fakes.client
    )
    assert judged == 0
    assert len(ctx.loaded().log) == before


# --- Calibration -----------------------------------------------------------------------------


@given("a run with completion and quality scores and reviews by a real and a simulated person")
def reviewed_run(ctx: JudgeCtx, monkeypatch: pytest.MonkeyPatch) -> None:
    write_scripted = ctx.root / "answers.yaml"
    write_scripted.write_text(
        yaml.safe_dump(
            {
                "version": 0,
                "answers": [
                    {"rubric": "completion", "answer": '{"score": 0.9, "feedback": "done"}'},
                    {"rubric": "quality", "answer": '{"score": 0.2, "feedback": "sloppy"}'},
                ],
            }
        )
    )
    from habitat_control.shell.judges import judges_from

    ctx.judges = judges_from(f"scripted:{write_scripted}", ctx.root, ctx.settings().workspace)
    episodes: list[str] = []
    for task in ("1", "2"):
        done = run_episode(
            ctx.settings(judged=True), REGISTRY, department="retail", task_id=task, agent="ava",
            seed=0, run_id=RUN, client=ctx.fakes.client,
        )  # fmt: skip
        episodes.append(done.episode_id)
    store = event_store(ctx.settings(), RUN)
    now = datetime.now(UTC)

    def review(episode: str, task: str, verdict: str, actor: Actor, request: int | None) -> None:
        store.append(
            EpisodeReviewed(
                episode_id=episode, agent="ava", department="retail", task_id=task,
                verdict=verdict,  # type: ignore[arg-type]
                note="checked", request=request,
            ),
            actor,
            now,
        )  # fmt: skip

    for episode, task in zip(episodes, ("1", "2"), strict=True):
        raised = store.append(
            PersonRequested(
                route="review_desk", loop="on", purpose="verification", reason="autonomy_sample",
                subject=RequestSubject(kind="episode", id=episode),
                answerers=("human", "simulated_person"), agent="ava", department="retail",
            ),
            SYSTEM,
            now,
        )  # fmt: skip
        review(episode, task, "ok", SIMULATED, raised.seq)
        review(episode, task, "ok" if task == "1" else "rework", PERSON, None)
    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))


@when("the judges' calibration is printed for the run")
def print_calibration(ctx: JudgeCtx) -> None:
    result = CliRunner().invoke(
        app, ["judges", "calibration", "--workspace", str(ctx.root), "--run", RUN]
    )
    assert result.exit_code == 0, result.output
    ctx.output = result.output


@then("it prints a row per rubric with real and simulated labels and agreement apart")
def calibration_rows(ctx: JudgeCtx) -> None:
    completion = next(line for line in ctx.output.splitlines() if line.startswith("completion"))
    quality = next(line for line in ctx.output.splitlines() if line.startswith("quality"))
    # Completion 0.9 reads as done: real people said ok and rework (1 of 2), simulated ok twice.
    assert "real 2 labels, agreement 0.50" in completion
    assert "simulated 2 labels, agreement 1.00" in completion
    # Quality 0.2 reads as not acceptable: real agree on the rework only; simulated on none.
    assert "real 2 labels, agreement 0.50" in quality
    assert "simulated 2 labels, agreement 0.00" in quality
    assert "simulated person against real people: 2 labels, agreement 0.50" in ctx.output


@then(parsers.parse("it says the floor of {labels:d} labels at {agreement:g} is not met"))
def floor_said(ctx: JudgeCtx, labels: int, agreement: float) -> None:
    assert f"floor ({labels} real labels at {agreement:.2f}) not met" in ctx.output


# --- The gate reads the completion judge's calibration (note 081, amended) -----------------


@given(
    parsers.parse(
        'a run in which "{agent}" has a proposed candidate context that passes validation'
    )
)
def proposed_passing(ctx: JudgeCtx, agent: str) -> None:
    proposed_candidate(ctx, agent)
    ctx.fakes.behaviour = behaves(passes=True)


def calibration_reviews(ctx: JudgeCtx, labels: int, against: int, reviewer: Actor) -> None:
    """`labels` episodes the completion judge said were done (0.9), each reviewed once by
    `reviewer`: `against` of them `rework` (not done), the rest `ok`."""
    store = event_store(ctx.settings(), RUN)
    found = read_rubrics(ctx.root, ctx.settings().workspace)
    assert found is not None
    assert not isinstance(found, tuple)
    completion = found.get("completion")
    assert completion is not None
    now = datetime.now(UTC)
    for index in range(labels):
        episode = f"calibration-{index:03d}"
        store.append(
            EvaluationScored(
                episode_id=episode, agent="ava", department="retail", task_id="1",
                rubric="completion", rubric_digest=rubric_digest(completion),
                judge=completion.judge, host="scripted", score=0.9, feedback="done",
            ),
            SYSTEM,
            now,
        )  # fmt: skip
        # A simulated person answers only a request that names it (note 060).
        request = (
            store.append(
                PersonRequested(
                    route="review_desk", loop="on", purpose="verification",
                    reason="autonomy_sample", subject=RequestSubject(kind="episode", id=episode),
                    answerers=("human", "simulated_person"), agent="ava", department="retail",
                ),
                SYSTEM,
                now,
            ).seq
            if reviewer.kind == "simulated_person"
            else None
        )  # fmt: skip
        store.append(
            EpisodeReviewed(
                episode_id=episode, agent="ava", department="retail", task_id="1",
                verdict="rework" if index < against else "ok", note="checked", request=request,
            ),
            reviewer,
            now,
        )  # fmt: skip


@given(
    parsers.parse(
        "{labels:d} episodes of the run reviewed by {who} people, {against:d} of them against "
        "the completion judge"
    )
)
def reviewed_episodes(ctx: JudgeCtx, labels: int, who: str, against: int) -> None:
    calibration_reviews(ctx, labels, against, PERSON if who == "real" else SIMULATED)


def completion_fell(before: float, after: float) -> SealedEvidence:
    found = sealed_summary(0.62, 0.60)
    pooled = found.pooled.model_copy(
        update={
            "candidate": found.pooled.candidate.model_copy(update={"completion": after}),
            "incumbent": found.pooled.incumbent.model_copy(update={"completion": before}),
        }
    )
    return found.model_copy(update={"pooled": pooled})


@when(
    parsers.parse(
        "the gate decides on the candidate with sealed arms whose completion fell from "
        "{before:g} to {after:g}"
    )
)
def gate_with_completion(ctx: JudgeCtx, before: float, after: float) -> None:
    ctx.fakes.sealed = completion_fell(before, after)
    asked: list[Decision] = []

    def approve(decision: Decision) -> bool | None:
        asked.append(decision)
        return None

    ctx.extra["asked"] = asked
    ctx.extra["gate"] = run_gate(
        ctx.settings(), REGISTRY, agent="ava", candidate=candidate_id(), run_id=RUN,
        approve=approve, person=PERSON, client=ctx.fakes.client,
    )  # fmt: skip


def completion_reason(ctx: JudgeCtx) -> Reason:
    ran: GateRun = ctx.extra["gate"]
    return next(r for r in ran.decision.reasons if r.rule == "completion")


@then(
    parsers.parse('the completion reason is "{verdict}", names a drop of {drop} and says "{text}"')
)
def completion_with_drop(ctx: JudgeCtx, verdict: str, drop: str, text: str) -> None:
    reason = completion_reason(ctx)
    assert reason.verdict == verdict, reason
    assert f"a drop of {drop}" in reason.text, reason.text
    assert text in reason.text, reason.text
    recorded = next(e.payload for e in ctx.loaded().log if isinstance(e.payload, GateDecided))
    assert reason in recorded.reasons


@then(parsers.parse('the completion reason is "{verdict}" and says "{text}"'))
def completion_says(ctx: JudgeCtx, verdict: str, text: str) -> None:
    reason = completion_reason(ctx)
    assert reason.verdict == verdict, reason
    assert text in reason.text, reason.text


@then(parsers.parse('the decision is "{outcome}"'))
def decision_is(ctx: JudgeCtx, outcome: str) -> None:
    ran: GateRun = ctx.extra["gate"]
    assert ran.decision.outcome == outcome, ran.decision.reasons


@then("a person was asked about the decision")
def person_asked(ctx: JudgeCtx) -> None:
    ran: GateRun = ctx.extra["gate"]
    assert ctx.extra["asked"] == [ran.decision]
    requests = [
        e.payload
        for e in ctx.loaded().log
        if isinstance(e.payload, PersonRequested) and e.payload.route == "gate"
    ]
    assert [r.subject for r in requests] == [RequestSubject(kind="decision", id=str(ran.seq))], (
        requests
    )


@then("the candidate was not promoted")
def not_promoted(ctx: JudgeCtx) -> None:
    ran: GateRun = ctx.extra["gate"]
    assert not ran.promoted
    assert active_artefact(registry(ctx.loaded().log), "ava", "context") == context_id(SEED)


# --- Design note 097: evalsync in control's image ---------------------------------------------

CHECKOUT = Path("/checkout")


@when(
    parsers.parse(
        'the langfuse host\'s command for "{command}" is built with HABITAT_EVALSYNC_PYTHON '
        '"{python}"'
    )
)
def image_command(ctx: JudgeCtx, command: str, python: str) -> None:
    from habitat_control.shell.judges import host_command

    ctx.extra["command"] = host_command(
        "langfuse", command, {"HABITAT_EVALSYNC_PYTHON": python}, lambda: CHECKOUT
    )


@when(
    parsers.parse(
        'the langfuse host\'s command for "{command}" is built without HABITAT_EVALSYNC_PYTHON'
    )
)
def native_command(ctx: JudgeCtx, command: str) -> None:
    from habitat_control.shell.judges import host_command

    ctx.extra["command"] = host_command("langfuse", command, {}, lambda: CHECKOUT)


@then(parsers.parse('the command is "{text}"'))
def command_is(ctx: JudgeCtx, text: str) -> None:
    assert " ".join(ctx.extra["command"]) == text.replace("<checkout>", str(CHECKOUT))


def test_completion_calibration_reads_the_workspace_rubric_and_real_reviews(
    tmp_path: Path,
) -> None:
    """Note 081, for the gate's completion guard: the completion judge's agreement with real
    people's reviews in a run's log; none without a completion rubric."""
    from habitat_control.shell.judges import completion_calibration

    from .fake_services import copy_reference, settings_for

    root = copy_reference(tmp_path)
    settings = settings_for(root, tmp_path / "runs")
    found = completion_calibration(settings, ())
    assert found is not None
    assert (found.rubric, found.labels, found.agreement) == ("completion", 0, None)
    (root / "constitution" / "judges" / "completion.yaml").unlink()
    (root / "constitution" / "judges" / "quality.yaml").unlink()
    (root / "constitution" / "judges").rmdir()
    assert completion_calibration(settings_for(root, tmp_path / "runs"), ()) is None
