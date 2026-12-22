"""Step definitions for features/model_options.feature (design note 099)."""

import copy
import json
from typing import Any

import jsonschema
import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.episodes import Usage
from habitat_core.events import (
    EpisodeStarted,
    Log,
    RunStarted,
    TaskQueued,
    computed_hash,
    envelope_json,
)
from habitat_core.gateway import GatewayPlan, option_role, render, split_option
from habitat_core.jsonl import Loaded, load
from habitat_core.prices import RolePrice, episode_cost, role_prices, usage_price
from habitat_core.problems import Problem
from habitat_core.workspace import Price, RawFile, Workspace, validate_workspace

from .factories import AGENTS, DEPARTMENTS, add, layout
from .test_gateway_feature import SCHEMA, SECRET_VALUES, fake_keys, plan_for
from .workspaces import REFERENCE, REPO, example_workspace, raw_reference

scenarios("model_options.feature")

SAMPLE_RUN = REPO / "fixtures" / "sample-run" / "events.jsonl"
FAST_OPTIONS = ("flash-low", "flash-medium", "lite-high", "lite-low")
FAMILIES_WITHOUT_OPTIONS = ("customer.", "judge.", "reflect.", "design.", "person.")


class Ctx:
    def __init__(self) -> None:
        self.workspace = example_workspace("commerce-demo")
        self.raw_models: dict[str, Any] = {}
        self.loaded: Workspace | tuple[Problem, ...] | None = None
        self.plans: dict[str, GatewayPlan] = {}
        self.rendered: dict[str, str] = {}
        self.usage: tuple[Usage, ...] = ()
        self.profile = ""
        self.cost: float | None = -1.0
        self.listed: tuple[RolePrice, ...] = ()
        self.log: Log = ()
        self.lines: list[str] = []
        self.reloaded: Log = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def agent_roles(workspace: Workspace) -> tuple[str, ...]:
    return tuple(sorted(r for r in workspace.models.roles if r.startswith("agent.")))


def option_names(workspace: Workspace, profile: str) -> tuple[str, ...]:
    return tuple(sorted(workspace.models.options.get(profile, {})))


@given("the reference workspace with its options and its price table")
def reference(ctx: Ctx) -> None:
    assert ctx.workspace.prices is not None
    assert option_names(ctx.workspace, "fast") == FAST_OPTIONS
    assert option_names(ctx.workspace, "stub") == FAST_OPTIONS


# --- B099.1 ------------------------------------------------------------------------------------


def reference_models() -> dict[str, Any]:
    return yaml.safe_load((REFERENCE / "models.yaml").read_text(encoding="utf-8"))


LITE = {"backend": "vertex_eu", "model": "gemini-3.5-flash-lite", "reasoning_effort": "low"}


@given(parsers.re(r'a models file with the fast option "(?P<name>[^"]+)"'))
def misnamed(ctx: Ctx, name: str) -> None:
    data = reference_models()
    data["options"]["fast"][name] = copy.deepcopy(LITE)
    ctx.raw_models = data


@given(
    parsers.re(
        r'a models file with the fast option "(?P<name>[^"]+)" on the undeclared backend '
        r'"(?P<backend>[^"]+)"'
    )
)
def undeclared_backend(ctx: Ctx, name: str, backend: str) -> None:
    data = reference_models()
    assert backend not in data["backends"]
    data["options"]["fast"][name] = {**LITE, "backend": backend}
    ctx.raw_models = data


@given(
    parsers.re(
        r'a models file with the option "(?P<name>[^"]+)" for the undeclared profile '
        r'"(?P<profile>[^"]+)"'
    )
)
def undeclared_profile(ctx: Ctx, name: str, profile: str) -> None:
    data = reference_models()
    assert profile not in data["profiles"]
    data["options"][profile] = {name: copy.deepcopy(LITE)}
    ctx.raw_models = data


@when("the workspace is loaded")
def load_workspace(ctx: Ctx) -> None:
    raw = raw_reference().model_copy(
        update={"models": RawFile(name="models.yaml", data=ctx.raw_models)}
    )
    ctx.loaded = validate_workspace(raw)


