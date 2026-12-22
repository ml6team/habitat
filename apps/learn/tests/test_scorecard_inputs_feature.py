"""Step definitions for features/scorecard_inputs.feature (design note 082). Offline: job
results with judges, measures and people's notes; the real GEPA engines where a scenario
runs a round."""

import json
from pathlib import Path
from typing import Any

import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import HarnessEnvelope
from habitat_core.harness import HarnessProfile
from habitat_core.judging import ReviewNote
from habitat_core.learning import (
    ContextRequest,
    EpisodeMeasures,
    HarnessRequest,
    JobResult,
    LearnTask,
    SelectionLimits,
)
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.harness import objective
from habitat_learn.core.reflective import records
from habitat_learn.shell.gepa_round import EpisodeAdapter, run_round
from habitat_learn.shell.harness_round import HarnessEvaluator

from .archives import ACTIVE, HARNESS, judge_score, scored_job

scenarios("scorecard_inputs.feature")

BETTER = "Follow the policy. Order ids start with '#': always include it, as in '#W2378156'."


def measures(
    input_tokens: int = 1200, cached: int = 800, output: int = 90, seconds: float = 42
) -> EpisodeMeasures:
    return EpisodeMeasures(
        input_tokens=input_tokens,
        cached_input_tokens=cached,
        output_tokens=output,
        seconds=seconds,
        termination="customer_stop",
        closed=True,
        handed_off=False,
        interventions={"argument_repair": 1},
    )


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.jobs: list[JobResult] = []
        self.records: list[dict[str, object]] = []
        self.infos: dict[str, dict[str, object]] = {}
        self.batch: Any = None
        self.result: Any = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def feedback(ctx: Ctx) -> str:
    (record,) = ctx.records
    return str(record["Feedback"])


# --- The context learner's records (B082.4) ------------------------------------------------


@given(
    parsers.re(
        r'a train job on task "(?P<task>\w+)" with completion (?P<completion>[\d.]+) '
        r'"(?P<said>[^"]+)" and quality (?P<quality>[\d.]+), (?P<inp>\d+) input, (?P<cached>\d+) '
        r"cached and (?P<out>\d+) output tokens, (?P<seconds>\d+) seconds, an argument repair "
        r'and a real person\'s note "(?P<note>[^"]+)"'
    )
)
def train_job(
    ctx: Ctx,
    task: str,
    completion: str,
    said: str,
    quality: str,
    inp: str,
    cached: str,
    out: str,
    seconds: str,
    note: str,
) -> None:
    ctx.jobs = [
        scored_job(
            task, "train", "fail",
            judges=(
                judge_score("completion", float(completion), said),
                judge_score("quality", float(quality)),
            ),
            measures=measures(int(inp), int(cached), int(out), float(seconds)),
            reviews=(ReviewNote(episode_id="e-old", verdict="rework", note=note, by="human"),),
        )
    ]  # fmt: skip


@given(
    parsers.parse('a train job on task "{task}" whose quality judge is unscored because "{reason}"')
)
def unscored_job(ctx: Ctx, task: str, reason: str) -> None:
    ctx.jobs = [
        scored_job(
            task, "train", "fail",
            judges=(judge_score("completion", 1.0), judge_score("quality", None, reason=reason)),
            measures=measures(),
        )
    ]  # fmt: skip


@when(parsers.parse('the reflective dataset is built for "{module}"'))
def build_records(ctx: Ctx, module: str) -> None:
    ctx.records = records(ctx.jobs, module)


@then(parsers.parse('the record\'s feedback holds "{text}"'))
def feedback_holds(ctx: Ctx, text: str) -> None:
    assert text in feedback(ctx), feedback(ctx)


@then(parsers.parse('it holds "{text}"'))
def it_holds(ctx: Ctx, text: str) -> None:
    found = feedback(ctx) if ctx.records else ""
    assert text in found, found


@then("it holds the tokens split, the seconds and the interventions")
def holds_cost(ctx: Ctx) -> None:
    text = feedback(ctx)
    assert "1,200 input tokens (800 cached), 90 output tokens, 42 seconds" in text, text
    assert "Interventions: argument_repair 1." in text


