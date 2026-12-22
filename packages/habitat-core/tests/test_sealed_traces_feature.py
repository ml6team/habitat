"""Step definitions for features/sealed_traces.feature (design note 067)."""

import hashlib
import json
import subprocess
import time
import uuid
from collections.abc import Iterator

import httpx
import pytest
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pydantic import JsonValue
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import ModelEndpoint
from habitat_core.gateway import (
    PAYLOAD_ATTRIBUTES,
    BackendEndpoint,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
    render,
)
from habitat_core.traces import (
    SEALED_ATTRIBUTE,
    SEALED_HEADER,
    is_sealed,
    sealed_endpoint,
)

from .workspaces import reference_tool_lock, reference_workspace

scenarios("sealed_traces.feature")

ENDPOINTS = {"ollama": BackendEndpoint(base_url="http://host.docker.internal:11434/v1")}
TARGETS = GatewayTargets(env_url="http://env:8080", collector="otel-collector:4317")


class Ctx:
    def __init__(self) -> None:
        self.endpoint: ModelEndpoint | None = None
        self.rendered: dict[str, JsonValue] = {}


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def endpoint(ctx: Ctx) -> ModelEndpoint:
    assert ctx.endpoint is not None
    return ctx.endpoint


def headers(found: ModelEndpoint) -> dict[str, JsonValue]:
    extra = found.params.get("extra_headers")
    return dict(extra) if isinstance(extra, dict) else {}


@given(
    parsers.parse(
        'a model endpoint that sends the header "{name}: {value}" and a temperature of {t:d}'
    )
)
def plain_endpoint(ctx: Ctx, name: str, value: str, t: int) -> None:
    ctx.endpoint = ModelEndpoint(
        role="agent.ava.resolve",
        model="openai/agent.ava.resolve",
        base_url="http://agentgateway:4000/v1",
        params={"temperature": t, "extra_headers": {name: value}},
        governed=True,
    )


@when("the sealed mark is added to it twice")
def marked_twice(ctx: Ctx) -> None:
    ctx.endpoint = sealed_endpoint(sealed_endpoint(endpoint(ctx)))


@then(parsers.parse('it sends the sealed header and "{name}: {value}"'))
def sends_both(ctx: Ctx, name: str, value: str) -> None:
    assert headers(endpoint(ctx)) == {name: value, SEALED_HEADER: "true"}
    assert is_sealed(endpoint(ctx))


@then(parsers.parse("its temperature is still {t:d}"))
def temperature_kept(ctx: Ctx, t: int) -> None:
    assert endpoint(ctx).params["temperature"] == t


@then("it is not marked sealed")
def not_marked(ctx: Ctx) -> None:
    assert not is_sealed(endpoint(ctx))
    assert SEALED_HEADER not in headers(endpoint(ctx))


@when("the gateway configuration is rendered for the reference workspace")
def rendered(ctx: Ctx) -> None:
    workspace = reference_workspace()
    keys = {
        name: f"hab-test-{hashlib.sha256(name.encode()).hexdigest()[:24]}"
        for name in key_names(workspace)
    }
    found = plan(
        workspace, profile="local", run="commerce-demo", expires_at="2026-10-09T00:00:00Z",
        keys=keys, endpoints=ENDPOINTS, targets=TARGETS, tools=reference_tool_lock(),
    )  # fmt: skip
    assert isinstance(found, GatewayPlan), found
    ctx.rendered = json.loads(render(found))


def tracing(ctx: Ctx) -> dict[str, JsonValue]:
    policies = ctx.rendered["frontendPolicies"]
    assert isinstance(policies, dict)
    found = policies["tracing"]
    assert isinstance(found, dict)
    attributes = found["attributes"]
    assert isinstance(attributes, dict)
    return attributes


@then(parsers.parse('its tracing records "{attribute}" from the request\'s "{header}" header'))
def records_mark(ctx: Ctx, attribute: str, header: str) -> None:
    assert (attribute, header) == (SEALED_ATTRIBUTE, SEALED_HEADER)
    assert tracing(ctx)[attribute] == f'request.headers["{header}"]'


@then("its tracing still records every payload attribute the grader replays from")
def payloads_kept(ctx: Ctx) -> None:
    found = tracing(ctx)
    assert all(found[name] == expression for name, expression in PAYLOAD_ATTRIBUTES)


@hypothesis_given(
    params=st.dictionaries(
        st.sampled_from(("temperature", "max_tokens", "reasoning_effort")),
        st.integers(min_value=0, max_value=4),
    ),
    own=st.dictionaries(st.sampled_from(("x-a", "x-b")), st.sampled_from(("1", "2"))),
)
def test_b067_marking_is_idempotent_and_keeps_every_other_parameter(
    params: dict[str, int], own: dict[str, str]
) -> None:
    """Law: marking twice equals marking once, keeps every other parameter and header, and
    always sends the sealed header."""
    found = ModelEndpoint(
        role="customer.retail",
        model="openai/customer.retail",
        base_url="http://agentgateway:4000/v1",
        params={**params, **({"extra_headers": dict(own)} if own else {})},
        governed=True,
    )
    once = sealed_endpoint(found)
    assert sealed_endpoint(once) == once
    assert {k: v for k, v in once.params.items() if k != "extra_headers"} == params
    assert once.params["extra_headers"] == {**own, SEALED_HEADER: "true"}
    assert is_sealed(once)
    assert not is_sealed(found)