@then(parsers.parse('it is refused naming the option "{name}"'))
def refused_naming(ctx: Ctx, name: str) -> None:
    assert isinstance(ctx.loaded, tuple), "the workspace loaded"
    assert ctx.loaded, "no problem reported"
    # Refused for the option and nothing else, and the problem names it.
    assert all(p.file == "models.yaml" and "options." in (p.path or "") for p in ctx.loaded), [
        p.render() for p in ctx.loaded
    ]
    assert any(name in f"{p.path} {p.message}" for p in ctx.loaded), [
        p.render() for p in ctx.loaded
    ]


# --- B099.2, B099.3 ----------------------------------------------------------------------------


def entries(text: str) -> dict[str, dict[str, Any]]:
    return {m["name"]: m for m in json.loads(text)["llm"]["models"]}


def llm_keys(text: str) -> list[dict[str, Any]]:
    return json.loads(text)["llm"]["policies"]["apiKey"]["keys"]


def render_profile(ctx: Ctx, profile: str) -> None:
    found = plan_for(ctx.workspace, profile)
    assert isinstance(found, GatewayPlan), found
    ctx.plans[profile] = found
    ctx.rendered[profile] = render(found)


@when("the gateway configuration is rendered for every profile")
def render_every(ctx: Ctx) -> None:
    for profile in ctx.workspace.models.profiles:
        render_profile(ctx, profile)


@when("the gateway configuration is rendered for the fast profile")
def render_fast(ctx: Ctx) -> None:
    render_profile(ctx, "fast")


@then("no rendered configuration contains a credential value")
def no_credentials(ctx: Ctx) -> None:
    keys = fake_keys(ctx.workspace)
    for text in ctx.rendered.values():
        assert not any(value in text for value in SECRET_VALUES)
        assert not any(key in text for key in keys.values()), "plaintext virtual key rendered"
        for model in json.loads(text)["llm"]["models"]:
            assert "apiKey" not in model.get("params", {})
        jsonschema.validate(json.loads(text), SCHEMA)


@then("every option route is allowed to exactly one key, its agent role's own")
def own_key_only(ctx: Ctx) -> None:
    served = 0
    for profile, text in ctx.rendered.items():
        for name in entries(text):
            role, option = split_option(name)
            if option is None:
                continue
            served += 1
            allowed = [k for k in llm_keys(text) if name in k.get("allowedModels", [])]
            assert [k["metadata"]["role"] for k in allowed] == [role], (profile, name)
        # The plan says the same: the role's key lists the role, then its options.
        for key in ctx.plans[profile].model_keys:
            assert key.allowed_models[0] == key.role
            assert all(
                split_option(m) == (key.role, m.split("@")[1]) for m in key.allowed_models[1:]
            )
    assert served > 0, "no profile rendered an option route"


@then("there is one model key per declared role and no other")
def no_new_key(ctx: Ctx) -> None:
    for text in ctx.rendered.values():
        roles = [k["metadata"]["role"] for k in llm_keys(text)]
        assert sorted(roles) == sorted(ctx.workspace.models.roles)


@then(
    "every agent role has one route per option of the profile, named after the role and the option"
)
def routes_per_option(ctx: Ctx) -> None:
    names = set(entries(ctx.rendered["fast"]))
    expected = {
        option_role(role, option)
        for role in agent_roles(ctx.workspace)
        for option in option_names(ctx.workspace, "fast")
    }
    assert len(expected) == len(agent_roles(ctx.workspace)) * 4
    assert {n for n in names if split_option(n)[1] is not None} == expected
    # The declared roles' own routes are all still there.
    assert set(ctx.workspace.models.roles) <= names


