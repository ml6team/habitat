"""Step definitions for features/grading_pool.feature (design note 069)."""

import os
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, scenarios, then, when

from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.grading import GradingPool, workers_from
from habitat_grader.shell.replay import grade, scripted_record

scenarios("grading_pool.feature")

REPO = Path(__file__).resolve().parents[3]
ROOT = REPO / "examples" / "commerce-demo"


@pytest.fixture
def ctx() -> dict[str, Any]:
    return {}


@when("the grader's workers are read from an environment that names none")
def read_none(ctx: dict[str, Any]) -> None:
    ctx["workers"] = workers_from({})
    assert workers_from({"HABITAT_GRADER_WORKERS": "3"}) == 3


@then("there are no workers")
def no_workers(ctx: dict[str, Any]) -> None:
    assert ctx["workers"] == 0


@given("the reference workspace's grader context")
def reference(ctx: dict[str, Any]) -> None:
    found = load_context(ROOT)
    assert isinstance(found, GraderContext), found
    ctx["context"] = found


@when("a scripted retail record is graded in a worker and in the grader")
def graded_both(ctx: dict[str, Any]) -> None:
    context: GraderContext = ctx["context"]
    environment = context.departments["retail"].environment
    record = scripted_record(environment, "retail", "0", (), 0)
    os.environ.setdefault("PYTHONHASHSEED", "0")
    pool = GradingPool(ROOT, 1)
    try:
        ctx["reports"] = (pool.grade(record), grade(context, record))
    finally:
        pool.close()


@then("the two reports are equal")
def equal(ctx: dict[str, Any]) -> None:
    worker, here = ctx["reports"]
    assert worker == here
