"""Step definitions for features/second_model.feature (design note 164): the reading roles of
the harness's agents in a role's name, the gateway's plan, a move's record and an agent's use.
Pure: no gateway and no model."""

import hashlib

import pytest
from pytest_bdd import given, parsers, scenarios, then

from habitat_core.gateway import (
    LAB_RUNNER_FAMILIES,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
)
from habitat_core.harness_asks import AgentUse
from habitat_core.harness_records import Move
from habitat_core.roles import is_pattern, is_role

from .test_gateway_feature import ENDPOINTS, EXPIRES
from .workspaces import reference_tool_lock, reference_workspace

scenarios("second_model.feature")

SECOND = ("second_model_asks", "second_model_seconds", "second_model_cut_off")


class Ctx:
    def __init__(self) -> None:
        self.plan: GatewayPlan | None = None
        self.move: Move | None = None
        self.use: AgentUse | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('the gateway\'s plan for the commerce demo on the profile "{profile}"'))
def planned(ctx: Ctx, profile: str) -> None:
    workspace = reference_workspace()
    keys = {
        name: f"hab-test-{hashlib.sha256(name.encode()).hexdigest()[:24]}"
        for name in key_names(workspace)
    }
    found = plan(
        workspace, profile=profile, run="run-1", expires_at=EXPIRES, keys=keys,
        endpoints=ENDPOINTS,
        targets=GatewayTargets(env_url="http://env:8080", collector="otel-collector:4317"),
        tools=reference_tool_lock(),
    )  # fmt: skip
    assert isinstance(found, GatewayPlan), found
    ctx.plan = found


def _allowed(ctx: Ctx, role: str) -> tuple[str, ...]:
    assert ctx.plan is not None
    (key,) = [k for k in ctx.plan.model_keys if k.role == role]
    return key.allowed_models


@then(parsers.parse('the key of "{role}" may not call "{route}"'))
def may_not(ctx: Ctx, role: str, route: str) -> None:
    assert route not in _allowed(ctx, role)


@then(parsers.parse('the key of "{role}" may call "{route}" and nothing else'))
def may_only(ctx: Ctx, role: str, route: str) -> None:
    assert _allowed(ctx, role) == (route,)


@then(parsers.parse('the plan has a route for "{a}", "{b}", "{c}" and "{d}"'))
def has_routes(ctx: Ctx, a: str, b: str, c: str, d: str) -> None:
    assert ctx.plan is not None
    served = {route.role for route in ctx.plan.routes}
    assert {a, b, c, d} <= served


@then(parsers.parse('"{role}" is none of the lab runner\'s roles'))
def not_lab_runner(role: str) -> None:
    assert not role.startswith(LAB_RUNNER_FAMILIES)


@then(parsers.parse('"{role}" is a role\'s name'))
def role_name(role: str) -> None:
    assert is_role(role)


@then(parsers.parse('"{pattern}" is a route pattern'))
def route_pattern(pattern: str) -> None:
    assert is_pattern(pattern)


@given("a move that asked the second model nothing")
def move_none(ctx: Ctx) -> None:
    ctx.move = Move(number=2, tool="diagnose", reason="the fixed order")


@given(
    parsers.parse(
        "a move that asked the second model {asks:d} times in {seconds:f} seconds "
        "with {cut:d} cut off"
    )
)
def move_asked(ctx: Ctx, asks: int, seconds: float, cut: int) -> None:
    ctx.move = Move(
        number=2, tool="diagnose", reason="the fixed order", second_model_asks=asks,
        second_model_seconds=seconds, second_model_cut_off=cut,
    )  # fmt: skip


@then("its record holds no field of the second model")
def no_fields(ctx: Ctx) -> None:
    assert ctx.move is not None
    assert not set(SECOND) & set(ctx.move.model_dump(mode="json"))


@then(parsers.parse("read back it holds {asks:d} asks, {seconds:f} seconds and {cut:d} cut off"))
@then(parsers.parse("read back it holds {asks:d} asks, {seconds:d} seconds and {cut:d} cut off"))
def read_back(ctx: Ctx, asks: int, seconds: float, cut: int) -> None:
    assert ctx.move is not None
    found = Move.model_validate(ctx.move.model_dump(mode="json"))
    assert (found.second_model_asks, found.second_model_seconds, found.second_model_cut_off) == (
        asks, float(seconds), cut,
    )  # fmt: skip


@given(
    parsers.parse(
        "an agent's use of {calls:d} calls to the second model in {seconds:f} seconds "
        "with {cut:d} cut off"
    )
)
def use_of(ctx: Ctx, calls: int, seconds: float, cut: int) -> None:
    ctx.use = AgentUse(
        second_model_calls=calls, second_model_seconds=seconds, second_model_cut_off=cut
    )


@then(parsers.parse("read back it holds {seconds:f} seconds and {cut:d} cut off"))
def use_back(ctx: Ctx, seconds: float, cut: int) -> None:
    assert ctx.use is not None
    found = AgentUse.model_validate(ctx.use.model_dump(mode="json"))
    assert (found.second_model_seconds, found.second_model_cut_off) == (seconds, cut)