@then(parsers.parse('"{name}" runs "{model}" with reasoning effort "{effort}" as a default'))
def option_runs(ctx: Ctx, name: str, model: str, effort: str) -> None:
    entry = entries(ctx.rendered["fast"])[name]
    assert entry["provider"] == "vertex"
    assert entry["params"]["model"] == model
    assert entry["params"]["vertexRegion"] == "eu"
    assert entry["defaults"]["reasoning_effort"] == effort
    assert "overrides" not in entry
    route = next(r for r in ctx.plans["fast"].routes if r.role == name)
    assert (route.model, route.reasoning_effort) == (model, effort)


@then("no customer, judge, reflection, design or person role has an option route")
def agents_only(ctx: Ctx) -> None:
    optioned = [n for n in entries(ctx.rendered["fast"]) if split_option(n)[1] is not None]
    assert optioned
    assert all(n.startswith("agent.") for n in optioned)
    assert not any(n.startswith(FAMILIES_WITHOUT_OPTIONS) for n in optioned)


# --- B099.5 ------------------------------------------------------------------------------------


@given(
    parsers.parse(
        'an episode whose "{role}" usage was {total:d} input tokens, {cached:d} of them cached, '
        "and {output:d} output tokens"
    )
)
def option_usage(ctx: Ctx, role: str, total: int, cached: int, output: int) -> None:
    ctx.usage = (
        Usage(
            role=role, calls=2, input_tokens=total, cached_input_tokens=cached, output_tokens=output
        ),
    )


@when(parsers.parse('the cost of the episode on the "{profile}" profile is computed'))
def compute(ctx: Ctx, profile: str) -> None:
    ctx.profile = profile
    ctx.cost = episode_cost(ctx.workspace, profile, ctx.usage)


@then("the cost is none")
def cost_none(ctx: Ctx) -> None:
    assert ctx.cost is None


@then(parsers.parse("the cost is {dollars:g} dollars"))
def cost_is(ctx: Ctx, dollars: float) -> None:
    assert ctx.cost == pytest.approx(dollars, abs=1e-9)


@then("that usage alone is priced at none")
def usage_none(ctx: Ctx) -> None:
    assert usage_price(ctx.workspace, ctx.profile, ctx.usage[0]) is None


@then(parsers.parse("that usage alone is priced at {dollars:g} dollars"))
def usage_is(ctx: Ctx, dollars: float) -> None:
    found = usage_price(ctx.workspace, ctx.profile, ctx.usage[0])
    assert found == pytest.approx(dollars, abs=1e-9)


@when(parsers.parse('the prices of the "{profile}" profile are listed per role'))
def list_prices(ctx: Ctx, profile: str) -> None:
    found = role_prices(ctx.workspace, profile)
    assert all(isinstance(r, RolePrice) for r in found), found
    ctx.listed = tuple(r for r in found if isinstance(r, RolePrice))
    ctx.profile = profile


@then(
    parsers.parse(
        '"{role}" runs "{model}" priced at {input:g}, {cached:g} and {output:g} per million tokens'
    )
)
def option_priced(
    ctx: Ctx, role: str, model: str, input: float, cached: float, output: float
) -> None:
    row = next(r for r in ctx.listed if r.role == role)
    assert row.model == model
    assert row.price == Price(input=input, cached_input=cached, output=output)


@then("every declared role is listed, and beside them only each agent role's options")
def listed_roles(ctx: Ctx) -> None:
    expected = {
        *ctx.workspace.models.roles,
        *(
            option_role(role, option)
            for role in agent_roles(ctx.workspace)
            for option in option_names(ctx.workspace, ctx.profile)
        ),
    }
    assert [r.role for r in ctx.listed] == sorted(expected)


# --- B099.6 ------------------------------------------------------------------------------------


@when(parsers.parse('an episode start with the option "{option}" is recorded and loaded again'))
def record_option(ctx: Ctx, option: str) -> None:
    run = RunStarted(
        run_id="exp-layers-s0", workspace="commerce-demo", profile="stub", seed=0,
        departments=DEPARTMENTS, agents=AGENTS, layout=layout(),
    )  # fmt: skip
    start = EpisodeStarted(
        agent="ava", department="retail", task_id="1", split="validation", seed=0,
        episode_id="e1", profile="stub", model_option=option,
    )  # fmt: skip
    ctx.log = add(add(add((), run), TaskQueued(department="retail", task_id="1")), start)
    text = "".join(envelope_json(e) + "\n" for e in ctx.log)
    assert f'"model_option":"{option}"' in text
    loaded = load(text)
    assert isinstance(loaded, Loaded), loaded
    ctx.reloaded = loaded.log


