"""Step definitions for features/context.feature (design note 020). Offline."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, Lesson
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_rollout.api import create_app
from habitat_rollout.core.render import lessons_text
from habitat_rollout.shell.modules import resolve_predictor

scenarios("context.feature")

HARNESS = "habitat.dspy_react"


class Ctx:
    def __init__(self) -> None:
        self.modules: tuple[str, ...] = ()
        self.instructions: dict[str, str] = {}
        self.lessons: tuple[Lesson, ...] = ()
        self.response: Any = None
        self.signature_instructions = ""
        self.lessons_input = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def names(text: str) -> list[str]:
    return [part.strip().strip('"') for part in text.replace(" and ", ", ").split(",")]


@given(parsers.parse("an agent with the modules {modules}"))
def agent_modules(ctx: Ctx, modules: str) -> None:
    ctx.modules = tuple(names(modules))


@given(parsers.parse("a context with instructions for {modules}"))
def context_for(ctx: Ctx, modules: str) -> None:
    ctx.instructions = {m: f"Instructions for {m}." for m in names(modules)}


@given(parsers.parse('a context whose resolve instructions say "{text}"'))
def resolve_says(ctx: Ctx, text: str) -> None:
    ctx.instructions = {"triage": "Name the need.", "resolve": text}


@given(parsers.parse('the lesson "{text}"'))
def a_lesson(ctx: Ctx, text: str) -> None:
    ctx.lessons = (Lesson(text=text, cites=("e1",)),)


def context(ctx: Ctx) -> AgentContext:
    return AgentContext(
        agent="ava", harness=HARNESS, instructions=ctx.instructions, lessons=ctx.lessons
    )


@when("the episode is requested")
def request_episode(ctx: Ctx) -> None:
    body = {
        "session_id": "s1",
        "env_url": "http://env.invalid",
        "mcp_url": "http://env.invalid/mcp/retail",
        "agent": {
            "id": "ava",
            "name": "Ava",
            "role_card": "An agent.",
            "harness": HARNESS,
            "modules": list(ctx.modules),
            "context": context(ctx).model_dump(mode="json"),
        },
        "opening": {"policy": "Be kind.", "tools": [], "transcript": []},
        "models": {
            "resolve": {
                "role": "agent.ava.resolve",
                "model": "openai/agent.ava.resolve",
                "base_url": "http://gateway.invalid",
                "governed": True,
            }
        },
    }
    ctx.response = TestClient(create_app()).post("/episodes", json=body)


@then(parsers.parse('it is refused naming "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    assert ctx.response.status_code == 422
    assert name in ctx.response.text


@when("the resolve module is built")
def build_resolve(ctx: Ctx) -> None:
    found = context(ctx)
    signature = resolve_predictor(found.instructions["resolve"]).signature
    ctx.signature_instructions = str(getattr(signature, "instructions", ""))
    ctx.lessons_input = lessons_text(found.lessons)


@then(parsers.parse('its instructions are "{text}"'))
def instructions_are(ctx: Ctx, text: str) -> None:
    assert ctx.signature_instructions == text


@then(parsers.parse('its lessons input reads "{text}"'))
def lessons_read(ctx: Ctx, text: str) -> None:
    assert ctx.lessons_input == text


@when(parsers.parse('the harness "{name}" is described'))
def describe(ctx: Ctx, name: str) -> None:
    ctx.response = TestClient(create_app()).get(f"/harness/{name}")


@then(parsers.parse("it lists the modules {modules} with their default instructions"))
def lists_modules(ctx: Ctx, modules: str) -> None:
    assert ctx.response.status_code == 200
    found = ctx.response.json()["modules"]
    assert sorted(found) == sorted(names(modules))
    assert all(len(text) > 40 for text in found.values())
