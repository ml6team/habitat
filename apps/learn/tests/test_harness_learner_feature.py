"""Step definitions for features/harness_learner.feature (design note 042). Offline.

A scripted job API passes an episode only when the profile it runs has the wanted
middleware on; a scripted reflection model answers with a fixed proposal. The round runs
the real `optimize_anything` engine.
"""

import json
from pathlib import Path

import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import (
    MIDDLEWARE,
    SUB_AGENTS,
    HarnessProfile,
    HarnessSettings,
    settings_text,
)
from habitat_core.learning import HarnessRequest, HarnessResult, JobResult, LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.harness import background
from habitat_learn.shell.harness_round import HarnessEvaluator, run_harness_round

from .archives import HARNESS, job

scenarios("harness_learner.feature")


class ScriptedJobs:
    """Passes an episode only when the profile has `wanted` on (none: fails every one)."""

    def __init__(self, wanted: str | None = None) -> None:
        self.wanted = wanted
        self.seen: list[HarnessSettings] = []

    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        assert context is None, "a harness round runs the agent's active context"
        assert profile is not None
        self.seen.append(profile.settings)
        passed = self.wanted is not None and self.wanted in profile.settings.middleware
        return job(task.task_id, task.split, "pass" if passed else "fail")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.active = HarnessProfile(agent="ava", harness=HARNESS)
        self.envelope = HarnessEnvelope()
        self.jobs = ScriptedJobs()
        self.answer = ""
        self.prompts: list[str] = []
        self.scores: dict[str, float] = {}
        self.infos: dict[str, dict[str, object]] = {}
        self.result: HarnessResult | None = None
        self.evaluator: HarnessEvaluator | None = None
        self.background = ""

    def request(self, budget: int, train: int, validation: int) -> HarnessRequest:
        return HarnessRequest(
            agent="ava",
            round="h1",
            active=self.active,
            envelope=self.envelope,
            train=tuple(
                LearnTask(department="retail", task_id=str(i), split="train") for i in range(train)
            ),
            validation=tuple(
                LearnTask(department="retail", task_id=str(10 + i), split="validation")
                for i in range(validation)
            ),
            budget=budget,
            minibatch=2,
            reflection=ModelEndpoint(
                role="reflect.gepa", model="scripted", base_url="http://x", governed=False
            ),
            jobs_url="http://jobs.invalid",
            run_dir=str(self.tmp / "round"),
        )

    def reflect(self, prompt: object) -> str:
        self.prompts.append(str(prompt))
        return self.answer

    def evaluate(self, text: str, task: LearnTask) -> None:
        evaluator = HarnessEvaluator(self.request(4, 1, 1), self.jobs, log=lambda _: None)
        score, info = evaluator(text, task)
        self.scores[task.task_id] = score
        self.infos[task.task_id] = info
        self.evaluator = evaluator


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('the seed profile of "{agent}" and the default envelope'))
def seed(ctx: Ctx, agent: str) -> None:
    ctx.active = HarnessProfile(agent=agent, harness=HARNESS)
    ctx.envelope = HarnessEnvelope()


@given("a job API that fails every episode")
def fails(ctx: Ctx) -> None:
    ctx.jobs = ScriptedJobs()


@given(parsers.parse('a job API that passes an episode only with "{middleware}" on'))
def passes_with(ctx: Ctx, middleware: str) -> None:
    ctx.jobs = ScriptedJobs(middleware)


@given(parsers.parse('a reflection model that answers "{answer}"'))
def answers(ctx: Ctx, answer: str) -> None:
    ctx.answer = answer


@given(parsers.parse('a reflection model that proposes the seed with "{middleware}" added'))
def proposes(ctx: Ctx, middleware: str) -> None:
    current = ctx.active.settings.model_dump(mode="json")
    better = HarnessSettings.model_validate(
        {**current, "middleware": [*current["middleware"], middleware]}
    )
    ctx.answer = f"```json\n{settings_text(better)}\n```"


def train(task_id: str) -> LearnTask:
    return LearnTask(department="retail", task_id=task_id, split="train")


@when(parsers.parse('the candidate text "{text}" is evaluated on train task "{task_id}"'))
def evaluate_double(ctx: Ctx, text: str, task_id: str) -> None:
    ctx.evaluate(text, train(task_id))


@when(parsers.parse("the candidate text '{text}' is evaluated on train task \"{task_id}\""))
def evaluate_single(ctx: Ctx, text: str, task_id: str) -> None:
    ctx.evaluate(text, train(task_id))