@then(parsers.parse('its start names the model option "{option}"'))
def names_option(ctx: Ctx, option: str) -> None:
    started = ctx.reloaded[-1].payload
    assert isinstance(started, EpisodeStarted)
    assert started.model_option == option


@given("the sample run's log, recorded before this note")
def sample_run(ctx: Ctx) -> None:
    ctx.lines = SAMPLE_RUN.read_text(encoding="utf-8").splitlines()
    assert sum('"EpisodeStarted"' in line for line in ctx.lines) > 100
    assert not any("model_option" in line for line in ctx.lines)


@when("it is loaded again")
def reload_sample(ctx: Ctx) -> None:
    loaded = load("".join(line + "\n" for line in ctx.lines))
    assert isinstance(loaded, Loaded), loaded
    ctx.log = ctx.reloaded = loaded.log


@then("no episode start names a model option")
def no_option(ctx: Ctx) -> None:
    starts = [e.payload for e in ctx.reloaded if isinstance(e.payload, EpisodeStarted)]
    assert starts
    assert all(s.model_option is None for s in starts)
    assert all("model_option" not in s.model_dump(mode="json") for s in starts)


@then("its hash is unchanged")
@then("every envelope's hash is unchanged")
def hashes_unchanged(ctx: Ctx) -> None:
    assert ctx.reloaded
    assert [computed_hash(e) for e in ctx.reloaded] == [e.hash for e in ctx.log]
    if ctx.lines:
        assert [envelope_json(e) for e in ctx.reloaded] == ctx.lines


# --- B099.7 ------------------------------------------------------------------------------------


@when("every profile of both workspaces is rendered")
def render_both(ctx: Ctx) -> None:
    for name in ("commerce-demo", "library-desk"):
        workspace = example_workspace(name)
        for profile in workspace.models.profiles:
            found = plan_for(workspace, profile)
            assert isinstance(found, GatewayPlan), (name, profile, found)
            ctx.rendered[f"{name}/{profile}"] = render(found)


@then("each configuration validates against the pinned agentgateway schema")
def schema_valid(ctx: Ctx) -> None:
    # Both workspaces, every profile (note 122 added local_smoke; note 124 the reference
    # workspace's workstation and, in its amendment, workstation_fast; note 145 the
    # calibration ladder's larger rungs, workstation_9b and workstation_35b).
    profiles = ("local", "local_fast", "local_smoke", "test", "stub", "fast")
    expected = {f"{w}/{p}" for w in ("commerce-demo", "library-desk") for p in profiles}
    expected |= {"commerce-demo/workstation", "commerce-demo/workstation_fast"}
    expected |= {"commerce-demo/workstation_9b", "commerce-demo/workstation_35b"}
    assert set(ctx.rendered) == expected
    for text in ctx.rendered.values():
        jsonschema.validate(json.loads(text), SCHEMA)


@then("each holds a route for every agent role and option its profile declares")
def option_routes_rendered(ctx: Ctx) -> None:
    for key, text in ctx.rendered.items():
        name, profile = key.split("/")
        workspace = example_workspace(name)
        options = option_names(workspace, profile)
        assert options, f"{key} declares no option"
        expected = {option_role(r, o) for r in agent_roles(workspace) for o in options}
        found = {n for n in entries(text) if split_option(n)[1] is not None}
        # Note 122 §2: customer roles' simulator routes sit beside the options.
        assert {n for n in found if n.startswith("agent.")} == expected, key
        # Design note 142: the lab roles' lab runner routes sit beside them too.
        assert all(n.startswith(("agent.", "customer.", "reflect.", "design.")) for n in found), key
