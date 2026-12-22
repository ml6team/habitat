"""Step definitions for features/model_view.feature (design note 129)."""

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.gateway import resolve_routes
from habitat_core.model_view import ModelsView, model_view
from habitat_core.prices import model_price
from habitat_core.workspace import RawFile, Workspace, validate_workspace
from tests.workspaces import REFERENCE, raw_reference, reference_workspace

scenarios("model_view.feature")


class Ctx:
    def __init__(self) -> None:
        self.workspace: Workspace | None = None
        self.view = ModelsView()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def workspace(ctx: Ctx) -> Workspace:
    assert ctx.workspace is not None
    return ctx.workspace


def loaded(ctx: Ctx, **files: RawFile) -> None:
    found = validate_workspace(raw_reference().model_copy(update=files))
    assert isinstance(found, Workspace), found
    ctx.workspace = found


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    ctx.workspace = reference_workspace()


@given("the reference workspace with its prices")
def with_prices(ctx: Ctx) -> None:
    data = yaml.safe_load((Path(REFERENCE) / "prices.yaml").read_text())
    loaded(ctx, prices=RawFile(name="prices.yaml", data=data))
    assert workspace(ctx).prices is not None


@given(parsers.parse('the reference workspace without options for "{profile}"'))
def without_options(ctx: Ctx, profile: str) -> None:
    models = raw_reference().models
    assert models is not None
    data: dict[str, Any] = copy.deepcopy(models.data)  # pyright: ignore[reportAssignmentType]
    del data["options"][profile]
    loaded(ctx, models=RawFile(name="models.yaml", data=data))


@when("its model view is projected")
def project(ctx: Ctx) -> None:
    ctx.view = model_view(workspace(ctx))


@then("every agent's module under every profile has the model its role resolves to")
def resolved(ctx: Ctx) -> None:
    models = workspace(ctx).models
    assert [a.agent for a in ctx.view.agents] == [a.id for a in workspace(ctx).agents]
    checked = 0
    for profile in ctx.view.profiles:
        routes = resolve_routes(models, profile)
        assert not isinstance(routes, tuple), routes
        for agent in ctx.view.agents:
            for module in agent.modules:
                expected = models.profiles[profile][routes[module.role]]
                assert module.profiles[profile].model == expected.model
                assert module.profiles[profile].reasoning_effort == expected.reasoning_effort
                checked += 1
    assert checked > 0


@then("each route names its backend's kind and the price prices.yaml gives its model, or none")
def priced(ctx: Ctx) -> None:
    found = workspace(ctx)
    kinds: set[str] = set()
    for agent in ctx.view.agents:
        for module in agent.modules:
            for route in module.profiles.values():
                assert route.kind == found.models.backends[route.backend].kind
                kinds.add(route.kind)
                price = model_price(found.prices, route.model)
                assert route.price == (price[1] if price else None)
    assert {"ollama", "openai_compatible"} <= kinds
    stub = next(iter(ctx.view.agents)).modules[0].profiles["stub"]
    assert stub.priced_as is not None
    assert stub.price is not None


@then(
    parsers.parse(
        'under "{profile}" every agent lists the profile\'s options with model and reasoning'
    )
)
def options(ctx: Ctx, profile: str) -> None:
    declared = workspace(ctx).models.options[profile]
    for agent in ctx.view.agents:
        listed = agent.options[profile]
        assert [o.name for o in listed] == list(declared)
        for option in listed:
            assert option.route.model == declared[option.name].model
            assert option.route.reasoning_effort == declared[option.name].reasoning_effort


@then(parsers.parse('under "{profile}" every agent lists the option "{name}"'))
def option_named(ctx: Ctx, profile: str, name: str) -> None:
    assert all(name in [o.name for o in a.options[profile]] for a in ctx.view.agents)


@then(parsers.parse('no agent lists options under "{profile}"'))
def without(ctx: Ctx, profile: str) -> None:
    assert profile in ctx.view.profiles
    assert all(profile not in a.options for a in ctx.view.agents)
