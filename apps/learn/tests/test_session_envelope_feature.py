"""Step definitions for features/session_envelope.feature (design note 065). Offline: a scripted
job API and reflection model, and the real `optimize_anything` engine for the round."""

import json
import re
from pathlib import Path

import pytest
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import DepartmentOffer, HarnessEnvelope, SessionOffers
from habitat_core.harness import HarnessProfile, HarnessSettings, settings_text
from habitat_core.learning import HarnessRequest, HarnessResult, LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.harness import background
from habitat_learn.shell.harness_round import HarnessEvaluator, run_harness_round

from .archives import HARNESS
from .test_harness_learner_feature import ScriptedJobs

scenarios("session_envelope.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.active = HarnessProfile(agent="robin", harness=HARNESS)
        self.envelope = HarnessEnvelope()
        self.sessions = SessionOffers(offers=(), context_window=16384)
        self.jobs = ScriptedJobs()
        self.answer = ""
        self.prompts: list[str] = []
        self.score: float | None = None
        self.info: dict[str, object] = {}
        self.evaluator: HarnessEvaluator | None = None
        self.result: HarnessResult | None = None
        self.background = ""

    def request(self, budget: int, train: int, validation: int) -> HarnessRequest:
        return HarnessRequest(
            agent="robin",
            round="h1",
            active=self.active,
            envelope=self.envelope,
            train=tuple(
                LearnTask(department="desk", task_id=str(i), split="train") for i in range(train)
            ),
            validation=tuple(
                LearnTask(department="desk", task_id=str(10 + i), split="validation")
                for i in range(validation)
            ),
            budget=budget,
            minibatch=2,
            reflection=ModelEndpoint(
                role="reflect.gepa", model="scripted", base_url="http://x", governed=False
            ),
            jobs_url="http://jobs.invalid",
            run_dir=str(self.tmp / "round"),
            sessions=self.sessions,
        )

    def reflect(self, prompt: object) -> str:
        self.prompts.append(str(prompt))
        return self.answer

    def evaluate(self, settings: HarnessSettings, task_id: str) -> None:
        evaluator = HarnessEvaluator(self.request(4, 1, 1), self.jobs, log=lambda _: None)
        task = LearnTask(department="desk", task_id=task_id, split="train")
        self.score, self.info = evaluator(settings_text(settings), task)
        self.evaluator = evaluator


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


@given(parsers.parse('the seed profile of "{agent}" and the default envelope'))
def seed(ctx: Ctx, agent: str) -> None:
    ctx.active = HarnessProfile(agent=agent, harness=HARNESS)
    ctx.envelope = HarnessEnvelope()


@given(parsers.re(r'sessions that offer (?P<tools>.+) in "(?P<department>\w+)"'))
def offering(ctx: Ctx, tools: str, department: str) -> None:
    ctx.sessions = SessionOffers(
        offers=(DepartmentOffer(department=department, tools=quoted(tools), policy_chars=4000),),
        context_window=16384,
    )


@given("a job API that fails every episode")
def fails(ctx: Ctx) -> None:
    ctx.jobs = ScriptedJobs()


@given(parsers.parse('a job API that passes an episode only with "{middleware}" on'))
def passes_with(ctx: Ctx, middleware: str) -> None:
    ctx.jobs = ScriptedJobs(middleware)


@given(parsers.parse('a reflection model that proposes the seed with "{tool}" hidden'))
def proposes_hidden(ctx: Ctx, tool: str) -> None:
    hidden = ctx.active.settings.model_copy(update={"hidden_tools": (tool,)})
    ctx.answer = f"```json\n{settings_text(hidden)}\n```"


@when(parsers.parse('a candidate that hides "{tool}" is evaluated on train task "{task_id}"'))
def hides(ctx: Ctx, tool: str, task_id: str) -> None:
    ctx.evaluate(ctx.active.settings.model_copy(update={"hidden_tools": (tool,)}), task_id)


@when(
    parsers.parse(
        'a candidate with a tool note for "{tool}" is evaluated on train task "{task_id}"'
    )
)
def notes(ctx: Ctx, tool: str, task_id: str) -> None:
    ctx.evaluate(
        ctx.active.settings.model_copy(update={"tool_notes": {tool: "Use it first."}}), task_id
    )


@when("the round's background is written")
def written(ctx: Ctx) -> None:
    ctx.background = background(ctx.envelope, sessions=ctx.sessions)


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


@then("it scores 0")
def scores_zero(ctx: Ctx) -> None:
    assert ctx.score == 0.0


@then(parsers.parse('its side information names "{text}"'))
def info_names(ctx: Ctx, text: str) -> None:
    assert text in json.dumps(ctx.info), ctx.info


@then("no job was submitted")
def no_job(ctx: Ctx) -> None:
    assert ctx.jobs.seen == []
    assert ctx.evaluator is not None
    assert ctx.evaluator.episodes == 0


@then("a job was submitted")
def a_job(ctx: Ctx) -> None:
    assert len(ctx.jobs.seen) == 1


@then(parsers.re(r"it names (?P<tools>.+)"))
def background_names(ctx: Ctx, tools: str) -> None:
    for tool in quoted(tools):
        assert tool in ctx.background, tool
    assert "Tools the sessions offer" in ctx.background


@then("the round returns the seed only")
def seed_only(ctx: Ctx) -> None:
    assert ctx.result is not None
    assert [c.settings for c in ctx.result.candidates] == [ctx.active.settings]
    assert ctx.prompts, "the engine asked the reflection model"


@then("every profile the job API saw was the seed's")
def saw_seed(ctx: Ctx) -> None:
    assert ctx.jobs.seen
    assert all(settings == ctx.active.settings for settings in ctx.jobs.seen)
