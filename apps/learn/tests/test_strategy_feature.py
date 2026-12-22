"""Step definitions for features/strategy.feature (design note 159, "How steps 4 and 5 are
built": B159.97, the learn service's side).

Offline. Each agent's run is started with a model that cannot be reached: the module is built
from its signature before any model is called, and the signature's instructions are what the
scenarios read.
"""

from collections.abc import Callable
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_learn.core import diagnose, performance, review, tracker
from habitat_learn.core.diagnose import DiagnoseRequest
from habitat_learn.core.strategy import HEADING, with_strategy
from habitat_learn.shell.diagnose import run_diagnosis
from habitat_learn.shell.performance import run_implement, run_plan
from habitat_learn.shell.review import run_review
from habitat_learn.shell.tracker import run_track

from .harness_agents import (
    READER,
    RUNNER,
    Agents,
    implement_ask,
    plan_ask,
    review_ask,
    track_ask,
)

scenarios("strategy.feature")

pytestmark = [
    pytest.mark.filterwarnings("ignore:Implementing custom LMs:DeprecationWarning"),
    pytest.mark.filterwarnings("ignore::UserWarning"),
]

REQUEST = {
    "scope": "the organisation",
    "question": "Where does the work fail?",
    "model": RUNNER.model_dump(mode="json"),
    "second_model": READER.model_dump(mode="json"),
}
LIKE = ("instructions for resolve:", "+Read the order first.")
Run = Callable[[str, dict[str, Any]], Any]


def _with(ask: Any, strategy: str, **more: Any) -> Any:
    return ask.model_copy(update={"strategy": strategy, **more})


# Each run: the agent's own instructions, and its run started on an ask with the strategy.
RUNS: dict[str, tuple[str, Run]] = {
    "a diagnosis": (
        diagnose.INSTRUCTIONS,
        lambda strategy, options: run_diagnosis(
            DiagnoseRequest.model_validate({**REQUEST, "strategy": strategy}), **options
        ),
    ),
    "a review": (
        review.INSTRUCTIONS,
        lambda strategy, options: run_review(review_ask(strategy=strategy), **options),
    ),
    "a plan": (
        performance.PLAN_INSTRUCTIONS,
        lambda strategy, options: run_plan(_with(plan_ask(), strategy), **options),
    ),
    "a change set": (
        performance.IMPLEMENT_INSTRUCTIONS,
        lambda strategy, options: run_implement(_with(implement_ask(), strategy), **options),
    ),
    "a change set with no plan": (
        performance.IMPLEMENT_LIKE_INSTRUCTIONS,
        lambda strategy, options: run_implement(
            _with(implement_ask(), strategy, plan=None, plan_record=None, like=LIKE), **options
        ),
    ),
    "a loop to track": (
        tracker.INSTRUCTIONS,
        lambda strategy, options: run_track(_with(track_ask(), strategy), **options),
    ),
}


class Ctx(Agents):
    run: str = ""
    strategy: str = ""


@pytest.fixture
def ctx() -> Ctx:
    found = Ctx()
    found.scripts[RUNNER.role] = ()
    return found


@given(parsers.parse("an ask for {run} with no strategy"))
def no_strategy(ctx: Ctx, run: str) -> None:
    ctx.run, ctx.strategy = run, ""


@given(parsers.parse('an ask for {run} with the strategy "{strategy}"'))
def a_strategy(ctx: Ctx, run: str, strategy: str) -> None:
    ctx.run, ctx.strategy = run, strategy


@given(parsers.parse("an ask for {run} with a strategy of spaces alone"))
def spaces(ctx: Ctx, run: str) -> None:
    ctx.run, ctx.strategy = run, "  \n "


@when("that agent's module is built")
def built(ctx: Ctx) -> None:
    answer = RUNS[ctx.run][1](ctx.strategy, ctx.options())
    assert "cannot be reached" in answer.error, "the module was built, and no model answered"


@then("its instructions are exactly the agent's own")
def own(ctx: Ctx) -> None:
    assert ctx.signature.instructions == RUNS[ctx.run][0]
    assert HEADING not in ctx.signature.instructions


@then(parsers.parse('its instructions are the agent\'s own, then "{heading}", then the strategy'))
def with_part(ctx: Ctx, heading: str) -> None:
    own = RUNS[ctx.run][0]
    assert heading == f"{HEADING}:"
    assert ctx.signature.instructions == f"{own}\n\n{heading}\n{ctx.strategy}"
    assert ctx.signature.instructions == with_strategy(own, f"\n {ctx.strategy}  ")


@given("a diagnose request as control posted it before the strategy existed")
def old_request() -> None:
    assert "strategy" not in REQUEST


@then("it is read with an empty strategy")
def read_empty() -> None:
    assert DiagnoseRequest.model_validate(REQUEST).strategy == ""


@then("the same request with a strategy keeps it")
def read_with() -> None:
    found = DiagnoseRequest.model_validate({**REQUEST, "strategy": "Rank by failed cases."})
    assert found.strategy == "Rank by failed cases."
