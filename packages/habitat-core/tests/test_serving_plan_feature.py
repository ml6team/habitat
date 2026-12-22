"""Step definitions for features/serving_plan.feature (design note 124 §1)."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.problems import Problem
from habitat_core.serving import (
    VLLM_TOTAL_GIB,
    Arm,
    ConcurrentPlan,
    MemoryShare,
    MemorySplit,
    ServingPlan,
    concurrent_plan,
    memory_split,
    server_problems,
    server_settings,
    serving_plan,
)
from habitat_core.workspace import AgentManifest, Backend, ModelsManifest

scenarios("serving_plan.feature")

ROOT = Path(__file__).resolve().parents[3]
TAU_TOWN = ROOT / "examples" / "commerce-demo"


class Ctx:
    def __init__(self) -> None:
        self.models: dict[str, Any] = {}
        self.agents: tuple[AgentManifest, ...] = (
            AgentManifest.model_validate(
                {
                    "version": 0,
                    "id": "gus",
                    "name": "Gus",
                    "role_card": "Retail customer service.",
                    "badges": ["retail"],
                    "harness": "habitat.dspy_react",
                    "modules": ["triage", "resolve"],
                }
            ),
        )
        self.problems: tuple[Problem, ...] = ()
        self.plan: ServingPlan | None = None
        self.refusal = ""
        self.parse_models = False
        self.concurrent: ConcurrentPlan | None = None
        self.shares: tuple[MemoryShare, ...] = ()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


def route(model: str) -> dict[str, Any]:
    return {"backend": "ollama", "model": model, "temperature": 0, "reasoning_effort": "none"}


def base_models(profile: str, routes: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": 0,
        "backends": {"ollama": {"kind": "ollama", "base_url_env": "OLLAMA_BASE_URL"}},
        "roles": [
            "agent.gus.triage",
            "agent.gus.resolve",
            "customer.retail",
            "judge.tone",
            "judge.completion",
        ],
        "profiles": {profile: routes},
    }


def parsed(ctx: Ctx) -> ModelsManifest:
    return ModelsManifest.model_validate(ctx.models)


@given(
    parsers.parse(
        'a models file whose "{profile}" profile runs the agent on "{agent}" and the customer '
        'and judges on "{other}"'
    )
)
def split_profile(ctx: Ctx, profile: str, agent: str, other: str) -> None:
    ctx.models = base_models(
        profile, {"agent.*": route(agent), "customer.*": route(other), "judge.*": route(other)}
    )


@given(parsers.parse('a models file whose "{profile}" profile runs every role on "{model}"'))
def one_model(ctx: Ctx, profile: str, model: str) -> None:
    ctx.models = base_models(profile, {"*": route(model)})


@given(parsers.parse('the "{backend}" backend runs {slots:d} episodes at once'))
def pacing(ctx: Ctx, backend: str, slots: int) -> None:
    ctx.models["backends"][backend]["pacing"] = {"slots": slots, "ramp_from": slots}


@given(
    parsers.parse("it declares a server with {parallel:d} sequences and {loaded:d} loaded models")
)
def server(ctx: Ctx, parallel: int, loaded: int) -> None:
    ctx.models["backends"]["ollama"]["server"] = {"parallel": parallel, "loaded": loaded}


@given(parsers.parse('an option "{name}" on the model "{model}"'))
def option(ctx: Ctx, name: str, model: str) -> None:
    profile = next(iter(ctx.models["profiles"]))
    ctx.models.setdefault("options", {}).setdefault(profile, {})[name] = route(model)


@given(parsers.parse('a simulator "{name}" on the model "{model}"'))
def simulator(ctx: Ctx, name: str, model: str) -> None:
    profile = next(iter(ctx.models["profiles"]))
    ctx.models.setdefault("simulators", {}).setdefault(profile, {})[name] = route(model)


@given(
    parsers.parse(
        "a vertex_ai backend that declares a server with {parallel:d} sequences and {loaded:d} "
        "loaded models"
    )
)
def hosted_server(ctx: Ctx, parallel: int, loaded: int) -> None:
    ctx.models = {
        "kind": "vertex_ai",
        "project_env": "GOOGLE_CLOUD_PROJECT",
        "region": "eu",
        "server": {"parallel": parallel, "loaded": loaded},
    }


@given("the reference workspace")
def reference(ctx: Ctx) -> None:
    ctx.models = yaml.safe_load((TAU_TOWN / "models.yaml").read_text(encoding="utf-8"))
    ctx.agents = tuple(
        AgentManifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        for path in sorted((TAU_TOWN / "agents").glob("*.yaml"))
    )


@when("the workspace is loaded")
def loaded(ctx: Ctx) -> None:
    ctx.problems = server_problems(parsed(ctx), ctx.agents)


@when("the models file is parsed")
def parse_backend(ctx: Ctx) -> None:
    try:
        if ctx.parse_models:
            ModelsManifest.model_validate(ctx.models)
        else:
            Backend.model_validate(ctx.models)
    except ValidationError as error:
        ctx.refusal = str(error)


@when(parsers.parse('the serving plan of "{profile}" is computed'))
def plan(ctx: Ctx, profile: str) -> None:
    found = serving_plan(parsed(ctx), ctx.agents, profile)
    assert isinstance(found, ServingPlan), found
    ctx.plan = found


@when(parsers.parse('the serving plan of "{profile}" with the option "{name}" is computed'))
def plan_with_option(ctx: Ctx, profile: str, name: str) -> None:
    found = serving_plan(parsed(ctx), ctx.agents, profile, name)
    assert isinstance(found, ServingPlan), found
    ctx.plan = found


@when(parsers.parse('the serving plan of "{profile}" with the simulator "{name}" is computed'))
def plan_with_simulator(ctx: Ctx, profile: str, name: str) -> None:
    found = serving_plan(parsed(ctx), ctx.agents, profile, simulator=name)
    assert isinstance(found, ServingPlan), found
    ctx.plan = found


@then(parsers.re(r'it is refused naming (?P<names>"[^"]+"(?:, "[^"]+")* and "[^"]+")$'))
def refused_names(ctx: Ctx, names: str) -> None:
    assert ctx.problems, "the workspace loaded"
    text = " ".join(p.render() for p in ctx.problems)
    for part in quoted(names):
        assert part in text, text


@then(
    parsers.parse(
        'it is refused naming "{profile}", "{model}", a need of {need:d} and the declared '
        "{declared:d}"
    )
)
def refused(ctx: Ctx, profile: str, model: str, need: int, declared: int) -> None:
    assert ctx.problems, "the workspace loaded"
    text = " ".join(p.render() for p in ctx.problems)
    for part in (profile, model, f"needs {need}", f"declares {declared}"):
        assert part in text, text


@then(parsers.parse('it is refused naming "{field}"'))
def refused_field(ctx: Ctx, field: str) -> None:
    assert field in ctx.refusal, ctx.refusal


@then(parsers.parse('"{model}" needs {need:d} sequences for {roles}'))
def needs(ctx: Ctx, model: str, need: int, roles: str) -> None:
    assert ctx.plan is not None
    found = next((n for n in ctx.plan.needs if n.model == model), None)
    assert found is not None, ctx.plan
    assert found.need == need, found
    assert set(found.roles) == set(quoted(roles)), found


@then(parsers.parse('no sequence is planned on "{model}"'))
def none_on(ctx: Ctx, model: str) -> None:
    assert ctx.plan is not None
    assert all(n.model != model for n in ctx.plan.needs), ctx.plan


@then(
    parsers.parse(
        "the server settings are {parallel:d} parallel sequences and {loaded:d} loaded models"
    )
)
def settings(ctx: Ctx, parallel: int, loaded: int) -> None:
    assert ctx.plan is not None
    (found,) = server_settings(ctx.plan)
    assert (found.parallel, found.loaded) == (parallel, loaded), found


@then("every local profile and option declares server slots that hold its plan")
def reference_holds(ctx: Ctx) -> None:
    models = parsed(ctx)
    assert server_problems(models, ctx.agents) == ()
    local = [
        name
        for name, routes in models.profiles.items()
        if any(models.backends[r.backend].kind == "ollama" for r in routes.values())
    ]
    assert {"local", "local_fast", "local_smoke"} <= set(local)
    for name in local:
        plans = [
            *(
                serving_plan(models, ctx.agents, name, o)
                for o in (None, *models.options.get(name, {}))
            ),
            *(
                serving_plan(models, ctx.agents, name, simulator=m)
                for m in models.simulators.get(name, {})
            ),
        ]
        for found in plans:
            assert isinstance(found, ServingPlan), found
            for setting in server_settings(found):
                backend = models.backends[setting.backend]
                assert backend.server is not None, f"{setting.backend} declares no server"


@given(parsers.parse("two openai_compatible backends whose servers both declare port {port:d}"))
def same_port(ctx: Ctx, port: int) -> None:
    ctx.models = base_models("workstation", {"*": {"backend": "one", "model": "m"}})
    server = {"parallel": 4, "loaded": 1, "weights": "org/model-GGUF:Q4_K_M", "port": port}
    ctx.models["backends"] = {
        name: {"kind": "openai_compatible", "base_url_env": f"{name.upper()}_URL", "server": server}
        for name in ("one", "two")
    }
    ctx.parse_models = True


@given("an ollama backend whose server declares weights")
def ollama_weights(ctx: Ctx) -> None:
    ctx.models = base_models("local", {"*": route("qwen")})
    ctx.models["backends"]["ollama"]["server"] = {
        "parallel": 2, "loaded": 1, "weights": "org/model-GGUF:Q4_K_M",
    }  # fmt: skip
    ctx.parse_models = True


@then(
    parsers.parse(
        'the "{profile}" profile and its options reach only openai_compatible backends that '
        "declare weights and a port"
    )
)
def workstation_backends(ctx: Ctx, profile: str) -> None:
    models = parsed(ctx)
    routes = (*models.profiles[profile].values(), *models.options.get(profile, {}).values())
    for route_ in routes:
        backend = models.backends[route_.backend]
        assert backend.kind == "openai_compatible", route_
        assert backend.server is not None
        assert backend.server.weights, route_.backend
        assert backend.server.port, route_.backend


@then(parsers.parse("its options are {names}"))
def workstation_options(ctx: Ctx, names: str) -> None:
    models = parsed(ctx)
    assert set(models.options["workstation"]) == set(quoted(names))


# Design note 124, amendment: vLLM servers, the concurrent plan and the memory split.

WS = "ws"
VLLM_FIELDS = {
    "weights": "org/model",
    "port": 8091,
    "weights_gib": 9,
    "family": "qwen",
}


def vllm(name: str, port: int, weights_gib: float = 9, family: str = "qwen") -> dict[str, Any]:
    return {
        "kind": "openai_compatible",
        "base_url_env": f"{name.upper()}_BASE_URL",
        "pacing": {"slots": 16, "ramp_from": 4},
        "server": {
            "engine": "vllm", "weights": f"org/{name}", "port": port,
            "weights_gib": weights_gib, "family": family,
        },
    }  # fmt: skip


def ws_route(backend: str, model: str, effort: str | None = "none") -> dict[str, Any]:
    found: dict[str, Any] = {"backend": backend, "model": model, "temperature": 0}
    if effort is not None:
        found["reasoning_effort"] = effort
    return found


def declared(text: str) -> dict[str, Any]:
    """The server fields a scenario's sentence names: `name value` or a bare name."""
    found: dict[str, Any] = {}
    for part in text.replace(" and ", ", ").replace(" but ", ", ").split(", "):
        words = part.split()
        if not words or words[0] == "no":
            continue
        name = words[0]
        if len(words) > 1:
            found[name] = int(words[1])
        elif name == "alone":
            found[name] = True
        else:
            found[name] = VLLM_FIELDS.get(name, "qwen")
    return found


