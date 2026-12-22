"""Step definitions for features/harness_profile.feature (design note 041)."""

import json

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.harness import (
    HarnessProfile,
    HarnessSettings,
    parse_settings,
    profile_id,
    settings_schema,
    settings_text,
)
from habitat_core.problems import Problem

scenarios("harness_profile.feature")

HARNESS = "habitat.dspy_react"


class Ctx:
    def __init__(self) -> None:
        self.profiles: list[HarnessProfile] = []
        self.parsed: HarnessSettings | Problem | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@when(parsers.parse("settings with a tool note of {length:d} characters are parsed"))
def long_note(ctx: Ctx, length: int) -> None:
    ctx.parsed = parse_settings(json.dumps({"tool_notes": {"find_member": "x" * length}}))


@when(parsers.parse('the settings text "{text}" is parsed'))
def parse_double(ctx: Ctx, text: str) -> None:
    ctx.parsed = parse_settings(text)


@when(parsers.parse("the settings text '{text}' is parsed"))
def parse_single(ctx: Ctx, text: str) -> None:
    ctx.parsed = parse_settings(text)


@then(parsers.parse('they are refused naming "{text}"'))
def refused(ctx: Ctx, text: str) -> None:
    assert isinstance(ctx.parsed, Problem), ctx.parsed
    assert text in ctx.parsed.message


@given(parsers.parse('the seed profile of "{agent}"'))
def seed(ctx: Ctx, agent: str) -> None:
    ctx.profiles.append(HarnessProfile(agent=agent, harness=HARNESS))


@given(parsers.parse('a profile of "{agent}" with the middleware "{first}" and "{second}"'))
def with_middleware(ctx: Ctx, agent: str, first: str, second: str) -> None:
    settings = HarnessSettings.model_validate({"middleware": [first, second]})
    ctx.profiles.append(HarnessProfile(agent=agent, harness=HARNESS, settings=settings))


@then("computing its id twice gives the same id")
def same_id(ctx: Ctx) -> None:
    profile = ctx.profiles[0]
    assert profile_id(profile) == profile_id(profile.model_copy())


@then("changing the agent, the harness or any setting changes the id")
def changes(ctx: Ctx) -> None:
    profile = ctx.profiles[0]
    base = profile_id(profile)
    variants = [
        profile.model_copy(update={"agent": "ben"}),
        profile.model_copy(update={"harness": "other"}),
        *(
            profile.model_copy(
                update={"settings": profile.settings.model_copy(update={name: value})}
            )
            for name, value in (
                ("instructions_at", "last_turn"),
                ("max_steps", 20),
                ("repeat_limit", 4),
                ("result_limit", 2000),
                ("middleware", ("argument_repair", "loop_guard")),
                ("tool_notes", {"find_member": "Pass the email as a plain string."}),
                ("hidden_tools", ("transfer_to_human_agents",)),
                ("sub_agents", ("verifier",)),
                ("retrieval", "bm25"),
            )
        ),
    ]
    ids = [profile_id(v) for v in variants]
    assert base not in ids
    assert len(set(ids)) == len(ids)


@then("the two profiles have the same id")
def same_ids(ctx: Ctx) -> None:
    first, second = ctx.profiles
    assert profile_id(first) == profile_id(second)


@then(
    "its settings are: instructions in the system message, 40 steps, 3 repeats, "
    "4000 characters, the loop guard only"
)
def defaults(ctx: Ctx) -> None:
    settings = ctx.profiles[0].settings
    assert settings.instructions_at == "system"
    assert (settings.max_steps, settings.repeat_limit, settings.result_limit) == (40, 3, 4000)
    assert settings.middleware == ("loop_guard",)
    assert (settings.tool_notes, settings.hidden_tools, settings.sub_agents) == ({}, (), ())
    assert settings.retrieval is None


def test_settings_text_round_trips() -> None:
    settings = HarnessSettings.model_validate(
        {"middleware": ["argument_repair", "loop_guard"], "tool_notes": {"a": "b"}}
    )
    assert parse_settings(settings_text(settings)) == settings


def test_the_schema_names_every_setting() -> None:
    properties = settings_schema()["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == set(HarnessSettings.model_fields)
