"""Step definitions for features/model_options.feature (design note 099). Offline: the
reference workspace's options, and fake services whose rollout records usage under each
module's endpoint role, as the real rollout does."""

import dataclasses
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import EpisodeSummary, Usage
from habitat_core.events import EpisodeCompleted, EpisodeStarted
from habitat_core.gateway import key_names
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    ProposedContext,
    ProposedHarness,
)
from habitat_core.problems import Problem
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.core.endpoints import KEYLESS, endpoint
from habitat_control.shell.gate import sealed_request
from habitat_control.shell.improve import improve_context, improve_harness
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    agent_models,
    manifest,
    run_episode,
)

from .fake_services import DEFAULTS, HARNESS, REGISTRY, FakeServices, copy_reference, settings_for

scenarios("model_options.feature")

RUN = "commerce-demo"
GATEWAY = "http://agentgateway:4000"
STUB_URL = "http://stub:8080/v1"
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
# The resolve module's tokens in every episode: priced at gemini-3.5-flash-lite on the
# profile's own stub route, 0.002299 dollars, and at gemini-3.5-flash on `flash-low`.
RESOLVE = (10_000, 8_000, 500)


@dataclass
class OptionFakes:
    """Phase 2's fakes, with the rollout's usage recorded under the resolve module's endpoint
    role (`<role>@<option>` on an option), as the real rollout records it (note 099)."""

    inner: FakeServices = field(default_factory=FakeServices)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        answer = self.inner.handle(request)
        if request.url.path != "/episodes":
            return answer
        body: dict[str, Any] = json.loads(request.content)
        role = body["models"]["resolve"]["role"]
        total, cached, output = RESOLVE
        usage = Usage(
            role=role, calls=2, input_tokens=total, cached_input_tokens=cached,
            output_tokens=output,
        )  # fmt: skip
        found = EpisodeSummary.model_validate(answer.json()).model_copy(update={"usage": (usage,)})
        return httpx.Response(200, json=found.model_dump(mode="json"))


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = OptionFakes()
        self.base = settings_for(self.root, self.data)
        self.current: Settings = self.base
        self.found: ModelEndpoint | Problem | None = None
        self.refusal = ""
        self.bodies: dict[str, dict[str, Any]] = {}
        self.output = ""
        self.round_id = ""

    def settings(self, profile: str, transport: str = "direct") -> Settings:
        environ = {"FAKE_LLM_BASE_URL": STUB_URL} if profile == "stub" else {}
        workspace = self.base.workspace
        keys = {name: f"key-{name}" for name in key_names(workspace)}
        if transport == "gateway":
            return dataclasses.replace(
                self.base, profile=profile, transport="gateway", gateway_url=GATEWAY,
                gateway_mcp_url="http://agentgateway:3000/mcp", keys=keys, environ=environ,
            )  # fmt: skip
        return dataclasses.replace(self.base, profile=profile, environ=environ)

    def log(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


# --- B099.4: endpoints -------------------------------------------------------------------------


@given(parsers.parse('the "{profile}" profile through the gateway'))
def through_gateway(ctx: Ctx, profile: str) -> None:
    ctx.current = ctx.settings(profile, "gateway")


@given(parsers.parse('the "{profile}" profile, directly'))
def directly(ctx: Ctx, profile: str) -> None:
    ctx.current = ctx.settings(profile)


def resolve_endpoint(ctx: Ctx, role: str, option: str | None) -> None:
    settings = ctx.current
    ctx.found = endpoint(
        settings.workspace, profile=settings.profile, role=role, transport=settings.transport,
        gateway_url=settings.gateway_url, keys=settings.keys, environ=settings.environ,
        option=option,
    )  # fmt: skip
    if isinstance(ctx.found, Problem):
        ctx.refusal = ctx.found.render()


@when(parsers.parse('the endpoint of "{role}" is resolved on the option "{option}"'))
def resolved_on(ctx: Ctx, role: str, option: str) -> None:
    resolve_endpoint(ctx, role, option)


@when(parsers.parse('the endpoint of "{role}" is resolved without an option'))
def resolved_without(ctx: Ctx, role: str) -> None:
    resolve_endpoint(ctx, role, None)


def resolved(ctx: Ctx) -> ModelEndpoint:
    assert isinstance(ctx.found, ModelEndpoint), ctx.found
    return ctx.found


@then(parsers.parse('it names the model "{model}" at the gateway with the key of "{role}"'))
def at_gateway(ctx: Ctx, model: str, role: str) -> None:
    found = resolved(ctx)
    assert found.model == model
    assert found.base_url == f"{GATEWAY}/v1"
    # Note 099: the role's own key; no key is made for an option.
    assert found.api_key == ctx.current.keys[role]
    assert found.governed


@then(parsers.parse('it names the model "{model}" at the stub\'s URL without a gateway key'))
def at_stub(ctx: Ctx, model: str) -> None:
    found = resolved(ctx)
    assert found.model == model
    assert found.base_url == STUB_URL
    assert found.api_key == KEYLESS
    assert not found.governed


@then(parsers.parse('it sends reasoning effort "{effort}"'))
def sends_effort(ctx: Ctx, effort: str) -> None:
    params = resolved(ctx).params
    assert params["reasoning_effort"] == effort
    assert params["allowed_openai_params"] == ["reasoning_effort"]


@given(
    parsers.parse(
        'the "{profile}" profile\'s option "{option}" on a vLLM server with a thinking budget '
        "of {budget:d}, {transport}"
    )
)
def vllm_option(ctx: Ctx, profile: str, option: str, budget: int, transport: str) -> None:
    path = ctx.root / "models.yaml"
    models = yaml.safe_load(path.read_text())
    models["backends"]["ws_test"] = {
        "kind": "openai_compatible", "base_url_env": "FAKE_LLM_BASE_URL",
        "server": {
            "engine": "vllm", "weights": "org/model", "port": 8099, "weights_gib": 9,
            "family": "qwen",
        },
    }  # fmt: skip
    models["options"][profile][option] = {
        **models["options"][profile][option], "backend": "ws_test", "thinking_budget": budget,
    }  # fmt: skip
    path.write_text(yaml.safe_dump(models, sort_keys=False))
    ctx.base = settings_for(ctx.root, ctx.data)
    ctx.current = ctx.settings(profile, "gateway" if "gateway" in transport else "direct")


@then(parsers.parse('it sends "{field}" {value:d} in the request body'))
def sends_body(ctx: Ctx, field: str, value: int) -> None:
    assert resolved(ctx).params["extra_body"] == {field: value}


@then("it sends no thinking budget")
def no_budget(ctx: Ctx) -> None:
    assert "extra_body" not in resolved(ctx).params


@then(parsers.parse('its role is "{role}"'))
def role_is(ctx: Ctx, role: str) -> None:
    assert resolved(ctx).role == role


@then(parsers.parse('it is refused naming "{named}"'))
def refused(ctx: Ctx, named: str) -> None:
    assert not isinstance(ctx.found, ModelEndpoint), ctx.found
    assert named in ctx.refusal, ctx.refusal


# --- B099.6: episodes --------------------------------------------------------------------------


@given("fake services whose rollout records usage under each module's role")
def option_fakes(ctx: Ctx) -> None:
    assert ctx.fakes.inner.rollouts == []


def episode(ctx: Ctx, profile: str, option: str | None) -> None:
    run_episode(
        ctx.settings(profile), REGISTRY, department="retail", task_id="1", agent="ava", seed=0,
        run_id=RUN, client=ctx.fakes.client, model_option=option,
    )  # fmt: skip


@when(parsers.parse('an episode runs on the "{profile}" profile with the option "{option}"'))
def runs_on_option(ctx: Ctx, profile: str, option: str) -> None:
    episode(ctx, profile, option)


@when(parsers.parse('an episode runs on the "{profile}" profile'))
def runs_plain(ctx: Ctx, profile: str) -> None:
    episode(ctx, profile, None)


@when(parsers.parse('an episode on the "{profile}" profile is asked for on the option "{option}"'))
def asked_for(ctx: Ctx, profile: str, option: str) -> None:
    with pytest.raises(EpisodeError) as raised:
        episode(ctx, profile, option)
    ctx.refusal = str(raised.value)


@then("no session was opened")
def no_session(ctx: Ctx) -> None:
    assert ctx.fakes.inner.sessions == {}
    assert ctx.fakes.inner.rollouts == []


def sent_modules(ctx: Ctx, agent: str, model: str, suffix: str) -> None:
    modules = manifest(ctx.base, agent).modules
    assert ctx.fakes.inner.rollouts, "no episode reached the rollout"
    for body in ctx.fakes.inner.rollouts:
        models = body["models"]
        assert sorted(models) == sorted(modules)
        for module in modules:
            assert models[module]["model"] == model, models[module]
            assert models[module]["role"] == f"agent.{agent}.{module}{suffix}"


@then(
    parsers.parse(
        'the rollout was sent every module of "{agent}" on "{model}" as its role "@{option}"'
    )
)
def sent_on_option(ctx: Ctx, agent: str, model: str, option: str) -> None:
    sent_modules(ctx, agent, model, f"@{option}")


@then(parsers.parse('the rollout was sent every module of "{agent}" on "{model}" as its own role'))
def sent_plain(ctx: Ctx, agent: str, model: str) -> None:
    sent_modules(ctx, agent, model, "")


def starts(ctx: Ctx) -> list[EpisodeStarted]:
    return [e.payload for e in ctx.log().log if isinstance(e.payload, EpisodeStarted)]


@then(parsers.parse('its start names the option "{option}" and the profile "{profile}"'))
def start_names(ctx: Ctx, option: str, profile: str) -> None:
    (started,) = starts(ctx)
    assert (started.model_option, started.profile) == (option, profile)


@then("its start names no option")
def start_names_none(ctx: Ctx) -> None:
    (started,) = starts(ctx)
    assert started.model_option is None
    assert "model_option" not in started.model_dump(mode="json")


@then(parsers.parse("its completion carries a cost of {dollars:g} dollars"))
def completion_cost(ctx: Ctx, dollars: float) -> None:
    (completed,) = [e.payload for e in ctx.log().log if isinstance(e.payload, EpisodeCompleted)]
    assert completed.cost_usd == pytest.approx(dollars, abs=1e-9)


def one_episode(jobs_url: str, token: str, body: dict[str, Any]) -> None:
    with httpx.Client(base_url=jobs_url, timeout=30) as http:
        response = http.post(
            "/jobs/episodes", json=body, headers={"authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200, response.text


def context_learner(request: ContextRequest, token: str) -> ContextResult:
    """Asks for one validation episode on the active context and proposes nothing new."""
    one_episode(
        request.jobs_url, token,
        {"department": "retail", "task_id": "7", "context": request.active.model_dump(mode="json")},
    )  # fmt: skip
    seed = ProposedContext(instructions=dict(request.active.instructions), parents=())
    return ContextResult(candidates=(seed,), best=0, episodes=1)


def harness_learner(request: HarnessRequest, token: str) -> HarnessResult:
    """Asks for one validation episode on the active profile and proposes nothing new."""
    one_episode(
        request.jobs_url, token,
        {"department": "retail", "task_id": "7", "profile": request.active.model_dump(mode="json")},
    )  # fmt: skip
    seed = ProposedHarness(settings=request.active.settings, parents=())
    return HarnessResult(candidates=(seed,), best=0, episodes=1)


@when(
    parsers.parse(
        'a {kind} round runs for "{agent}" on the "{profile}" profile with the option "{option}"'
    )
)
def round_on_option(ctx: Ctx, kind: str, agent: str, profile: str, option: str) -> None:
    settings = ctx.settings(profile)
    ctx.round_id = f"{kind}-on-{option}"
    if kind == "context":
        improve_context(
            settings, REGISTRY, agent=agent, run_id=RUN, learner=context_learner, budget=12,
            round_id=ctx.round_id, client=ctx.fakes.client, model_option=option,
        )  # fmt: skip
    else:
        improve_harness(
            settings, REGISTRY, agent=agent, run_id=RUN, learner=harness_learner, budget=12,
            round_id=ctx.round_id, client=ctx.fakes.client, model_option=option,
        )  # fmt: skip


@then(parsers.parse('every episode the learner asked for names the option "{option}"'))
def round_episodes(ctx: Ctx, option: str) -> None:
    found = [s for s in starts(ctx) if s.round == ctx.round_id]
    assert len(found) == 1
    assert all(s.model_option == option for s in found)


# --- The grader's per-arm models (note 040) -----------------------------------------------------


@when(
    parsers.parse(
        'a sealed request is built with the candidate on the option "{option}" and the '
        "incumbent on the profile's routes"
    )
)
def sealed_on_option(ctx: Ctx, option: str) -> None:
    settings = ctx.current
    owner = manifest(settings, "ava")
    candidate = agent_models(settings, owner.id, owner.modules, option=option)
    incumbent = agent_models(settings, owner.id, owner.modules)
    ctx.bodies["arms"] = sealed_request(
        settings, REGISTRY, owner, SEED, SEED, "measure",
        candidate_models=candidate, incumbent_models=incumbent,
    )  # fmt: skip
    ctx.bodies["plain"] = sealed_request(settings, REGISTRY, owner, SEED, SEED, "measure")


def arm_roles(ctx: Ctx, arm: str) -> list[str]:
    arms: dict[str, Any] = ctx.bodies["arms"]["arms"]
    models: dict[str, Any] = arms[arm]["models"]
    for module, found in models.items():
        assert found["model"] == f"openai/{found['role']}", (module, found)
        assert found["api_key"] == f"key-agent.ava.{module}"
    return sorted(m["role"] for m in models.values())


@then(parsers.parse('the candidate arm\'s models are on "{first}" and "{second}"'))
def candidate_arm(ctx: Ctx, first: str, second: str) -> None:
    assert arm_roles(ctx, "candidate") == sorted([first, second])


@then(parsers.parse('the incumbent arm\'s models are on "{first}" and "{second}"'))
def incumbent_arm(ctx: Ctx, first: str, second: str) -> None:
    assert arm_roles(ctx, "incumbent") == sorted([first, second])


@then("a sealed request built without arm models carries none, as before")
def plain_request(ctx: Ctx) -> None:
    plain: dict[str, Any] = ctx.bodies["plain"]
    arms: dict[str, Any] = plain["arms"]
    assert all("models" not in arm for arm in arms.values())
    shared = ctx.bodies["arms"]["models"]
    assert plain["models"] == shared
    assert sorted(m["role"] for m in shared.values()) == ["agent.ava.resolve", "agent.ava.triage"]


# --- B099.5: `habitat prices` ------------------------------------------------------------------


@when(parsers.parse('"habitat prices" runs for the "{profile}" profile'))
def prices(ctx: Ctx, profile: str) -> None:
    result = CliRunner().invoke(
        app,
        ["prices", "--workspace", str(ctx.root), "--profile", profile],
        env={**os.environ, "HABITAT_DATA_DIR": str(ctx.data)},
    )
    assert result.exit_code == 0, result.output
    ctx.output = result.output


@then(parsers.parse('it lists the option "{option}" with "{model}" at {a}, {b} and {c}'))
def lists_option(ctx: Ctx, option: str, model: str, a: str, b: str, c: str) -> None:
    (line,) = [line for line in ctx.output.splitlines() if line.split()[:1] == [option]]
    assert model in line
    assert line.endswith(f"{a} / {b} / {c}")


@then(parsers.parse('it lists "{role}" with "{model}" at {a}, {b} and {c}'))
def lists_role(ctx: Ctx, role: str, model: str, a: str, b: str, c: str) -> None:
    (line,) = [line for line in ctx.output.splitlines() if line.split()[:1] == [role]]
    assert model in line
    assert line.endswith(f"{a} / {b} / {c}")
    # The option rows name each option once, not once per role.
    assert "agent.ava.resolve@" not in ctx.output
