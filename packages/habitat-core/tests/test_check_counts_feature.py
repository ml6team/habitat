"""Step definitions for features/check_counts.feature (design note 175, part A, A1 and A2)."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import Check
from habitat_core.events import Actor, EpisodeGraded, envelope_hash

scenarios("check_counts.feature")

# The hash of this grade event, taken on 18 Dec 2026 before checks could hold counts.
HASH_BEFORE_COUNTS = "155161d0c14498af05c272344acfe3162cbe8a3ab4c34f7837c71332791930c1"


@dataclass
class Ctx:
    check: Check | None = None
    error: str = ""
    graded: EpisodeGraded | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _counts(text: str) -> dict[str, int]:
    found = re.fullmatch(r"met (-?\d+) of (\d+)", text)
    if found:
        return {"met": int(found.group(1)), "total": int(found.group(2))}
    found = re.fullmatch(r"met (\d+) and no total", text)
    if found:
        return {"met": int(found.group(1))}
    found = re.fullmatch(r"total (\d+) and no met", text)
    if found:
        return {"total": int(found.group(1))}
    raise AssertionError(f"unknown counts: {text}")


@when(parsers.parse("a check is built with {counts}"))
def built(ctx: Ctx, counts: str) -> None:
    try:
        ctx.check = Check.model_validate({"name": "ACTION", "passed": False, **_counts(counts)})
    except ValidationError as error:
        ctx.error = str(error)


@then(parsers.parse('it is refused because "{why}"'))
def refused(ctx: Ctx, why: str) -> None:
    assert ctx.check is None
    assert why in ctx.error


@then(parsers.parse("it serialises with met {met:d} and total {total:d}"))
def with_counts(ctx: Ctx, met: int, total: int) -> None:
    assert ctx.check is not None
    dumped = ctx.check.model_dump(mode="json")
    assert (dumped["met"], dumped["total"]) == (met, total)


@given("an episode's grade whose checks hold no counts")
def grade(ctx: Ctx) -> None:
    ctx.graded = EpisodeGraded(
        episode_id="e1", agent="kai", department="telecom", task_id="t1", outcome="fail",
        basis=("ENV_ASSERTION", "ACTION"),
        checks=(
            Check(name="ENV_ASSERTION", passed=True),
            Check(name="ACTION", passed=False, detail="toggle_data"),
        ),
        reported=(Check(name="COMMUNICATE", passed=True),),
        termination="user_stop", governed=True, trajectory="sha256:" + "1" * 64,
    )  # fmt: skip


@then("each check serialises as its name, whether it passed and its detail, and nothing else")
def as_before(ctx: Ctx) -> None:
    assert ctx.graded is not None
    for check in (*ctx.graded.checks, *ctx.graded.reported):
        assert set(check.model_dump(mode="json")) == {"name", "passed", "detail"}


@then("the grade event's hash is the one recorded before counts existed")
def same_hash(ctx: Ctx) -> None:
    assert ctx.graded is not None
    at = datetime(2026, 12, 18, tzinfo=UTC)
    actor = Actor(kind="system", id="grader")
    assert envelope_hash(0, "r1", at, actor, ctx.graded, "0" * 64) == HASH_BEFORE_COUNTS
