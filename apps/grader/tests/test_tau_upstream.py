"""Upstream sentinels for the τ patches, and τ-shaped details the shell mirrors.

Each sentinel reproduces an upstream bug with the patch removed. When a τ upgrade
fixes the bug, the sentinel fails: remove the matching wrapper from
`habitat_grader.shell.tau_patches` and this test (design note 007).
"""

import json
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import pytest

pytestmark = pytest.mark.tau

ASSERTIONS = ["The agent cancels order #W1", "The agent confirms the refund amount"]


@pytest.fixture
def unpatched(tau_data_dir: Path) -> Iterator[ModuleType]:
    from habitat_grader.shell import tau_patches

    tau_patches.revert()
    yield tau_patches
    tau_patches.revert()


def score(reply: str) -> Any:
    from litellm import ModelResponse
    from tau2.data_model.message import Message, UserMessage
    from tau2.data_model.tasks import Task
    from tau2.evaluator.evaluator_nl_assertions import NLAssertionsEvaluator

    task = Task.model_validate(
        {
            "id": "sentinel",
            "user_scenario": {"instructions": "Cancel my order."},
            "evaluation_criteria": {"nl_assertions": ASSERTIONS, "reward_basis": ["NL_ASSERTION"]},
        }
    )
    trajectory: list[Message] = [UserMessage(role="user", content="Cancel my order.")]
    response = ModelResponse(
        model="judge", choices=[{"message": {"role": "assistant", "content": reply}}]
    )
    with mock.patch("tau2.utils.llm_utils.completion", return_value=response):
        return NLAssertionsEvaluator.calculate_reward(task=task, full_trajectory=trajectory)


def test_upstream_554_still_scores_no_verdicts_as_a_pass(unpatched: ModuleType) -> None:
    assert score(json.dumps({"results": []})).reward == 1.0, (
        "τ fixed #554 upstream: remove the fail-closed wrapper"
    )


def test_upstream_555_still_crashes_on_a_fenced_reply(unpatched: ModuleType) -> None:
    reply = "```json\n" + json.dumps({"results": []}) + "\n```"
    with pytest.raises(json.JSONDecodeError):
        score(reply)


# τ 2.0.0 still hard-codes the NL-assertion judge, now as this model (was gpt-4.1-2025-04-14
# at v1.0.1); the sentinel fails once upstream stops hard-coding it (#474).
PINNED_JUDGE = "gpt-5.4-mini-2026-03-17"


def test_upstream_474_judge_model_is_still_hard_coded(unpatched: ModuleType) -> None:
    from tau2.evaluator import evaluator_nl_assertions

    assert evaluator_nl_assertions.DEFAULT_LLM_NL_ASSERTIONS == PINNED_JUDGE


def test_apply_is_idempotent_and_revert_restores_tau(unpatched: ModuleType) -> None:
    from tau2.evaluator import evaluator_nl_assertions as ena

    original = (ena.generate, ena.NLAssertionsEvaluator.evaluate_nl_assertions)
    unpatched.apply(judge_model="openai/judge.a", judge_args={"temperature": 0.0})
    unpatched.apply(judge_model="openai/judge.b", judge_args={"temperature": 0.0})
    assert ena.DEFAULT_LLM_NL_ASSERTIONS == "openai/judge.a"
    unpatched.revert()
    assert (ena.generate, ena.NLAssertionsEvaluator.evaluate_nl_assertions) == original
    assert ena.DEFAULT_LLM_NL_ASSERTIONS == PINNED_JUDGE


def test_read_log_allowlist_mirrors_tau(tau_data_dir: Path) -> None:
    from tau2.runner.build import _derive_read_log_allowlist  # pyright: ignore[reportPrivateUsage]

    from habitat_grader.shell import tau_load

    for task in tau_load.load_tasks("banking_knowledge"):
        assert tau_load.read_log_allowlist(task) == frozenset(_derive_read_log_allowlist(task))