# --- GEPA's objectives (B082.5) ------------------------------------------------------------


@given(
    parsers.parse(
        'jobs on train task "{a}" with reward 1 and completion 0.5, and on task "{b}" with reward '
        "0 and no judge score"
    )
)
def two_jobs(ctx: Ctx, a: str, b: str) -> None:
    ctx.jobs = [
        scored_job(a, "train", "pass", judges=(judge_score("completion", 0.5),)),
        scored_job(b, "train", "fail"),
    ]


class ListedJobs:
    def __init__(self, results: list[JobResult]) -> None:
        self.results = {r.archive.record.task.id: r for r in results}

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        return self.results[task.task_id]


@when("the adapter evaluates them")
def adapter_evaluates(ctx: Ctx) -> None:
    adapter = EpisodeAdapter(ACTIVE, ListedJobs(ctx.jobs), log=lambda _: None)  # type: ignore[arg-type]
    tasks = [
        LearnTask(department="retail", task_id=j.archive.record.task.id, split="train")
        for j in ctx.jobs
    ]
    ctx.batch = adapter.evaluate(tasks, {"resolve": "Follow the policy."})


@then(parsers.parse("the scores are {first:g} and {second:g}"))
def scores_are(ctx: Ctx, first: float, second: float) -> None:
    assert ctx.batch.scores == [first, second]


@then(parsers.parse("the objective scores are success {a:g}, completion {b:g} and success {c:g}"))
def objective_scores(ctx: Ctx, a: float, b: float, c: float) -> None:
    assert ctx.batch.objective_scores == [{"success": a, "completion": b}, {"success": c}]


