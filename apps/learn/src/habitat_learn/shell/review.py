# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
"""The review's run: the diagnostic agent's second contract (design note 159 §4, "How steps 4
and 5 are built": B159.92).

`run_review` is a fresh run of the runner every agent shares, with the record's content and
the reading tools of the servers the ask lists. Nothing of the record's author reaches it: the
ask holds no trajectory, and each run has its own interpreter. It never raises for a failed
agent: the answer then holds an error text and no verdict. A review that cannot be read as
one (another verdict, a duplicate of a record the ask does not list, no reasons) is an error.
"""

from collections.abc import Callable, Sequence
from typing import Any

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.harness_asks import ReviewAnswer, ReviewAsk

from habitat_learn.core.review import INSTRUCTIONS, SIGNATURE, review_inputs, review_of
from habitat_learn.core.strategy import with_strategy
from habitat_learn.shell.agent import Connect, Tool, connect_http, run_agent, used
from habitat_learn.shell.models import language_model


def run_review(
    ask: ReviewAsk,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
) -> ReviewAnswer:
    """B159.92: one record reviewed against the data: supported, not supported or a duplicate
    of a named record, with reasons. `tools` are plain functions given beside the servers'
    tools, for tests; the strategy's part for the diagnostic agent is added to the
    instructions (B159.97)."""
    ran = run_agent(
        SIGNATURE,
        with_strategy(INSTRUCTIONS, ask.strategy),
        review_inputs(ask),
        ask,
        tools=tools,
        build=build,
        interpreter_factory=interpreter_factory,
        module=module,
        connect=connect,
    )
    if ran.answer is None:
        return ReviewAnswer(**used(ran.use))
    found = review_of(ran.answer.get("review"), ask)
    if isinstance(found, str):
        return ReviewAnswer(**used(ran.use, f"the review was refused: {found}"))
    verdict, duplicate_of, reasons = found
    return ReviewAnswer(
        verdict=verdict, duplicate_of=duplicate_of, reasons=reasons, **used(ran.use)
    )
