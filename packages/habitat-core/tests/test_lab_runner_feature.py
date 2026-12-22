"""Step definitions for features/lab_runner.feature (design note 142)."""

import copy
import json
from typing import Any

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.gateway import BackendEndpoint, GatewayPlan, render
from habitat_core.problems import Problem
from habitat_core.workspace import RawFile, Workspace, validate_workspace

from .test_gateway_feature import ENDPOINTS, plan_for
from .workspaces import REFERENCE, example_workspace, raw_reference

scenarios("lab_runner.feature")

BRIDGE = "http://host.docker.internal:8290/v1"
HARNESS = {"backend": "lab_runner_bridge", "model": "sonnet"}


class Ctx:
    def __init__(self) -> None:
        self.raw_models: dict[str, Any] = {}
        self.loaded: Workspace | tuple[Problem, ...] | None = None
        self.workspace = example_workspace("commerce-demo")
        self.plan: GatewayPlan | tuple[Problem, ...] | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def reference_models() -> dict[str, Any]:
    return yaml.safe_load((REFERENCE / "models.yaml").read_text(encoding="utf-8"))


@given("a models file with a Claude Code lab runner for the fast profile")
def harness_on_fast(ctx: Ctx) -> None:
    data = reference_models()
    data.setdefault("lab_runners", {})["fast"] = {"claude-code": copy.deepcopy(HARNESS)}
    ctx.raw_models = data


@given(
    parsers.parse(
        "a models file with a lab runner for the workstation_fast profile on the undeclared "
        'backend "{backend}"'
    )
)
def undeclared(ctx: Ctx, backend: str) -> None:
    data = reference_models()
    data["lab_runners"]["workstation_fast"]["claude-code"] = {**HARNESS, "backend": backend}
    ctx.raw_models = data


@when("the workspace is loaded")
def load(ctx: Ctx) -> None:
    raw = raw_reference().model_copy(
        update={"models": RawFile(name="models.yaml", data=ctx.raw_models)}
    )
    ctx.loaded = validate_workspace(raw)


@then(parsers.parse('it is refused naming "{path}"'))
def refused(ctx: Ctx, path: str) -> None:
    assert isinstance(ctx.loaded, tuple), ctx.loaded
    assert any((p.path or "").startswith(path) for p in ctx.loaded), ctx.loaded


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    assert isinstance(ctx.workspace, Workspace)


@then(parsers.parse('the "{profile}" profile declares the lab runners "{a}" and "{b}"'))
def declares(ctx: Ctx, profile: str, a: str, b: str) -> None:
    assert sorted(ctx.workspace.models.lab_runners.get(profile, {})) == sorted([a, b])


@then(parsers.parse('the "{profile}" profile declares no harness lab runner'))
def no_harness(ctx: Ctx, profile: str) -> None:
    models = ctx.workspace.models
    kinds = {models.backends[r.backend].kind for r in models.lab_runners.get(profile, {}).values()}
    assert "agent_harness" not in kinds


@when("the gateway plan is built for the workstation_fast profile")
def built(ctx: Ctx) -> None:
    endpoints = {
        **ENDPOINTS,
        "lab_runner_bridge": BackendEndpoint(base_url=BRIDGE),
        "anthropic": BackendEndpoint(),
    }
    ctx.plan = plan_for(ctx.workspace, "workstation_fast", endpoints)
    assert isinstance(ctx.plan, GatewayPlan), ctx.plan


def _plan(ctx: Ctx) -> GatewayPlan:
    assert isinstance(ctx.plan, GatewayPlan)
    return ctx.plan


@then(parsers.parse('it serves "{a}", "{b}" and "{c}"'))
def serves(ctx: Ctx, a: str, b: str, c: str) -> None:
    roles = {r.role for r in _plan(ctx).routes}
    assert {a, b, c} <= roles, sorted(r for r in roles if "@" in r)


@then(parsers.parse('the key of "{role}" may call "{served}"'))
def key_calls(ctx: Ctx, role: str, served: str) -> None:
    key = next(k for k in _plan(ctx).model_keys if k.role == role)
    assert served in key.allowed_models


@then("no agent, customer, judge or person route is served on a lab runner")
def none_under_test(ctx: Ctx) -> None:
    names = set(ctx.workspace.models.lab_runners.get("workstation_fast", {}))
    for route in _plan(ctx).routes:
        base, _, name = route.role.partition("@")
        if name in names:
            assert base.startswith(("reflect.", "design.")), route.role


def _entry(ctx: Ctx, name: str) -> dict[str, Any]:
    rendered = json.loads(render(_plan(ctx)))
    return next(m for m in rendered["llm"]["models"] if m["name"] == name)


@then(parsers.parse('the rendered "{name}" calls the openAI provider at the bridge\'s address'))
def at_bridge(ctx: Ctx, name: str) -> None:
    found = _entry(ctx, name)
    assert found["provider"] == "openAI"
    assert found["params"]["baseUrl"] == BRIDGE


@then(parsers.parse('the rendered "{name}" calls the anthropic provider'))
def at_anthropic(ctx: Ctx, name: str) -> None:
    found = _entry(ctx, name)
    assert found["provider"] == "anthropic"
    assert "apiKey" not in found["params"]


@then("the rendered configuration holds no provider key")
def no_key(ctx: Ctx) -> None:
    text = render(_plan(ctx))
    assert "sk-ant" not in text
    assert "ANTHROPIC_API_KEY" not in text


def _spec(**extra: Any) -> Any:
    from habitat_core.lab import load_lab_spec

    data = {
        "version": 0, "kind": "layers", "agent": "gus", "departments": ["retail"],
        "seeds": [0], "budget": {"tokens": 1_000_000},
        "layers": {"prompt": {"budget": 30, "minibatch": 3, "validation_limit": 6}},
        **extra,
    }  # fmt: skip
    found = load_lab_spec(data, "experiments/x.yaml")
    assert not isinstance(found, tuple), found
    return found


@given(parsers.parse('a layers spec whose lab_runner is "{name}"'), target_fixture="spec")
def named_spec(name: str) -> Any:
    return _spec(lab_runner=name)


@when("it is checked against the workstation_fast profile", target_fixture="problems")
def checked(ctx: Ctx, spec: Any) -> Any:
    from habitat_core.lab import lab_problems

    return lab_problems(
        spec, "experiments/x.yaml", badges={"gus": ("retail",)}, options=(), priced=False,
        validation={"retail": ("1",)},
        lab_runners=tuple(ctx.workspace.models.lab_runners.get("workstation_fast", {})),
    )  # fmt: skip


@then(parsers.parse('the spec is refused naming "{path}"'))
def refused_spec(problems: Any, path: str) -> None:
    assert any(p.path == path for p in problems), problems


@then("a layers spec without lab_runner dumps no lab_runner field")
def no_field() -> None:
    assert "lab_runner" not in _spec().model_dump(mode="json")
