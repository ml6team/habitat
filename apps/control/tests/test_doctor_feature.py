"""Step definitions for features/doctor.feature (design note 004)."""

import json
import socket
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.core.doctor import (
    DockerInfo,
    Failed,
    Needs,
    OllamaInfo,
    Probes,
    Report,
    ServerInfo,
    ServerNeed,
    assess,
    needs_from_workspace,
    render_table,
)
from habitat_control.shell.probes import collect, env_names, gateway_ready_url, probe_server

from .probes import healthy

SECRETS = {"OPENAI_API_KEY": "sk-test-0123456789abcdefghij", "MY_TOKEN": "tok-very-secret-value"}

scenarios("doctor.feature")


class Ctx:
    def __init__(self) -> None:
        self.probes: Probes = healthy()
        self.needs = Needs(profiles=None, ollama_models={})
        self.report: Report | None = None
        self.outputs: list[str] = []
        self.elapsed = 0.0
        self.workspace: Any = None
        self.probed: ServerInfo | Failed | None = None
        self.server_url = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def report(ctx: Ctx) -> Report:
    assert ctx.report is not None
    return ctx.report


def check(ctx: Ctx, name: str):  # type: ignore[no-untyped-def]
    return next(c for c in report(ctx).checks if c.name == name)


def profile(ctx: Ctx, name: str):  # type: ignore[no-untyped-def]
    return next(p for p in report(ctx).profiles if p.name == name)


@given("every probe succeeds")
def every_probe(ctx: Ctx) -> None:
    ctx.probes = healthy()


@given("OPENAI_API_KEY is set in the orchestrator's environment")
def openai_key(ctx: Ctx) -> None:
    ctx.probes = ctx.probes.model_copy(
        update={"env_names": (*ctx.probes.env_names, "OPENAI_API_KEY")}
    )


@given("the environment holds secret-looking values")
def secret_env(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    import os

    ctx.probes = ctx.probes.model_copy(update={"env_names": env_names(os.environ)})


@given("the Docker engine has no runsc runtime")
def no_runsc(ctx: Ctx) -> None:
    ctx.probes = ctx.probes.model_copy(update={"docker": DockerInfo(runtimes=("runc",))})


@given("Ollama is unreachable")
def no_ollama(ctx: Ctx) -> None:
    ctx.probes = ctx.probes.model_copy(update={"ollama": Failed(reason="unreachable")})


@given(parsers.parse('Ollama lacks the model "{model}"'))
def missing_model(ctx: Ctx, model: str) -> None:
    ctx.probes = ctx.probes.model_copy(update={"ollama": OllamaInfo(models=("qwen3:0.6b",))})
    ctx.needs = Needs(profiles=("local", "test"), ollama_models={"local": (model,)})


@given("the gateway does not answer", target_fixture="silent_gateway")
def silent_gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)  # accepts connections in the backlog, never answers
    url = f"http://127.0.0.1:{listener.getsockname()[1]}/healthz/ready"
    monkeypatch.setenv("HABITAT_GATEWAY_READY_URL", url)
    yield url
    listener.close()


@given("the workstation profile's server does not answer")
def workstation_silent(ctx: Ctx) -> None:
    need = ServerNeed(backend="llama_agent", url="http://localhost:8081/v1", models=("m",))
    ctx.needs = ctx.needs.model_copy(update={"servers": {"workstation": (need,)}})
    ctx.probes = ctx.probes.model_copy(
        update={"servers": {"llama_agent": Failed(reason="unreachable")}}
    )


@given("a .env file sits in the repository")
def stray_dotenv(ctx: Ctx) -> None:
    ctx.probes = ctx.probes.model_copy(update={"dotenv_files": (".env",)})


@when("the doctor runs")
def run(ctx: Ctx) -> None:
    ctx.report = assess(ctx.probes, ctx.needs)


@when("the doctor runs against the real probes")
def run_real(ctx: Ctx, silent_gateway: str, tmp_path: Path) -> None:
    import os

    started = time.monotonic()
    probes = collect(os.environ, cwd=tmp_path, data_dir=tmp_path, timeout=2.0)
    ctx.report = assess(probes, ctx.needs)
    ctx.elapsed = time.monotonic() - started


@when("the doctor runs in table form and in JSON form")
def run_both(ctx: Ctx) -> None:
    ctx.report = assess(ctx.probes, ctx.needs)
    ctx.outputs = [render_table(ctx.report), ctx.report.model_dump_json()]


@when("the doctor runs in JSON form")
def run_json(ctx: Ctx) -> None:
    ctx.report = assess(ctx.probes, ctx.needs)
    ctx.outputs = [ctx.report.model_dump_json()]


@then(parsers.parse('the "keys only in the gateway" check fails and names {name}'))
def keys_check(ctx: Ctx, name: str) -> None:
    keys = check(ctx, "keys only in the gateway")
    assert keys.status == "fail"
    assert name in keys.reason