@given(parsers.parse("a vLLM server declaring {fields}"))
def vllm_server(ctx: Ctx, fields: str) -> None:
    ctx.models = {
        "kind": "openai_compatible",
        "base_url_env": "WS_BASE_URL",
        "server": {"engine": "vllm", **declared(fields)},
    }


@given(parsers.parse("a llama server declaring {fields}"))
def llama_server(ctx: Ctx, fields: str) -> None:
    ctx.models = {
        "kind": "openai_compatible",
        "base_url_env": "WS_BASE_URL",
        "server": {"engine": "llama", **declared(fields)},
    }


@given(
    parsers.parse(
        'a models file on vLLM servers: the agent on "{agent}", the customer and judges on '
        '"{customer}", an option "{option}" on "{other}", each paced at {slots:d} slots'
    )
)
def vllm_models(ctx: Ctx, agent: str, customer: str, option: str, other: str, slots: int) -> None:
    ctx.models = base_models(
        WS,
        {
            "agent.*": ws_route(agent, "model-a"),
            "customer.*": ws_route(customer, "model-c"),
            "judge.*": ws_route(customer, "model-c"),
        },
    )
    ctx.models["backends"] = {
        name: vllm(name, port) for name, port in ((agent, 8091), (customer, 8092), (other, 8093))
    }
    for backend in ctx.models["backends"].values():
        backend["pacing"] = {"slots": slots, "ramp_from": 4}
    ctx.models["options"] = {WS: {option: ws_route(other, "model-b")}}
    ctx.parse_models = True


