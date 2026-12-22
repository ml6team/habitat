"""Step definitions for features/second_model.feature (design note 164, B164.1 to B164.3 and
B164.6). Offline: the learn service is a function that keeps what it was asked, and no model
is called."""

import dataclasses
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.harness_asks import AgentUse
from habitat_core.harness_records import Move
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.agents import AgentCaps, AgentRun, read_role, run_agent
from habitat_control.shell.lab_harness import second_model_of
from habitat_control.shell.lab_stack_harness import use_of
from habitat_control.shell.runner import EpisodeError, Settings

from .fake_services import copy_reference, settings_for

scenarios("second_model.feature")

BODY: dict[str, object] = {"scope": "department:billing", "question": "Where does it fail?"}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.settings: Settings | None = None
        self.agent = ""
        self.loop = ""
        self.asked: list[tuple[str, Mapping[str, object]]] = []
        self.ran: AgentRun | None = None
        self.error: str | None = None
        self.uses: list[AgentUse] = []
        self.move: Move | None = None
        self.answer: dict[str, object] = {}
        self.use: AgentUse | None = None

    def load(self, root: Path, profile: str) -> None:
        found = settings_for(root, self.tmp / "runs")
        keys = {role: f"hab-key-{role}" for role in found.workspace.models.roles}
        self.settings = dataclasses.replace(
            found, profile=profile, transport="gateway", gateway_url="http://gateway:3000",
            keys=keys, lab_runner="claude-code",
        )  # fmt: skip

    def post(self, path: str, body: Mapping[str, object]) -> Mapping[str, object]:
        self.asked.append((path, body))
        return {"diagnoses": [], "refused": [], "iterations": 1, "error": None, "usage": []}


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


def _endpoint(ctx: Ctx, name: str) -> dict[str, Any]:
    assert len(ctx.asked) == 1, ctx.error
    found = ctx.asked[0][1][name]
    assert isinstance(found, dict)
    return found  # type: ignore[return-value]


@given(parsers.parse('the commerce demo\'s workspace on the profile "{profile}"'))
def demo(ctx: Ctx, profile: str) -> None:
    ctx.load(copy_reference(ctx.tmp), profile)


@given(parsers.parse('a workspace that declares no "{role}" role'))
def undeclared(ctx: Ctx, role: str) -> None:
    root = copy_reference(ctx.tmp)
    path = root / "models.yaml"
    models = yaml.safe_load(path.read_text(encoding="utf-8"))
    models["roles"] = [r for r in models["roles"] if r != role]
    path.write_text(yaml.safe_dump(models), encoding="utf-8")
    assert isinstance(load_workspace(root), Workspace)
    ctx.load(root, "workstation_fast")


@given(parsers.parse('an agent "{agent}" for the loop "{loop}" on a lab runner model'))
def agent(ctx: Ctx, agent: str, loop: str) -> None:
    ctx.agent, ctx.loop = agent, loop