@then(parsers.parse("the exit code is {code:d}"))
def exit_code(ctx: Ctx, code: int) -> None:
    assert report(ctx).exit_code == code


@then("neither output contains any environment variable value")
def no_values(ctx: Ctx) -> None:
    assert ctx.outputs
    for output in ctx.outputs:
        assert not any(value in output for value in SECRETS.values())


@then("the sandbox check warns that untrusted code would run under runc")
def sandbox_warns(ctx: Ctx) -> None:
    sandbox = check(ctx, "sandbox")
    assert sandbox.status == "warn"
    assert "runc" in sandbox.reason


@then(parsers.parse('the reported sandbox backend is "{backend}"'))
def sandbox_backend(ctx: Ctx, backend: str) -> None:
    assert report(ctx).sandbox == backend


@then("the local profile is not runnable because Ollama is unreachable")
def local_blocked(ctx: Ctx) -> None:
    local = profile(ctx, "local")
    assert not local.runnable
    assert any("Ollama" in r for r in local.reasons)


@then("the replay profile is runnable")
def replay_ok(ctx: Ctx) -> None:
    assert profile(ctx, "replay").runnable


@then(parsers.parse('the local profile is not runnable and the reason names "{model}"'))
def model_named(ctx: Ctx, model: str) -> None:
    local = profile(ctx, "local")
    assert not local.runnable
    assert any(model in r for r in local.reasons)


@then("the gateway check warns with a timeout reason")
def gateway_timeout(ctx: Ctx) -> None:
    gateway = check(ctx, "gateway")
    assert gateway.status == "warn"
    assert "timeout" in gateway.reason


@then("the local, fast and cloud profiles are not runnable")
def gateway_profiles(ctx: Ctx) -> None:
    assert not any(profile(ctx, name).runnable for name in ("local", "fast", "cloud"))


@then("the doctor finishes within ten seconds")
def fast_enough(ctx: Ctx) -> None:
    assert ctx.elapsed < 10


@then("the profiles replay, test, local, fast and cloud are runnable")
def all_runnable(ctx: Ctx) -> None:
    assert all(profile(ctx, n).runnable for n in ("replay", "test", "local", "fast", "cloud"))


@then("the workstation profile is not runnable")
def no_workstation(ctx: Ctx) -> None:
    assert not profile(ctx, "workstation").runnable


@then("the output parses as JSON with checks, sandbox and profiles")
def parses(ctx: Ctx) -> None:
    data = json.loads(ctx.outputs[0])
    assert {"checks", "sandbox", "profiles"} <= set(data)


@then("a check warns that tau2 would load the .env file")
def dotenv_warns(ctx: Ctx) -> None:
    dotenv = check(ctx, "no .env in the repository")
    assert dotenv.status == "warn"
    assert "tau2" in dotenv.reason


# --- Design note 124 §5: every profile on Ollama ----------------------------------------------


@given(parsers.parse('the workspace\'s "{profile}" profile reaches it only through an option'))
def through_option(ctx: Ctx, profile: str) -> None:
    ctx.probes = ctx.probes.model_copy(
        update={"ollama": OllamaInfo(models=("qwen3.5:4b-16k", "gemma4:e4b-16k"))}
    )
    ctx.needs = Needs(
        profiles=("local", profile),
        ollama_models={
            "local": ("gemma4:e4b-16k", "qwen3.5:4b-16k"),
            profile: ("gemma4:e4b-16k", "qwen3.5:2b-16k", "qwen3.5:4b-16k"),
        },
    )


@given("the reference workspace's needs")
def reference_needs(ctx: Ctx) -> None:
    from habitat_sdk.workspace import load_workspace

    from habitat_control.core.doctor import needs_from_workspace

    root = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
    found = load_workspace(root)
    assert not isinstance(found, tuple), found
    ctx.needs = needs_from_workspace(found)
    models = tuple(m for ms in ctx.needs.ollama_models.values() for m in ms)
    ctx.probes = ctx.probes.model_copy(update={"ollama": OllamaInfo(models=models)})


@then(parsers.parse('the "{profile}" profile is not runnable and the reason names "{text}"'))
def named_not_runnable(ctx: Ctx, profile: str, text: str) -> None:
    found = next(p for p in report(ctx).profiles if p.name == profile)
    assert not found.runnable
    assert any(text in reason for reason in found.reasons), found.reasons


@then(parsers.parse('the "{profile}" profile is runnable'))
def named_runnable(ctx: Ctx, profile: str) -> None:
    found = next(p for p in report(ctx).profiles if p.name == profile)
    assert found.runnable, found.reasons