@given(parsers.parse('a simulator "{first}" on "{a}" and a simulator "{second}" on "{b}"'))
def ws_simulators(ctx: Ctx, first: str, a: str, second: str, b: str) -> None:
    model = {"ws_a": "model-a", "ws_b": "model-b", "ws_c": "model-c"}
    ctx.models["simulators"] = {WS: {first: ws_route(a, model[a]), second: ws_route(b, model[b])}}


@given(parsers.parse("the servers' weights are {a:g}, {b:g} and {c:g} GiB"))
def weights(ctx: Ctx, a: float, b: float, c: float) -> None:
    for name, gib in zip(("ws_a", "ws_b", "ws_c"), (a, b, c), strict=True):
        ctx.models["backends"][name]["server"]["weights_gib"] = gib


@given(parsers.parse('"{backend}" runs alone'))
def alone(ctx: Ctx, backend: str) -> None:
    ctx.models["backends"][backend]["server"]["alone"] = True


@given(parsers.parse('an option "{option}" on "{backend}" with another model'))
def other_model(ctx: Ctx, option: str, backend: str) -> None:
    ctx.models["options"][WS][option] = ws_route(backend, "model-a2")


@given(parsers.parse('the option "{option}" with reasoning {effort} and {budget}'))
def option_reasoning(ctx: Ctx, option: str, effort: str, budget: str) -> None:
    found = ctx.models["options"][WS][option]
    found.pop("reasoning_effort", None)
    if effort != "unset":
        found["reasoning_effort"] = effort
    if budget.startswith("a budget of "):
        found["thinking_budget"] = int(budget.removeprefix("a budget of "))