class JudgedJobs:
    """Passes an episode when the instructions carry the order id's '#'; the judges agree."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        self.seen.append(task.task_id)
        passed = "'#'" in context.instructions["resolve"]
        score = 1.0 if passed else 0.2
        return scored_job(
            task.task_id, task.split, "pass" if passed else "fail",
            judges=(judge_score("completion", score, "told"), judge_score("quality", score)),
            measures=measures(),
        )  # fmt: skip


@given("a scripted job API whose results carry the judges' scores")
def judged_api(ctx: Ctx) -> None:
    ctx.batch = JudgedJobs()


@given("a reflection model that proposes the order-id instruction")
def order_id_reflection(ctx: Ctx) -> None:
    pass


@when(parsers.parse("a context round runs with a budget of {budget:d}"))
def context_round(ctx: Ctx, budget: int) -> None:
    request = ContextRequest(
        agent="ava",
        round="r1",
        active=ACTIVE,
        modules=("resolve",),
        train=tuple(
            LearnTask(department="retail", task_id=str(i), split="train") for i in range(4)
        ),
        validation=tuple(
            LearnTask(department="retail", task_id=str(i), split="validation") for i in (7, 8)
        ),
        budget=budget,
        minibatch=2,
        reflection=ModelEndpoint(
            role="reflect.gepa", model="scripted", base_url="http://x", governed=False
        ),
        jobs_url="http://jobs.invalid",
        run_dir=str(ctx.tmp / "round"),
    )

    prompts: list[str] = []

    def reflection(prompt: object) -> str:
        prompts.append(str(prompt))
        return f"```\n{BETTER}\n```"

    ctx.result = run_round(request, ctx.batch, reflection=reflection, log=lambda _: None)
    ctx.infos["prompts"] = {"all": prompts}


@then("the round's candidates are returned with the seed as candidate 0")
def seed_first(ctx: Ctx) -> None:
    assert ctx.result.candidates[0].instructions == {"resolve": ACTIVE.instructions["resolve"]}
    assert ctx.result.episodes == len(ctx.batch.seen)
    # The reflection read the judges' feedback, and the engine found the instruction.
    prompts: list[str] = ctx.infos["prompts"]["all"]  # type: ignore[assignment]
    assert any("Task completion 0.2: told" in p for p in prompts)
    assert ctx.result.candidates[ctx.result.best].instructions == {"resolve": BETTER}


# --- The harness learner (B082.1, B082.6) --------------------------------------------------


class NotedJobs:
    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult:
        reviews = (
            (ReviewNote(episode_id="e0", verdict="rework", note="SECRET-NOTE", by="human"),)
            if task.split == "train"
            else ()
        )
        return scored_job(
            task.task_id, task.split, "fail",
            judges=(
                judge_score("completion", 0.5, "JUDGE-FEEDBACK not told"),
                judge_score("quality", 0.75, "JUDGE-FEEDBACK slow"),
            ),
            measures=measures(),
            reviews=reviews,
        )  # fmt: skip


@given(parsers.parse('the seed profile of "{agent}" and the default envelope'))
def seed_profile(ctx: Ctx, agent: str) -> None:
    pass


@given("a job API whose results carry judges' feedback and review notes")
def noted_api(ctx: Ctx) -> None:
    pass


@when(
    parsers.parse(
        'the seed is evaluated on train task "{train}" and validation task "{validation}"'
    )
)
def evaluate_seed(ctx: Ctx, train: str, validation: str) -> None:
    active = HarnessProfile(agent="ava", harness=HARNESS)
    request = HarnessRequest(
        agent="ava",
        round="h1",
        active=active,
        envelope=HarnessEnvelope(),
        train=(LearnTask(department="retail", task_id=train, split="train"),),
        validation=(LearnTask(department="retail", task_id=validation, split="validation"),),
        budget=4,
        reflection=ModelEndpoint(
            role="reflect.gepa", model="scripted", base_url="http://x", governed=False
        ),
        jobs_url="http://jobs.invalid",
    )
    evaluator = HarnessEvaluator(request, NotedJobs(), log=lambda _: None)
    text = active.settings.model_dump_json()
    for task in (*request.train, *request.validation):
        _, info = evaluator(text, task)
        ctx.infos[task.split] = info


@then("the validation task's side information holds no judge feedback, note or measure")
def validation_clean(ctx: Ctx) -> None:
    dumped = json.dumps(ctx.infos["validation"])
    for secret in ("JUDGE-FEEDBACK", "SECRET-NOTE", "input tokens", "seconds", "Judges"):
        assert secret not in dumped, secret


@then(
    "the train task's side information holds the judges' feedback, the tokens split, the "
    "seconds and the notes"
)
def train_info(ctx: Ctx) -> None:
    info = ctx.infos["train"]
    assert "Task completion 0.5: JUDGE-FEEDBACK not told" in str(info["Judges"])
    assert "1,200 input tokens (800 cached)" in str(info["Cost"])
    assert "42 seconds" in str(info["Cost"])
    assert "rework by a person: SECRET-NOTE" in str(info["People's reviews"])


@then("its scores hold success, completion and quality")
def train_scores(ctx: Ctx) -> None:
    assert ctx.infos["train"]["scores"] == {"success": 0.0, "completion": 0.5, "quality": 0.75}


@then(
    "the objective built with the gate's limits names tokens per resolved task, the limit and "
    "handoffs"
)
def objective_text(ctx: Ctx) -> None:
    limits = SelectionLimits(
        basis="per_resolved_task", tokens=0.25, seconds=0.25, unwarranted_handoffs=0.05
    )
    text = objective(None, limits)
    assert "tokens per resolved task" in text
    assert "+25%" in text
    assert "handing customers to a person" in text
    assert "task completion and work quality" in text


@when(
    "the objective is built with the gate's limits and no limit on tokens",
    target_fixture="built",
)
def objective_without_tokens() -> str:
    # Note 082, amended 10 Oct 2026: a version 1 gate.yaml may set `cost.tokens: null`.
    limits = SelectionLimits(
        basis="per_resolved_task", tokens=None, seconds=0.25, unwarranted_handoffs=0.05
    )
    return objective(None, limits)


@then("it names seconds per resolved task and handing customers to a person, and no token limit")
def objective_no_tokens(built: str) -> None:
    assert "seconds per resolved task by more than +25%" in built
    assert "handing customers to a person" in built
    assert "tokens per" not in built
