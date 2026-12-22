"""Step definitions for features/tau_patches.feature (design note 007).

The feature is tagged @tau: it needs the pinned tau2-bench clone (TAU2_DATA_DIR).
tau2 is imported inside the steps, so the offline suite never imports it.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import pytest
from pytest_bdd import given, scenarios, then, when

scenarios("tau_patches.feature")

ASSERTIONS = ("The agent cancels order #W1", "The agent confirms the refund amount")
JUDGE_ROLE = "openai/judge.tau-nl-assertions"
JUDGE_ARGS = {"temperature": 0.0, "api_base": "http://gateway.invalid/v1"}
BASE_TASK_COUNTS = {"retail": 114, "telecom": 114, "airline": 50, "banking_knowledge": 97}


def verdict(assertion: str, met: bool) -> dict[str, object]:
    return {"expectedOutcome": assertion, "metExpectation": met, "reasoning": "r"}


def fenced(payload: object) -> str:
    return "```json\n" + json.dumps(payload) + "\n```"


@dataclass
class Ctx:
    assertions: tuple[str, ...] = ASSERTIONS
    reply: str = ""
    reward: float | None = None
    checks: int | None = None
    error: Exception | None = None
    replays: list[Any] = field(default_factory=list)
    graded: list[tuple[str, str, object]] = field(default_factory=list)


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@pytest.fixture
def patches(tau_data_dir: Path) -> Iterator[ModuleType]:
    from habitat_grader.shell import tau_patches

    tau_patches.apply(judge_model=JUDGE_ROLE, judge_args=JUDGE_ARGS)
    yield tau_patches
    tau_patches.revert()


def model_response(content: str) -> Any:
    from litellm import ModelResponse

    return ModelResponse(
        model="judge", choices=[{"message": {"role": "assistant", "content": content}}]
    )


@given("the NL judge returns an empty verdict list")
def empty_verdicts(ctx: Ctx) -> None:
    ctx.reply = json.dumps({"results": []})


@given("two NL assertions and a judge reply with one verdict")
def one_verdict_for_two(ctx: Ctx) -> None:
    ctx.reply = json.dumps({"results": [verdict(ASSERTIONS[0], True)]})


@given("the NL judge wraps its JSON reply in a Markdown code fence")
def fenced_reply(ctx: Ctx) -> None:
    ctx.reply = fenced({"results": [verdict(a, True) for a in ASSERTIONS]})


@when("τ's evaluator scores the assertions with our patch loaded")
def score_with_patch(ctx: Ctx, patches: ModuleType) -> None:
    from tau2.data_model.message import Message, UserMessage
    from tau2.data_model.tasks import Task
    from tau2.evaluator.evaluator_nl_assertions import NLAssertionsEvaluator

    task = Task.model_validate(
        {
            "id": "b007",
            "user_scenario": {"instructions": "Cancel my order."},
            "evaluation_criteria": {
                "nl_assertions": list(ctx.assertions),
                "reward_basis": ["NL_ASSERTION"],
            },
        }
    )
    trajectory: list[Message] = [UserMessage(role="user", content="Cancel my order.")]
    completion = mock.Mock(return_value=model_response(ctx.reply))
    with mock.patch("tau2.utils.llm_utils.completion", completion):
        try:
            info = NLAssertionsEvaluator.calculate_reward(task=task, full_trajectory=trajectory)
        except Exception as exc:
            ctx.error = exc
            return
    assert completion.call_args.kwargs["model"] == JUDGE_ROLE
    ctx.reward = info.reward
    ctx.checks = len(info.nl_assertions or [])


@then("the result is not a full pass")
def not_full_pass(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    assert ctx.reward is not None
    assert ctx.reward < 1.0
    assert ctx.checks == len(ctx.assertions)


@then("it parses the reply rather than crashing")
def parses(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    assert ctx.checks == len(ctx.assertions)
    assert ctx.reward == 1.0


@given("the pinned τ data for retail, telecom, airline and banking_knowledge")
def pinned_data(ctx: Ctx, tau_data_dir: Path) -> None:
    from habitat_grader.shell import tau_load

    counts = {domain: len(tau_load.load_tasks(domain)) for domain in tau_load.DOMAINS}
    assert counts == BASE_TASK_COUNTS


@when("every task with gold actions is replayed on a fresh environment")
def replay_all_gold(ctx: Ctx, tau_data_dir: Path) -> None:
    from habitat_grader.core.verdict import Ungradable, gold_replay_gate, grade_episode
    from habitat_grader.shell import tau_load

    for domain in tau_load.DOMAINS:
        for task in tau_load.load_tasks(domain):
            replay = tau_load.replay_gold_as_episode(domain, task)
            ctx.replays.append(replay)
            gate = gold_replay_gate(replay.task_basis)
            outcome = (
                gate
                if isinstance(gate, Ungradable)
                else grade_episode(
                    recorded=replay.recorded,
                    gold=replay.gold,
                    reported=replay.reported,
                    checks=replay.checks,
                    task_basis=replay.task_basis,
                    gate=gate,
                )
            )
            ctx.graded.append((domain, task.id, outcome))


@then("each verifies, except tasks listed with a reason as known issues")
def each_verifies(ctx: Ctx) -> None:
    from habitat_grader.core.verdict import Graded
    from habitat_grader.shell.tau_load import KNOWN_GOLD_ISSUES

    assert len(ctx.graded) == sum(BASE_TASK_COUNTS.values())
    failures = {
        (domain, task_id): outcome
        for domain, task_id, outcome in ctx.graded
        if not (isinstance(outcome, Graded) and outcome.verdict.passed)
    }
    unexplained = {key: value for key, value in failures.items() if key not in KNOWN_GOLD_ISSUES}
    assert unexplained == {}
    assert all(reason.strip() for reason in KNOWN_GOLD_ISSUES.values())
