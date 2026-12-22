"""Step definitions for features/contexts_keep_lessons.feature (design notes 020 and 121).
Pure: a context recorded before the lessons writer was removed, from a committed fixture."""

import json
from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.context import AgentContext, context_id

scenarios("contexts_keep_lessons.feature")

FIXTURE = Path(__file__).parent / "fixtures" / "context-with-lessons.json"


class Ctx:
    def __init__(self) -> None:
        self.recorded_id = ""
        self.content: dict[str, object] = {}
        self.loaded: AgentContext | None = None
        self.found_id = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse("a context artefact recorded before note 121 with {n:d} lessons"))
def recorded(ctx: Ctx, n: int) -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    ctx.recorded_id = data["id"]
    ctx.content = data["context"]
    assert len(data["context"]["lessons"]) == n


@when("it is loaded and its id is computed")
def loaded(ctx: Ctx) -> None:
    ctx.loaded = AgentContext.model_validate(ctx.content)
    ctx.found_id = context_id(ctx.loaded)


@then("its id equals the recorded one")
def same_id(ctx: Ctx) -> None:
    assert ctx.found_id == ctx.recorded_id


@then(parsers.parse("it holds the same {n:d} lessons"))
def same_lessons(ctx: Ctx, n: int) -> None:
    assert ctx.loaded is not None
    assert len(ctx.loaded.lessons) == n
    assert [lesson.model_dump(mode="json") for lesson in ctx.loaded.lessons] == ctx.content[
        "lessons"
    ]
