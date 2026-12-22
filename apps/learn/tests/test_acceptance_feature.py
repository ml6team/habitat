"""Step definitions for features/acceptance.feature (design note 102). The acceptance rule
and the round's best are pure; B102.11 runs the real GEPA engine on a scripted job API."""

from pathlib import Path

import pytest
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.learning import ContextRequest, JobResult, LearnTask
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core.acceptance import EpisodeCost, accepts, best_by_cost
from habitat_learn.shell.gepa_round import run_round

from .archives import ACTIVE, job

scenarios("acceptance.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.parent: tuple[EpisodeCost, ...] = ()
        self.accepted: bool | None = None
        self.scores: list[float] = []
        self.costs: list[float] = []
        self.best: int | None = None
        self.jobs: AlwaysPass | None = None
        self.request: ContextRequest | None = None
        self.reflections = 0
        self.iterations = 0


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def batch(passed: int, of: int, usd: float | None, tokens: int) -> tuple[EpisodeCost, ...]:
    return tuple(
        EpisodeCost(score=1.0 if i < passed else 0.0, usd=usd, tokens=tokens) for i in range(of)
    )


def number(text: str) -> int:
    return int(text.replace(",", ""))


@given(parsers.parse("a parent minibatch scoring {passed:d} of {of:d} at ${usd:g} an episode"))
def priced_parent(ctx: Ctx, passed: int, of: int, usd: float) -> None:
    ctx.parent = batch(passed, of, usd, 20_000)


@given(
    parsers.parse(
        "a parent minibatch scoring {passed:d} of {of:d} with {tokens} tokens an episode and "
        "no price"
    )
)
def unpriced_parent(ctx: Ctx, passed: int, of: int, tokens: str) -> None:
    ctx.parent = batch(passed, of, None, number(tokens))


@given(
    parsers.parse(
        "a parent minibatch scoring {passed:d} of {of:d} at ${usd:g} an episode with {tokens} "
        "tokens"
    )
)
def priced_parent_tokens(ctx: Ctx, passed: int, of: int, usd: float, tokens: str) -> None:
    ctx.parent = batch(passed, of, usd, number(tokens))


@when(
    parsers.parse(
        "a child scoring {passed:d} of {of:d} at ${usd:g} an episode is decided with a tie "
        "saving of {saving:g}"
    )
)
def priced_child(ctx: Ctx, passed: int, of: int, usd: float, saving: float) -> None:
    ctx.accepted = accepts(ctx.parent, batch(passed, of, usd, 20_000), saving)


@when(
    parsers.parse(
        "a child scoring {passed:d} of {of:d} at ${usd:g} an episode is decided with no tie saving"
    )
)
def strict_child(ctx: Ctx, passed: int, of: int, usd: float) -> None:
    ctx.accepted = accepts(ctx.parent, batch(passed, of, usd, 20_000), None)


@when(
    parsers.parse(
        "a child scoring {passed:d} of {of:d} with {tokens} tokens an episode and no price is "
        "decided with a tie saving of {saving:g}"
    )
)
def unpriced_child(ctx: Ctx, passed: int, of: int, tokens: str, saving: float) -> None:
    ctx.accepted = accepts(ctx.parent, batch(passed, of, None, number(tokens)), saving)


@when(
    parsers.parse(
        "a child scoring {passed:d} of {of:d} with one unpriced episode and {tokens} tokens an "
        "episode is decided with a tie saving of {saving:g}"
    )
)
def half_priced_child(ctx: Ctx, passed: int, of: int, tokens: str, saving: float) -> None:
    child = batch(passed, of, 0.01, number(tokens))
    child = (child[0].model_copy(update={"usd": None}), *child[1:])
    ctx.accepted = accepts(ctx.parent, child, saving)


@then(parsers.parse("it is {verdict}"))
def verdict_is(ctx: Ctx, verdict: str) -> None:
    if verdict in ("accepted", "rejected"):
        assert ctx.accepted is (verdict == "accepted")
        return
    assert verdict == "the second candidate"
    assert ctx.best == 1


def amounts(text: str) -> list[float]:
    return [float(p.strip().lstrip("$")) for p in text.replace(" and ", ", ").split(",")]


@given(parsers.parse("round candidates with validation scores {scores} at mean costs {costs}"))
def candidates(ctx: Ctx, scores: str, costs: str) -> None:
    ctx.scores = amounts(scores)
    ctx.costs = amounts(costs)


@when("the round names its best")
def names_best(ctx: Ctx) -> None:
    ctx.best = best_by_cost(
        ctx.scores,
        [[EpisodeCost(score=s, usd=c)] for s, c in zip(ctx.scores, ctx.costs, strict=True)],
    )


# --- B102.11: the real engine on a minibatch that passes --------------------------------------


class AlwaysPass:
    def __init__(self) -> None:
        self.seen = 0

    def episode(self, task: LearnTask, context: AgentContext, seed: int = 0) -> JobResult:
        self.seen += 1
        return job(task.task_id, task.split, "pass")


def endpoint() -> ModelEndpoint:
    return ModelEndpoint(role="reflect.gepa", model="scripted", base_url="http://x", governed=False)


@given("a scripted job API on which every episode passes")
def always_pass(ctx: Ctx) -> None:
    ctx.jobs = AlwaysPass()


@given(
    parsers.parse(
        "a context round with a budget of {budget:d}, a minibatch of {minibatch:d} and "
        "{validation:d} validation task"
    )
)
def context_round(ctx: Ctx, budget: int, minibatch: int, validation: int) -> None:
    ctx.request = ContextRequest(
        agent="ava",
        round="r1",
        active=ACTIVE,
        modules=("resolve",),
        train=tuple(
            LearnTask(department="retail", task_id=str(i), split="train") for i in range(6)
        ),
        validation=tuple(
            LearnTask(department="retail", task_id=str(100 + i), split="validation")
            for i in range(validation)
        ),
        budget=budget,
        minibatch=minibatch,
        reflection=endpoint(),
        jobs_url="http://jobs.invalid",
        run_dir=str(ctx.tmp / "round"),
    )


@when("the round runs")
def round_runs(ctx: Ctx) -> None:
    assert ctx.jobs is not None
    assert ctx.request is not None

    def reflection(prompt: object) -> str:
        ctx.reflections += 1
        return f"```\nFollow the policy, version {ctx.reflections}.\n```"

    result = run_round(ctx.request, ctx.jobs, reflection=reflection, log=lambda _: None)  # type: ignore[arg-type]
    ctx.iterations = result.iterations


@then("the reflection model was asked for a proposal in every iteration")
def reflected_every_iteration(ctx: Ctx) -> None:
    assert ctx.iterations >= 1
    assert ctx.reflections == ctx.iterations
