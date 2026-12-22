# pyright: reportMissingTypeStubs=false
"""Patches for τ grader bugs #554 and #555, and the judge-model rebinding (#474).

Applied from outside tau2 v2.0.0 by wrapping, not by copying τ code (design note 007):

- #555: the NL judge's reply is parsed with raw `json.loads`, so a reply in a
  Markdown fence crashes. The evaluator's `generate` is wrapped so the reply first
  passes through tau2's own `extract_json_from_llm_response`.
- #554: `all([])` scores a reply with no verdicts, or too few, as a full pass.
  `evaluate_nl_assertions` is wrapped to fail closed unless there is exactly one
  verdict per assertion.
- #474: the judge model is hard-coded. It is rebound to a Habitat `judge.*` role,
  which reaches the model through the gateway.

The sentinels in `tests/test_tau_upstream.py` fail once upstream fixes a bug, so the
matching wrapper can be removed.
"""

from collections.abc import Callable
from typing import Any, Final

from tau2.data_model.message import AssistantMessage, Message, UserMessage
from tau2.data_model.simulation import NLAssertionCheck
from tau2.evaluator import evaluator_nl_assertions as ena
from tau2.utils import llm_utils

Evaluate = Callable[[list[Message], list[str]], list[NLAssertionCheck]]

_EVALUATOR = ena.NLAssertionsEvaluator
_ORIGINAL_GENERATE: Final = ena.generate
_ORIGINAL_EVALUATE_DESCRIPTOR: Final = vars(_EVALUATOR)["evaluate_nl_assertions"]
_ORIGINAL_EVALUATE: Final[Evaluate] = _EVALUATOR.evaluate_nl_assertions
_ORIGINAL_MODEL: Final = ena.DEFAULT_LLM_NL_ASSERTIONS
_ORIGINAL_ARGS: Final = dict(ena.DEFAULT_LLM_NL_ASSERTIONS_ARGS)


def generate_unfenced(*args: Any, **kwargs: Any) -> UserMessage | AssistantMessage:
    """tau2's `generate`, with the reply passed through tau2's own JSON extractor (#555)."""
    message = llm_utils.generate(*args, **kwargs)
    if isinstance(message.content, str):
        content = llm_utils.extract_json_from_llm_response(message.content)
        return message.model_copy(update={"content": content})
    return message


def one_verdict_per_assertion(evaluate: Evaluate) -> Evaluate:
    """Fail closed unless the judge returned exactly one verdict per assertion (#554)."""

    def evaluate_checked(
        trajectory: list[Message], nl_assertions: list[str]
    ) -> list[NLAssertionCheck]:
        checks = evaluate(trajectory, nl_assertions)
        if len(checks) == len(nl_assertions):
            return checks
        reason = (
            f"fail-closed: the judge returned {len(checks)} verdicts "
            f"for {len(nl_assertions)} assertions"
        )
        return [
            NLAssertionCheck(nl_assertion=a, met=False, justification=reason) for a in nl_assertions
        ]

    return evaluate_checked


def is_applied() -> bool:
    return ena.generate is generate_unfenced


def apply(judge_model: str, judge_args: dict[str, Any]) -> None:
    """Patch τ's NL-assertion evaluator in place. Applying twice changes nothing."""
    if is_applied():
        return
    setattr(ena, "generate", generate_unfenced)  # noqa: B010
    setattr(  # noqa: B010
        _EVALUATOR,
        "evaluate_nl_assertions",
        staticmethod(one_verdict_per_assertion(_ORIGINAL_EVALUATE)),
    )
    setattr(ena, "DEFAULT_LLM_NL_ASSERTIONS", judge_model)  # noqa: B010
    setattr(ena, "DEFAULT_LLM_NL_ASSERTIONS_ARGS", dict(judge_args))  # noqa: B010


def revert() -> None:
    """Restore τ's own functions and judge settings."""
    setattr(ena, "generate", _ORIGINAL_GENERATE)  # noqa: B010
    setattr(_EVALUATOR, "evaluate_nl_assertions", _ORIGINAL_EVALUATE_DESCRIPTOR)  # noqa: B010
    setattr(ena, "DEFAULT_LLM_NL_ASSERTIONS", _ORIGINAL_MODEL)  # noqa: B010
    setattr(ena, "DEFAULT_LLM_NL_ASSERTIONS_ARGS", dict(_ORIGINAL_ARGS))  # noqa: B010