@then(parsers.parse('the profiles "{a}", "{b}" and "{c}" are each in the report'))
def each_in_report(ctx: Ctx, a: str, b: str, c: str) -> None:
    names = {p.name for p in report(ctx).profiles}
    assert {a, b, c} <= names, names
    assert all(p.runnable for p in report(ctx).profiles if p.name in (a, b, c))


@given(parsers.parse('the reference workspace with a "{profile}" simulator on "{model}"'))
def with_simulator(ctx: Ctx, profile: str, model: str) -> None:
    from habitat_core.workspace import Route
    from habitat_sdk.workspace import load_workspace

    root = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
    found = load_workspace(root)
    assert not isinstance(found, tuple), found
    simulators = {profile: {"pooled": Route(backend="ollama", model=model)}}
    models = found.models.model_copy(update={"simulators": simulators})
    ctx.workspace = found.model_copy(update={"models": models})


@when("the doctor reads the workspace's needs")
def read_needs(ctx: Ctx) -> None:
    from habitat_control.core.doctor import needs_from_workspace

    ctx.needs = needs_from_workspace(ctx.workspace)


@then(parsers.parse('the "{profile}" profile needs "{model}"'))
def profile_needs(ctx: Ctx, profile: str, model: str) -> None:
    assert model in ctx.needs.ollama_models[profile], ctx.needs


# --- Design note 124, amendment §4: the doctor checks the servers ----------------------------


def answering(ctx: Ctx, profile: str, but: dict[str, ServerInfo | Failed]) -> None:
    servers: dict[str, ServerInfo | Failed] = {
        n.backend: ServerInfo(models=n.models) for n in ctx.needs.servers[profile]
    }
    ctx.probes = ctx.probes.model_copy(update={"servers": {**servers, **but}})


@given(parsers.parse('every "{profile}" server answers with its model'))
def all_answer(ctx: Ctx, profile: str) -> None:
    answering(ctx, profile, {})


@given(
    parsers.parse(
        'every "{profile}" server answers with its model but "{backend}", which does not answer'
    )
)
def one_silent(ctx: Ctx, profile: str, backend: str) -> None:
    answering(ctx, profile, {backend: Failed(reason="unreachable", detail="ConnectError")})


@given(
    parsers.parse(
        'every "{profile}" server answers with its model but "{backend}", which lists "{model}"'
    )
)
def one_other(ctx: Ctx, profile: str, backend: str, model: str) -> None:
    answering(ctx, profile, {backend: ServerInfo(models=(model,))})


@given(
    parsers.parse(
        'the reference workspace\'s needs, read outside a container with {name} set to "{url}"'
    )
)
def needs_outside(ctx: Ctx, name: str, url: str) -> None:
    from habitat_sdk.workspace import load_workspace

    root = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
    found = load_workspace(root)
    assert not isinstance(found, tuple), found
    ctx.needs = needs_from_workspace(found, {name: url}, in_container=False)


@then(parsers.parse('"{first}" is probed at "{a}" and "{second}" at "{b}"'))
def probed_at(ctx: Ctx, first: str, a: str, second: str, b: str) -> None:
    urls = ctx.needs.server_urls
    assert (urls[first], urls[second]) == (a, b), urls


@given(parsers.parse('a server whose models list "{model}"'))
def model_server(ctx: Ctx, model: str) -> Iterator[None]:
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    body = json.dumps({"object": "list", "data": [{"id": model, "object": "model"}]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            ok = self.path == "/v1/models"
            self.send_response(200 if ok else 404)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(body if ok else b"{}")

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    ctx.server_url = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    yield
    httpd.shutdown()
    httpd.server_close()


@when("it is probed")
def probe_it(ctx: Ctx) -> None:
    ctx.probed = probe_server(ctx.server_url, 2.0)


@then(parsers.parse('the probe lists "{model}"'))
def probe_lists(ctx: Ctx, model: str) -> None:
    assert ctx.probed == ServerInfo(models=(model,)), ctx.probed


# --- B004.10: where the gateway's readiness is probed -----------------------------------------


@given(parsers.parse("the environment sets {variables}"), target_fixture="environ")
def environ_sets(variables: str) -> dict[str, str]:
    if variables == "nothing":
        return {}
    return dict(item.split("=", 1) for item in variables.split())


@then(parsers.parse('the gateway\'s readiness is probed at "{url}"'))
def gateway_probed_at(environ: dict[str, str], url: str) -> None:
    assert gateway_ready_url(environ) == url


@pytest.mark.parametrize(("version", "status"), [("3.12.11", "ok"), ("3.13.2", "fail")])
def test_only_the_python_that_tau_bench_runs_on_passes(version: str, status: str) -> None:
    """Python 3.13 removed `audioop`, which tau2 imports: the env runtime dies on start."""
    probes = healthy().model_copy(update={"python": version})
    needs = Needs(profiles=None, ollama_models={})
    assert next(c for c in assess(probes, needs).checks if c.name == "python").status == status