@given(
    parsers.parse(
        'an option "{name}" on the model "{model}" with reasoning {effort} and a budget of '
        "{budget:d}"
    )
)
def option_with_budget(ctx: Ctx, name: str, model: str, effort: str, budget: int) -> None:
    profile = next(iter(ctx.models["profiles"]))
    found = {**route(model), "reasoning_effort": effort, "thinking_budget": budget}
    ctx.models.setdefault("options", {}).setdefault(profile, {})[name] = found
    ctx.parse_models = True


def arms_of(text: str) -> tuple[Arm, ...]:
    if text.startswith("the option "):
        return (Arm(option=quoted(text)[0]),)
    own = (Arm(),)
    rest = text.removeprefix("the profile's own routes")
    return (*own, *(Arm(option=o) for o in quoted(rest))) if "option" in rest else own


def concurrent(ctx: Ctx, text: str) -> ConcurrentPlan | tuple[Problem, ...]:
    members: tuple[str, ...] = ()
    if " with the simulators " in text:
        text, names = text.split(" with the simulators ")
        members = quoted(names)
    text = text.removesuffix(" alone")
    return concurrent_plan(parsed(ctx), ctx.agents, WS, arms_of(text), members)


@when(parsers.parse("the concurrent plan of {text} is computed"))
def compute_concurrent(ctx: Ctx, text: str) -> None:
    found = concurrent(ctx, text)
    ctx.concurrent = found if isinstance(found, ConcurrentPlan) else None
    ctx.problems = () if isinstance(found, ConcurrentPlan) else found


@when(parsers.parse("the memory of the concurrent plan of {text} is split"))
def split(ctx: Ctx, text: str) -> None:
    found = concurrent(ctx, text)
    assert isinstance(found, ConcurrentPlan), found
    ctx.concurrent = found
    split = memory_split(parsed(ctx), found)
    ctx.shares = split.shares if isinstance(split, MemorySplit) else ()
    ctx.problems = () if isinstance(split, MemorySplit) else split


def need_of(ctx: Ctx, backend: str) -> int:
    assert ctx.concurrent is not None, ctx.problems
    return next(n.need for n in ctx.concurrent.needs if n.backend == backend)