@when("control runs the agent")
def runs(ctx: Ctx) -> None:
    assert ctx.settings is not None
    try:
        ctx.ran = run_agent(
            ctx.settings, None, agent=ctx.agent, loop=ctx.loop, caps=AgentCaps(), body=BODY,
            post=ctx.post,
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = str(error)


@then(parsers.parse('the agent is not started and the error names the role "{role}"'))
def not_started(ctx: Ctx, role: str) -> None:
    assert ctx.ran is None
    assert ctx.error is not None
    assert role in ctx.error
    assert "not declared" in ctx.error


@then("the learn service was asked nothing")
def asked_nothing(ctx: Ctx) -> None:
    assert ctx.asked == []


@then(parsers.parse('the request\'s second model is not on a "{family}" role'))
def not_family(ctx: Ctx, family: str) -> None:
    assert not str(_endpoint(ctx, "second_model")["role"]).startswith(family)


@then(parsers.parse('the request\'s model is on the role "{role}"'))
def model_role(ctx: Ctx, role: str) -> None:
    assert _endpoint(ctx, "model")["role"] == role


@then(parsers.parse('the request\'s second model is on the role "{role}"'))
def second_role(ctx: Ctx, role: str) -> None:
    assert _endpoint(ctx, "second_model")["role"] == role
    assert read_role(ctx.agent) == role


@then(parsers.parse('the request\'s model and second model each send the tag "{tag}"'))
def both_tagged(ctx: Ctx, tag: str) -> None:
    from habitat_core.domain import ModelEndpoint
    from habitat_core.traces import meter_tag_of

    for name in ("model", "second_model"):
        endpoint = ModelEndpoint.model_validate(_endpoint(ctx, name))
        assert meter_tag_of(endpoint) == tag, f"{name} sends {meter_tag_of(endpoint)!r}"


def _route(ctx: Ctx, role: str) -> Any:
    from habitat_core.gateway import resolve_routes

    assert ctx.settings is not None
    models = ctx.settings.workspace.models
    routes = resolve_routes(models, ctx.settings.profile)
    assert isinstance(routes, dict), routes
    return models.profiles[ctx.settings.profile][routes[role]]


@then(parsers.parse('the route of "{role}" names the model the route of "{other}" names'))
def same_model(ctx: Ctx, role: str, other: str) -> None:
    mine, theirs = _route(ctx, role), _route(ctx, other)
    assert (mine.backend, mine.model) == (theirs.backend, theirs.model)


@then(
    parsers.parse(
        'the route of "{role}" has reasoning off, temperature 0 and {tokens:d} output tokens'
    )
)
def reading_settings(ctx: Ctx, role: str, tokens: int) -> None:
    found = _route(ctx, role)
    assert found.reasoning_effort == "none"
    assert found.temperature == 0
    assert found.max_tokens == tokens
    assert found.thinking_budget is None


@given(
    parsers.parse(
        "an agent's use of {calls:d} calls to the second model in {seconds:f} seconds "
        "with {cut:d} cut off"
    )
)
@given(
    parsers.parse(
        "another use of {calls:d} calls to the second model in {seconds:f} seconds "
        "with {cut:d} cut off"
    )
)
def a_use(ctx: Ctx, calls: int, seconds: float, cut: int) -> None:
    ctx.uses.append(
        AgentUse(second_model_calls=calls, second_model_seconds=seconds, second_model_cut_off=cut)
    )


@when("a move is recorded with that use")
@when("a move is recorded with those uses")
def recorded(ctx: Ctx) -> None:
    ctx.move = Move(
        number=2, tool="diagnose", reason="the fixed order", **second_model_of(ctx.uses)
    )


@then(
    parsers.parse(
        "the move holds {asks:d} asks of the second model, {seconds:f} seconds and {cut:d} cut off"
    )
)
def move_holds(ctx: Ctx, asks: int, seconds: float, cut: int) -> None:
    assert ctx.move is not None
    assert (
        ctx.move.second_model_asks, ctx.move.second_model_seconds, ctx.move.second_model_cut_off,
    ) == (asks, seconds, cut)  # fmt: skip


@then("the move's record names no field of the second model")
def no_fields(ctx: Ctx) -> None:
    assert ctx.move is not None
    assert not [name for name in ctx.move.model_dump(mode="json") if "second_model" in name]


@given(
    parsers.parse(
        "a learn service's diagnosis answer of {calls:d} calls to the second model in "
        "{seconds:f} seconds with {cut:d} cut off"
    )
)
def learn_answer(ctx: Ctx, calls: int, seconds: float, cut: int) -> None:
    ctx.answer = {
        "diagnoses": [], "iterations": 7, "second_model_calls": calls,
        "second_model_seconds": seconds, "second_model_cut_off": cut,
    }  # fmt: skip


@when("control reads the agent's use from it")
def reads_use(ctx: Ctx) -> None:
    ctx.use = use_of(ctx.answer, AgentRun(work="diagnose-1"))


@then(parsers.parse("the use holds {calls:d} calls, {seconds:f} seconds and {cut:d} cut off"))
def use_holds(ctx: Ctx, calls: int, seconds: float, cut: int) -> None:
    assert ctx.use is not None
    assert (
        ctx.use.second_model_calls, ctx.use.second_model_seconds, ctx.use.second_model_cut_off,
    ) == (calls, seconds, cut)  # fmt: skip
