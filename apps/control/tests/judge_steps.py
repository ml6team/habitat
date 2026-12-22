"""Shared context and steps for the judges' and the round measures' control features (design
notes 079 and 082). Offline: fake services and scripted judges."""

import dataclasses
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import EvaluationScored, Log
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobResult,
    ProposedContext,
    ProposedHarness,
)
from pytest_bdd import given, parsers, when

from habitat_control.shell.improve import Round, improve_context, improve_harness
from habitat_control.shell.judges import Judges, judges_from
from habitat_control.shell.runner import Finished, Settings, run_episode

from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

RUN = "commerce-demo"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
BETTER = "Follow the policy. Quote order ids with their #."
CANDIDATE = SEED.model_copy(update={"instructions": {**DEFAULTS, "resolve": BETTER}})
SEED_PROFILE = HarnessProfile(agent="ava", harness=HARNESS)
REPAIRED = HarnessSettings.model_validate({"middleware": ["argument_repair", "loop_guard"]})


class JudgeCtx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.judges: Judges | None = None
        self.results: list[JobResult] = []
        self.round: Round | None = None
        self.finished: Finished | None = None
        self.learner_best = 1
        self.candidate_handoff = False
        self.output = ""
        self.extra: dict[str, Any] = {}

    def settings(self, judged: bool = False) -> Settings:
        base = settings_for(self.root, self.data)
        return dataclasses.replace(base, judges=self.judges) if judged else base

    def loaded(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found

    def scores(self) -> list[EvaluationScored]:
        return [e.payload for e in self.loaded().log if isinstance(e.payload, EvaluationScored)]


@pytest.fixture
def ctx(tmp_path: Path) -> JudgeCtx:
    return JudgeCtx(tmp_path)


def scored_by(log: Log, episode: str) -> list[EvaluationScored]:
    return [
        e.payload
        for e in log
        if isinstance(e.payload, EvaluationScored) and e.payload.episode_id == episode
    ]


def write_answers(ctx: JudgeCtx, answers: list[dict[str, object]]) -> None:
    path = ctx.tmp / "judges.scripted.yaml"
    path.write_text(yaml.safe_dump({"version": 0, "answers": answers}), encoding="utf-8")
    settings = settings_for(ctx.root, ctx.data)
    found = judges_from(f"scripted:{path}", settings.root, settings.workspace)
    assert found is not None
    ctx.judges = found


def answer(score: float, feedback: str) -> str:
    return f'{{"score": {score}, "feedback": "{feedback}"}}'


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('a run in which "{agent}" has the seed context active'))
def seed_active(ctx: JudgeCtx, agent: str) -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@given(
    parsers.parse(
        "scripted judges that score completion {completion:g} and quality {quality:g} on {where}"
    )
)
def scripted_judges(ctx: JudgeCtx, completion: float, quality: float, where: str) -> None:
    department = None if where == "every department" else where
    write_answers(
        ctx,
        [
            {"rubric": "completion", "department": department,
             "answer": answer(completion, "Handled and told.")},
            {"rubric": "quality", "department": department,
             "answer": answer(quality, "Two needless lookups.")},
        ],
    )  # fmt: skip


@given(
    parsers.parse(
        'scripted judges that score completion {completion:g} and answer quality with "{text}"'
    )
)
def scripted_unparseable(ctx: JudgeCtx, completion: float, text: str) -> None:
    write_answers(
        ctx,
        [
            {"rubric": "completion", "answer": answer(completion, "Handled and told.")},
            {"rubric": "quality", "answer": text},
        ],
    )


def behaves(passes: bool, handoff: bool = False):  # type: ignore[no-untyped-def]
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        if resolve == BETTER:
            return ("pass" if passes else "fail"), handoff
        return "fail", False

    return behaviour