# --- B067.4 live: the pinned gateway and a collector that prints spans (docker) --------------

AGENTGATEWAY_IMAGE = (
    "cr.agentgateway.dev/agentgateway:v1.5.0"
    "@sha256:bf2f339ef326d32def2aaeb44b1b4549801293c19b89e764a4228667d97d9896"
)
COLLECTOR_IMAGE = "otel/opentelemetry-collector-contrib:0.162.0"
PRINTING = (
    "--config=yaml:receivers::otlp::protocols::grpc::endpoint: 0.0.0.0:4317",
    "--config=yaml:exporters::debug::verbosity: detailed",
    "--config=yaml:service::pipelines::traces::receivers: [otlp]",
    "--config=yaml:service::pipelines::traces::exporters: [debug]",
)


def _docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=False)


class Live:
    def __init__(self, gateway: str, collector: str, keys: dict[str, str]) -> None:
        self.gateway = gateway
        self.collector = collector
        self.keys = keys
        self.spans: list[str] = []


@given(
    "the pinned gateway on the rendered configuration, tracing to a collector that prints spans",
    target_fixture="live",
)
def live_gateway(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Live]:
    for image in (AGENTGATEWAY_IMAGE, COLLECTOR_IMAGE):
        if _docker("image", "inspect", image).returncode != 0:
            pytest.skip(f"{image} is not pulled")
    workspace = reference_workspace()
    keys = {
        name: f"hab-test-{hashlib.sha256(name.encode()).hexdigest()[:24]}"
        for name in key_names(workspace)
    }
    # Keys that outlive the test; a backend nobody can reach, so no model is ever called.
    found = plan(
        workspace, profile="local", run="commerce-demo", expires_at="2099-01-01T00:00:00Z",
        keys=keys,
        endpoints={"ollama": BackendEndpoint(base_url="http://unreachable.invalid:11434/v1")},
        targets=GatewayTargets(
            env_url="http://env:8080", collector="spans:4317", environment="commerce-demo"
        ),
        tools=reference_tool_lock(),
    )  # fmt: skip
    assert isinstance(found, GatewayPlan), found
    config = tmp_path_factory.mktemp("gateway") / "config.yaml"
    config.write_text(render(found))
    suffix = uuid.uuid4().hex[:8]
    network = f"habitat-m1fix-gateway-{suffix}"
    gateway, collector = f"{network}-gw", f"{network}-spans"
    assert _docker("network", "create", network).returncode == 0
    try:
        started = _docker(
            "run", "-d", "--name", collector, "--network", network, "--network-alias", "spans",
            COLLECTOR_IMAGE, *PRINTING,
        )  # fmt: skip
        assert started.returncode == 0, started.stderr
        created = _docker(
            "create", "--name", gateway, "--network", network,
            "--tmpfs", "/data:uid=65532,gid=65532", "-p", "127.0.0.1::4000",
            AGENTGATEWAY_IMAGE, "-f", "/config.yaml",
        )  # fmt: skip
        assert created.returncode == 0, created.stderr
        # docker cp rather than a bind mount: the Docker VM may not share the host's temp folder.
        assert _docker("cp", str(config), f"{gateway}:/config.yaml").returncode == 0
        assert _docker("start", gateway).returncode == 0
        yield Live(gateway, collector, keys)
    finally:
        _docker("rm", "-f", gateway, collector)
        _docker("network", "rm", network)


def _call(live: Live, port: int, role: str, headers: dict[str, str]) -> None:
    body = {"model": role, "messages": [{"role": "user", "content": "hello"}]}
    url = f"http://127.0.0.1:{port}/v1/chat/completions"
    for _ in range(40):
        try:
            response = httpx.post(
                url,
                json=body,
                headers={"authorization": f"Bearer {live.keys[role]}", **headers},
                timeout=5,
            )
        except httpx.HTTPError:
            time.sleep(0.25)
            continue
        assert response.status_code != 401, response.text
        return
    raise AssertionError("the gateway never answered")


@when(parsers.parse('"{marked}" calls it with the sealed header and "{plain}" calls it without'))
def calls(live: Live, marked: str, plain: str) -> None:
    mapped = _docker("port", live.gateway, "4000/tcp").stdout.strip().splitlines()[0]
    port = int(mapped.rsplit(":", 1)[-1])
    _call(live, port, marked, {SEALED_HEADER: "true"})
    _call(live, port, plain, {})
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        logs = _docker("logs", live.collector)
        live.spans = (logs.stdout + logs.stderr).split("Span #")[1:]
        roles = [s for s in live.spans if "habitat.role" in s]
        if len(roles) >= 2:
            return
        time.sleep(1)
    raise AssertionError(f"the gateway's spans never arrived: {live.spans}")


def _span_of(live: Live, role: str) -> str:
    found = [s for s in live.spans if f"habitat.role: Str({role})" in s]
    assert len(found) == 1, found
    return found[0]


@then(parsers.parse('the span of "{role}"\'s call carries "{attribute}" set to "{value}"'))
def carries(live: Live, role: str, attribute: str, value: str) -> None:
    assert f"{attribute}: Str({value})" in _span_of(live, role)


@then(parsers.parse('the span of "{role}"\'s call carries no "{attribute}"'))
def carries_none(live: Live, role: str, attribute: str) -> None:
    assert f"{attribute}:" not in _span_of(live, role)