@then(parsers.re(r'"(?P<backend>[^"]+)" needs (?P<need>\d+) sequences$'))
def concurrent_need(ctx: Ctx, backend: str, need: str) -> None:
    assert need_of(ctx, backend) == int(need), ctx.concurrent


@then(parsers.parse('"{first}" needs {a:d} sequences and "{second}" {b:d}'))
def concurrent_needs(ctx: Ctx, first: str, a: int, second: str, b: int) -> None:
    assert (need_of(ctx, first), need_of(ctx, second)) == (a, b), ctx.concurrent


@then(parsers.re(r'the plan is refused naming (?P<names>"[^"]+"(?:, "[^"]+")* and "[^"]+")$'))
def plan_refused(ctx: Ctx, names: str) -> None:
    assert ctx.problems, ctx.concurrent
    text = " ".join(p.render() for p in ctx.problems)
    for part in quoted(names):
        assert part in text, text


@then(parsers.parse('the parse is refused naming "{first}" and "{second}"'))
def refused_two(ctx: Ctx, first: str, second: str) -> None:
    text = ctx.refusal
    assert first in text, text
    assert second in text, text


@then(
    parsers.parse(
        '"{backend}" gets {weights:g} GiB of weights, {overhead:g} GiB of overhead and '
        "{need:d} / {total:d} of {cache:g} GiB of cache"
    )
)
def share_of(
    ctx: Ctx, backend: str, weights: float, overhead: float, need: int, total: int, cache: float
) -> None:
    found = next(s for s in ctx.shares if s.backend == backend)
    assert found.weights_gib == weights
    assert found.overhead_gib == overhead
    assert found.share_gib == pytest.approx(weights + overhead + found.cache_gib)
    assert found.cache_gib == pytest.approx(cache * need / total, abs=0.01)


@then(parsers.parse("the shares sum to at most {budget:g} GiB"))
def shares_sum(ctx: Ctx, budget: float) -> None:
    assert ctx.shares
    assert sum(s.share_gib for s in ctx.shares) <= budget + 1e-9


@then("every utilisation is its share / 119.7 rounded down to 0.01")
def utilisation(ctx: Ctx) -> None:
    assert VLLM_TOTAL_GIB == 119.7
    for found in ctx.shares:
        expected = int(found.share_gib / VLLM_TOTAL_GIB * 100) / 100
        assert found.utilisation == expected, found


@then(
    parsers.parse(
        '"{profile}" has the routes, options and simulators of "{other}", each on a vLLM server'
    )
)
def same_routes(ctx: Ctx, profile: str, other: str) -> None:
    models = parsed(ctx)
    ignored = {"backend", "thinking_budget", "max_tokens"}

    # Design note 130 §3 and §8: the workstation's learners, designer and agents reason at low.
    learners = {"reflect.*", "design.*", "agent.*"}

    def shape(table: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {
            name: {
                k: v
                for k, v in route.model_dump().items()
                if k not in ignored and not (name in learners and k == "reasoning_effort")
            }
            for name, route in table.items()
        }

    for tables in (models.profiles, models.options, models.simulators):
        assert shape(tables[profile]) == shape(tables[other])
        for route in tables[profile].values():
            assert models.vllm_backend(route.backend), route


@then(parsers.parse('every "-low" option of "{profile}" bounds its thinking at {budget:d} tokens'))
def low_bounded(ctx: Ctx, profile: str, budget: int) -> None:
    lows = {n: r for n, r in parsed(ctx).options[profile].items() if n.endswith("-low")}
    assert lows
    assert {r.thinking_budget for r in lows.values()} == {budget}


@then(
    parsers.parse(
        'every plan of "{profile}" holds, and its whole profile\'s servers fit the budget together'
    )
)
def profile_fits(ctx: Ctx, profile: str) -> None:
    from habitat_core.serving import profile_arms

    models = parsed(ctx)
    assert server_problems(models, ctx.agents) == ()
    arms, members = profile_arms(models, profile)
    found = concurrent_plan(models, ctx.agents, profile, arms, members)
    assert isinstance(found, ConcurrentPlan), found
    split = memory_split(models, found)
    assert isinstance(split, MemorySplit), split
    assert {s.backend for s in split.shares} == {"ws_q4b", "ws_e4b", "ws_q2b", "ws_e2b"}