@given(
    parsers.parse(
        'a learner that evaluates the seed and one candidate on validation task "{task}" '
        "and proposes the candidate"
    )
)
def learner_proposes(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.behaviour = behaves(passes=True)


def repaired_passes(passes: bool):  # type: ignore[no-untyped-def]
    def behaviour(settings: dict[str, Any], department: str, task: str) -> tuple[Outcome, bool]:
        repaired = "argument_repair" in (settings.get("middleware") or [])
        return ("pass" if repaired and passes else "fail"), False

    return behaviour


@given(
    parsers.parse(
        "a harness learner that evaluates the seed profile and one candidate on validation task "
        '"{task}" and proposes the candidate'
    )
)
def harness_learner_proposes(ctx: JudgeCtx, task: str) -> None:
    ctx.fakes.harness_behaviour = repaired_passes(passes=True)


# --- Scripted learners ---------------------------------------------------------------------


def scripted_learner(ctx: JudgeCtx, task: str = "7"):  # type: ignore[no-untyped-def]
    """Evaluates the seed and one candidate on a validation task (or the tasks a step put in
    `ctx.extra["validation_tasks"]`), keeps every result."""

    def learner(request: ContextRequest, token: str) -> ContextResult:
        headers = {"authorization": f"Bearer {token}"}
        tasks: tuple[str, ...] = ctx.extra.get("validation_tasks", (task,))
        scores: list[float] = []
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for context in (request.active, CANDIDATE):
                found_scores: list[float] = []
                for task_id in tasks:
                    body = {
                        "department": "retail",
                        "task_id": task_id,
                        "context": context.model_dump(mode="json"),
                    }
                    response = http.post("/jobs/episodes", json=body, headers=headers)
                    assert response.status_code == 200, response.text
                    found = JobResult.model_validate(response.json())
                    ctx.results.append(found)
                    found_scores.append(found.reward.score)
                scores.append(sum(found_scores) / len(found_scores))
        ctx.extra["request"] = request
        return ContextResult(
            candidates=(
                ProposedContext(
                    instructions={"resolve": request.active.instructions["resolve"]},
                    parents=(),
                    validation=scores[0],
                ),
                ProposedContext(
                    instructions={"resolve": BETTER}, parents=(0,), validation=scores[1]
                ),
            ),
            best=ctx.learner_best,
            episodes=2 * len(tasks),
        )

    return learner


def scripted_harness_learner(ctx: JudgeCtx):  # type: ignore[no-untyped-def]
    def learner(request: HarnessRequest, token: str) -> HarnessResult:
        headers = {"authorization": f"Bearer {token}"}
        candidate = request.active.model_copy(update={"settings": REPAIRED})
        scores: list[float] = []
        with httpx.Client(base_url=request.jobs_url, timeout=30) as http:
            for profile in (request.active, candidate):
                body = {
                    "department": "retail",
                    "task_id": "7",
                    "context": None,
                    "profile": profile.model_dump(mode="json"),
                }
                response = http.post("/jobs/episodes", json=body, headers=headers)
                assert response.status_code == 200, response.text
                found = JobResult.model_validate(response.json())
                ctx.results.append(found)
                scores.append(found.reward.score)
        ctx.extra["request"] = request
        return HarnessResult(
            candidates=(
                ProposedHarness(settings=request.active.settings, parents=(), validation=scores[0]),
                ProposedHarness(settings=REPAIRED, parents=(0,), validation=scores[1]),
            ),
            best=ctx.learner_best,
            episodes=2,
        )

    return learner


@when(parsers.parse('a context round runs for "{agent}" with the judges'))
def judged_round(ctx: JudgeCtx, agent: str) -> None:
    ctx.round = improve_context(
        ctx.settings(judged=True), REGISTRY, agent=agent, run_id=RUN,
        learner=scripted_learner(ctx), budget=12, client=ctx.fakes.client,
        progress=lambda line: setattr(ctx, "output", ctx.output + line + "\n"),
    )  # fmt: skip


@when(parsers.parse('a context round runs for "{agent}"'))
def plain_round(ctx: JudgeCtx, agent: str) -> None:
    ctx.round = improve_context(
        ctx.settings(), REGISTRY, agent=agent, run_id=RUN, learner=scripted_learner(ctx),
        budget=12, client=ctx.fakes.client, limits=ctx.extra.get("limits"),
        progress=lambda line: setattr(ctx, "output", ctx.output + line + "\n"),
    )  # fmt: skip


@when(parsers.parse('a harness round runs for "{agent}" with the judges'))
def judged_harness_round(ctx: JudgeCtx, agent: str) -> None:
    ctx.round = improve_harness(
        ctx.settings(judged=True), REGISTRY, agent=agent, run_id=RUN,
        learner=scripted_harness_learner(ctx), budget=12, client=ctx.fakes.client,
        progress=lambda line: setattr(ctx, "output", ctx.output + line + "\n"),
    )  # fmt: skip


def candidate_id() -> str:
    return context_id(CANDIDATE)