@when(
    parsers.parse(
        'a candidate that sets the step limit to {steps:d} is evaluated on train task "{task_id}"'
    )
)
def evaluate_steps(ctx: Ctx, steps: int, task_id: str) -> None:
    text = settings_text(ctx.active.settings.model_copy(update={"max_steps": steps}))
    ctx.evaluate(text, train(task_id))


@when(
    parsers.parse(
        'the seed is evaluated on train task "{train_id}" and validation task "{validation_id}"'
    )
)
def evaluate_both(ctx: Ctx, train_id: str, validation_id: str) -> None:
    text = settings_text(ctx.active.settings)
    ctx.evaluate(text, train(train_id))
    ctx.evaluate(text, LearnTask(department="retail", task_id=validation_id, split="validation"))


@when(
    parsers.parse(
        "a harness round runs with a budget of {budget:d} on {train_count:d} train and "
        "{validation:d} validation tasks"
    )
)
def round_runs(ctx: Ctx, budget: int, train_count: int, validation: int) -> None:
    ctx.result = run_harness_round(
        ctx.request(budget, train_count, validation),
        ctx.jobs,
        reflection=ctx.reflect,
        log=lambda _: None,
    )


@when("the reflection background is built")
def built(ctx: Ctx) -> None:
    ctx.background = background(ctx.envelope)


@then("it scores 0")
def scores_zero(ctx: Ctx) -> None:
    assert list(ctx.scores.values()) == [0.0]


@then(parsers.parse('its side information names "{text}"'))
def info_names(ctx: Ctx, text: str) -> None:
    (info,) = ctx.infos.values()
    assert text in json.dumps(info), info


@then("no job was submitted")
def no_job(ctx: Ctx) -> None:
    assert ctx.jobs.seen == []
    assert ctx.evaluator is not None
    assert ctx.evaluator.episodes == 0


@then("the round returns the seed only")
def seed_only(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert [c.settings for c in ctx.result.candidates] == [ctx.active.settings]
    assert ctx.result.best == 0
    assert ctx.prompts, "the engine asked the reflection model"


@then("every profile the job API saw was the seed's")
def saw_seed(ctx: Ctx) -> None:
    assert ctx.jobs.seen
    assert all(settings == ctx.active.settings for settings in ctx.jobs.seen)


@then(
    "the train task's side information holds the opening, the actions, the feedback, "
    "the tokens and the interventions"
)
def train_info(ctx: Ctx) -> None:
    info = ctx.infos["1"]
    assert "exchange order #W2378156" in str(info["Customer's opening"])
    assert "get_order_details" in str(info["Conversation"])
    assert "Outcome: fail" in str(info["Feedback"])
    assert info["Tokens"] == 100
    assert info["Interventions"] == "none"


@then("the validation task's side information holds no opening, actions or feedback")
def validation_info(ctx: Ctx) -> None:
    info = ctx.infos["7"]
    assert not {"Customer's opening", "Conversation", "Feedback"} & set(info)
    assert ctx.scores["7"] == 0.0


def result(ctx: Ctx) -> HarnessResult:
    assert ctx.result is not None
    return ctx.result


@then(parsers.parse('the best candidate has "{middleware}" on'))
def best_has(ctx: Ctx, middleware: str) -> None:
    found = result(ctx)
    assert found.best != 0
    assert middleware in found.candidates[found.best].settings.middleware
    assert any("argument_repair" in p and "Tool error" in p for p in ctx.prompts)


@then("its parent is the seed, candidate 0")
def parent_is_seed(ctx: Ctx) -> None:
    found = result(ctx)
    assert found.candidates[0].settings == ctx.active.settings
    assert found.candidates[found.best].parents == (0,)


@then("the round counted every episode the job API ran")
def counted(ctx: Ctx) -> None:
    assert result(ctx).episodes == len(ctx.jobs.seen)


@then("every profile the job API saw was the seed's or the best candidate's")
def saw_two(ctx: Ctx) -> None:
    found = result(ctx)
    allowed = (ctx.active.settings, found.candidates[found.best].settings)
    assert all(settings in allowed for settings in ctx.jobs.seen)


@then("it holds the settings' JSON Schema")
def holds_schema(ctx: Ctx) -> None:
    assert '"properties"' in ctx.background
    for name in HarnessSettings.model_fields:
        assert f'"{name}"' in ctx.background


@then("it names every middleware and sub-agent with its description")
def names_catalogue(ctx: Ctx) -> None:
    for name, description in (*MIDDLEWARE.items(), *SUB_AGENTS.items()):
        assert f"{name}: {description}" in ctx.background


@then(parsers.parse("it states the step cap of {cap:d}"))
def states_cap(ctx: Ctx, cap: int) -> None:
    assert f"at most {cap}" in ctx.background
