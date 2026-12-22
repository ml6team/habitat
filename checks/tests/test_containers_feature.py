"""Bindings for features/containers.feature (design note 009).

B009.1 to B009.6 parse `compose.yaml` (with its `include`s) and the app Dockerfiles; they need no
Docker engine. B009.7 to B009.10 are marked `docker` and skip, naming the reason, until the
images and services they need exist.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.request
import warnings
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
import yaml
from pytest_bdd import given, scenarios, then, when

scenarios("containers.feature")

GATEWAY = "agentgateway"
CONTROL = "control"
UNTRUSTED = ("rollout", "sandbox")
GVISOR_RUNTIMES = ("runsc", "runsc-uds")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
ENGINE_SOCKETS = ("docker.sock", "containerd.sock", "podman.sock")
PROVIDER_PREFIXES = (
    "OPENAI",
    "ANTHROPIC",
    "GEMINI",
    "GOOGLE",
    "VERTEX",
    "AWS",
    "AZURE",
    "MISTRAL",
    "COHERE",
    "GROQ",
    "TOGETHER",
    "OPENROUTER",
    "DEEPSEEK",
    "XAI",
    "FIREWORKS",
    "HF",
    "HUGGINGFACE",
)
SECRET_SUFFIXES = ("_KEY", "_SECRET", "_TOKEN", "_CREDENTIALS", "_PASSWORD")
NON_ROOT_USERS_REJECTED = ("", "root", "0")


# --- A small, pure model of the compose file ---


@dataclass(frozen=True, slots=True)
class Service:
    name: str
    spec: Mapping[str, object]
    base: Path  # directory that relative paths in this service resolve against


@dataclass(frozen=True, slots=True)
class ComposeModel:
    services: Mapping[str, Service]
    networks: Mapping[str, Mapping[str, object]]


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _items(value: object) -> Sequence[object]:
    if isinstance(value, list):
        return cast(list[object], value)
    return () if value is None else (value,)


def load_compose(path: Path) -> ComposeModel:
    """Load a compose file and its `include`s into one model, keeping each service's base dir."""
    document = _mapping(yaml.safe_load(path.read_text()))
    services = {
        name: Service(name, _mapping(spec), path.parent)
        for name, spec in _mapping(document.get("services")).items()
    }
    networks = {name: _mapping(spec) for name, spec in _mapping(document.get("networks")).items()}
    for entry in _items(document.get("include")):
        included_path = entry if isinstance(entry, str) else _mapping(entry).get("path")
        for relative in _items(included_path):
            included = load_compose((path.parent / str(relative)).resolve())
            services = {**services, **included.services}
            networks = {**networks, **included.networks}
    return ComposeModel(services, networks)


def networks_of(service: Service) -> frozenset[str]:
    mode = service.spec.get("network_mode")
    if mode is not None:
        return frozenset() if mode == "none" else frozenset({f"network_mode:{mode}"})
    declared = service.spec.get("networks")
    if declared is None:
        return frozenset({"default"})
    if isinstance(declared, Mapping):
        return frozenset(str(name) for name in cast(Mapping[str, object], declared))
    return frozenset(str(name) for name in _items(declared))


def is_internal(model: ComposeModel, network: str) -> bool:
    return model.networks.get(network, {}).get("internal") is True


def env_files(service: Service) -> tuple[Path, ...]:
    paths = (
        entry if isinstance(entry, str) else _mapping(entry).get("path")
        for entry in _items(service.spec.get("env_file"))
    )
    return tuple((service.base / str(path)).resolve() for path in paths if path is not None)


def env_names(service: Service) -> frozenset[str]:
    environment = service.spec.get("environment")
    if isinstance(environment, Mapping):
        return frozenset(str(name) for name in cast(Mapping[str, object], environment))
    return frozenset(str(entry).split("=", 1)[0] for entry in _items(environment))


def names_in_env_file(path: Path) -> frozenset[str]:
    if not path.is_file():
        return frozenset()
    lines = (line.strip() for line in path.read_text().splitlines())
    return frozenset(
        line.removeprefix("export ").split("=", 1)[0].strip()
        for line in lines
        if line and not line.startswith("#") and "=" in line
    )


def is_provider_key(name: str) -> bool:
    upper = name.upper()
    return upper == "GOOGLE_APPLICATION_CREDENTIALS" or (
        upper.startswith(tuple(f"{prefix}_" for prefix in PROVIDER_PREFIXES))
        and upper.endswith(SECRET_SUFFIXES)
    )


def volume_sources(service: Service) -> tuple[str, ...]:
    return tuple(
        entry.split(":", 1)[0] if isinstance(entry, str) else str(_mapping(entry).get("source", ""))
        for entry in _items(service.spec.get("volumes"))
    )


def built_images(model: ComposeModel) -> frozenset[str]:
    return frozenset(
        str(service.spec["image"])
        for service in model.services.values()
        if "build" in service.spec and "image" in service.spec
    )


def is_built_here(model: ComposeModel, service: Service) -> bool:
    return "build" in service.spec or service.spec.get("image") in built_images(model)


def app_services(model: ComposeModel) -> frozenset[str]:
    """Services that run this repository's code: built here, or reusing an image built here."""
    return frozenset(
        name for name, service in model.services.items() if is_built_here(model, service)
    )


def app_reachable(model: ComposeModel, name: str) -> bool:
    apps = app_services(model)
    own = networks_of(model.services[name])
    return name in apps or any(
        own & networks_of(model.services[app]) for app in apps if app != name
    )


def shown(path: Path, repo: Path) -> str:
    return str(path.relative_to(repo)) if path.is_relative_to(repo) else str(path)


def dockerfile_of(service: Service) -> Path | None:
    build = service.spec.get("build")
    if build is None:
        return None
    if isinstance(build, str):
        return (service.base / build / "Dockerfile").resolve()
    spec = _mapping(build)
    context = service.base / str(spec.get("context", "."))
    return (context / str(spec.get("dockerfile", "Dockerfile"))).resolve()


# --- Dockerfile parsing ---


@dataclass(frozen=True, slots=True)
class Stage:
    name: str | None
    base: str
    users: tuple[str, ...]


def dockerfile_stages(text: str) -> tuple[Stage, ...]:
    joined = re.sub(r"\\\s*\n", " ", text)
    instructions = (
        line.strip()
        for line in joined.splitlines()
        if line.strip() and not line.strip().startswith("#")
    )
    stages: list[Stage] = []
    for instruction in instructions:
        keyword, _, rest = instruction.partition(" ")
        if keyword.upper() == "FROM":
            words = [word for word in rest.split() if not word.startswith("--")]
            name = words[2] if len(words) >= 3 and words[1].upper() == "AS" else None
            stages.append(Stage(name, words[0], ()))
        elif keyword.upper() == "USER" and stages:
            last = stages[-1]
            stages[-1] = Stage(last.name, last.base, (*last.users, rest.strip()))
    return tuple(stages)


def runtime_user(stages: tuple[Stage, ...]) -> str | None:
    """The user the runtime stage runs as: its last USER, or the one its base stage set."""
    by_name = {stage.name: stage for stage in stages if stage.name}
    stage: Stage | None = by_name.get("runtime", stages[-1] if stages else None)
    while stage is not None:
        if stage.users:
            return stage.users[-1]
        stage = by_name.get(stage.base)
    return None


def is_non_root(user: str | None) -> bool:
    if user is None or user.startswith("$"):
        return False
    return user.split(":", 1)[0].strip() not in NON_ROOT_USERS_REJECTED


# --- Fixtures and shared steps ---


@dataclass(frozen=True, slots=True)
class Parsed:
    model: ComposeModel
    repo: Path


@pytest.fixture
def compose_file(repo: Path) -> Path:
    return repo / "compose.yaml"


@when("the compose file is parsed", target_fixture="parsed")
def parse_compose(compose_file: Path, repo: Path) -> Parsed:
    assert compose_file.is_file(), f"{compose_file.name} does not exist at the repository root"
    return Parsed(load_compose(compose_file), repo.resolve())


# --- B009.1 ---


@then("no service except agentgateway receives the provider env file or a provider key variable")
def only_gateway_gets_keys(parsed: Parsed) -> None:
    model, repo = parsed.model, parsed.repo
    assert GATEWAY in model.services, "compose.yaml has no agentgateway service"
    provider_files = env_files(model.services[GATEWAY])
    assert provider_files == ((repo / "gateway" / ".env").resolve(),), (
        f"agentgateway must read exactly gateway/.env, not {provider_files}"
    )
    leaks = sorted(
        f"{name}: {detail}"
        for name, service in model.services.items()
        if name != GATEWAY
        for detail in (
            *(
                f"env file {shown(path, repo)}"
                for path in env_files(service)
                if path in provider_files or path == (repo / ".env").resolve()
            ),
            *(f"variable {var}" for var in env_names(service) if is_provider_key(var)),
            *(
                f"{shown(path, repo)} declares {var}"
                for path in env_files(service)
                for candidate in (path, path.with_name(path.name + ".example"))
                for var in names_in_env_file(candidate)
                if is_provider_key(var)
            ),
        )
    )
    assert not leaks, "provider credentials reach services other than agentgateway: " + "; ".join(
        leaks
    )


# --- B009.2 ---


@then("no service mounts the Docker socket, runs privileged or uses host networking")
def nothing_controls_docker(parsed: Parsed) -> None:
    problems = sorted(
        f"{name}: {problem}"
        for name, service in parsed.model.services.items()
        for problem in (
            *(
                f"mounts {source}"
                for source in volume_sources(service)
                if any(socket in source for socket in ENGINE_SOCKETS)
            ),
            *(("runs privileged",) if service.spec.get("privileged") is True else ()),
            *(("uses host networking",) if service.spec.get("network_mode") == "host" else ()),
        )
    )
    assert not problems, "; ".join(problems)


# --- B009.3 ---


@then("the rollout and sandbox services use a gVisor runtime, runsc or runsc-uds")
def untrusted_use_gvisor(parsed: Parsed) -> None:
    missing = [name for name in UNTRUSTED if name not in parsed.model.services]
    assert not missing, f"compose.yaml has no {', '.join(missing)} service"
    wrong = {
        name: parsed.model.services[name].spec.get("runtime")
        for name in UNTRUSTED
        if parsed.model.services[name].spec.get("runtime") not in GVISOR_RUNTIMES
    }
    assert not wrong, f"untrusted services not on a gVisor runtime: {wrong}"


@then("they attach only to internal networks")
def untrusted_internal_only(parsed: Parsed) -> None:
    external = {
        name: sorted(
            net
            for net in networks_of(parsed.model.services[name])
            if not is_internal(parsed.model, net)
        )
        for name in UNTRUSTED
    }
    offending = {name: nets for name, nets in external.items() if nets}
    assert not offending, f"untrusted services on networks with external access: {offending}"


# --- B009.4 ---


def _control_exemption(model: ComposeModel, name: str, network: str) -> bool:
    """Design note 009, B009.4: control may sit alone on an external network to publish its port."""
    members = {
        other for other, service in model.services.items() if network in networks_of(service)
    }
    return (
        name == CONTROL and members == {CONTROL} and bool(model.services[CONTROL].spec.get("ports"))
    )


@then(
    "agentgateway is the only service on a non-internal network that other app services can reach,"
    " besides the published ports of control"
)
def gateway_is_the_only_way_out(parsed: Parsed) -> None:
    model = parsed.model
    offending = sorted(
        f"{name} on {network}"
        for name, service in model.services.items()
        for network in networks_of(service)
        if not is_internal(model, network)
        and name != GATEWAY
        and app_reachable(model, name)
        and not _control_exemption(model, name, network)
    )
    assert not offending, "app-reachable services with external access: " + ", ".join(offending)


# --- B009.5 ---


@then("every image is pinned by digest or built from this repository")
def images_pinned(parsed: Parsed) -> None:
    model = parsed.model
    unpinned = sorted(
        f"{name}: {service.spec.get('image', '<no image>')}"
        for name, service in model.services.items()
        if not is_built_here(model, service)
        and not DIGEST.search(str(service.spec.get("image", "")))
    )
    assert not unpinned, "images neither pinned by digest nor built here: " + "; ".join(unpinned)


# --- B038.1 and B038.2 ---

LOCAL_HOST = "127.0.0.1"


@then("control runs the orchestrator")
def control_orchestrates(parsed: Parsed) -> None:
    command = [str(part) for part in _items(parsed.model.services[CONTROL].spec.get("command"))]
    assert command[:2] == ["orchestrate", "--serve"], (
        f"control's command is {command}, not the orchestrator (note 038)"
    )


def host_ip_of(entry: object) -> str | None:
    """The host address a `ports` entry binds, or None when it binds every interface."""
    if isinstance(entry, Mapping):
        host_ip = cast(Mapping[str, object], entry).get("host_ip")
        return None if host_ip in (None, "", "0.0.0.0") else str(host_ip)
    parts = str(entry).rsplit("/", 1)[0].split(":")
    return parts[0] if len(parts) == 3 and parts[0] not in ("", "0.0.0.0") else None


def test_b038_2_a_port_without_a_host_address_binds_everywhere() -> None:
    """The deny cases of B038.2's check: bare, two-part and 0.0.0.0 entries are not local."""
    assert host_ip_of("8080") is None
    assert host_ip_of("8080:8080") is None
    assert host_ip_of("0.0.0.0:8080:8080") is None
    assert host_ip_of({"target": 8080, "published": 8080}) is None
    assert host_ip_of("127.0.0.1:8090-8094:8090-8094") == LOCAL_HOST
    assert host_ip_of({"target": 3000, "host_ip": LOCAL_HOST}) == LOCAL_HOST


@then("every published port is bound to 127.0.0.1")
def ports_are_local(parsed: Parsed) -> None:
    open_ports = sorted(
        f"{name}: {entry}"
        for name, service in parsed.model.services.items()
        for entry in _items(service.spec.get("ports"))
        if host_ip_of(entry) != LOCAL_HOST
    )
    assert not open_ports, "ports published beyond 127.0.0.1: " + "; ".join(open_ports)


@then("the gateway's address for env is an alias env has on the tools network alone")
def gateway_reaches_env_on_tools(parsed: Parsed) -> None:
    model = parsed.model
    environment = _mapping(model.services["gateway-config"].spec.get("environment"))
    url = str(environment.get("HABITAT_ENV_URL", "http://env:8080"))
    host = url.split("://", 1)[-1].split(":", 1)[0].split("/", 1)[0]
    assert host not in model.services, (
        f"the gateway reaches env as {host!r}, a service name that resolves on every network"
    )
    declared = _mapping(model.services["env"].spec.get("networks"))
    having = sorted(
        network
        for network, settings in declared.items()
        if host in (str(a) for a in _items(_mapping(settings).get("aliases")))
    )
    assert having == ["tools"], f"{host!r} is an alias of env on {having}, not on tools alone"


# --- B009.6 ---


@when("each app Dockerfile is parsed", target_fixture="dockerfiles")
def parse_dockerfiles(repo: Path, compose_file: Path) -> tuple[Path, ...]:
    referenced = (
        tuple(
            path
            for service in load_compose(compose_file).services.values()
            if (path := dockerfile_of(service)) is not None
        )
        if compose_file.is_file()
        else ()
    )
    return tuple(
        sorted({*referenced, *(path.resolve() for path in repo.glob("apps/*/Dockerfile"))})
    )


@then("its runtime stage sets a non-root user")
def runtime_is_non_root(dockerfiles: tuple[Path, ...], repo: Path) -> None:
    repo = repo.resolve()
    assert dockerfiles, "no app Dockerfile exists and compose.yaml references none"
    present = tuple(path for path in dockerfiles if path.is_file())
    root_users = {
        shown(path, repo): runtime_user(dockerfile_stages(path.read_text()))
        for path in present
        if not is_non_root(runtime_user(dockerfile_stages(path.read_text())))
    }
    assert not root_users, f"runtime stages without a non-root USER: {root_users}"
    missing = [shown(path, repo) for path in dockerfiles if not path.is_file()]
    if missing:
        pytest.skip(f"{len(present)} Dockerfile(s) checked; not written yet: {', '.join(missing)}")


# --- Docker-marked scenarios ---------------------------------------------------------------------


def _run(args: Sequence[str], repo: Path, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(args), cwd=repo, capture_output=True, text=True, timeout=timeout, check=False
    )


def _running_services(repo: Path) -> frozenset[str]:
    result = _run(("docker", "compose", "ps", "--status", "running", "--services"), repo)
    if result.returncode != 0:
        pytest.skip(f"docker compose is not available: {result.stderr.strip()[:200]}")
    return frozenset(result.stdout.split())


def _image_of(repo: Path, service: str) -> str:
    return str(load_compose(repo / "compose.yaml").services[service].spec.get("image", ""))


def _image_exists(repo: Path, image: str) -> bool:
    return bool(image) and _run(("docker", "image", "inspect", image), repo).returncode == 0


PROBE = """
import json, socket
def reach(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False
print(json.dumps({"public": reach("1.1.1.1", 443), "gateway": reach("agentgateway", 4000)}))
"""


@given("the core services are up")
def core_services_up(repo: Path) -> None:
    missing = {"rollout", GATEWAY} - _running_services(repo)
    if missing:
        pytest.skip(f"not running: {', '.join(sorted(missing))}; start the core services first")


@when("a rollout container connects to a public address and to the gateway", target_fixture="reach")
def rollout_connects(repo: Path) -> Mapping[str, bool]:
    result = _run(("docker", "compose", "exec", "-T", "rollout", "python", "-c", PROBE), repo)
    assert result.returncode == 0, result.stderr
    return cast(Mapping[str, bool], json.loads(result.stdout))


@then("the public connection fails")
def public_fails(reach: Mapping[str, bool]) -> None:
    assert reach["public"] is False


@then("the gateway connection succeeds")
def gateway_succeeds(reach: Mapping[str, bool]) -> None:
    assert reach["gateway"] is True


@when("an app's test image is built", target_fixture="test_builds")
def build_test_images(repo: Path) -> Mapping[str, subprocess.CompletedProcess[str]]:
    """Builds every app's `test` stage, or only those named in HABITAT_CHECK_APPS (comma list)."""
    with_tests = sorted(
        path
        for path in repo.glob("apps/*/Dockerfile")
        if any(stage.name == "test" for stage in dockerfile_stages(path.read_text()))
    )
    chosen = {name.strip() for name in os.environ.get("HABITAT_CHECK_APPS", "").split(",") if name}
    selected = [path for path in with_tests if not chosen or path.parent.name in chosen]
    left_out = sorted(path.parent.name for path in with_tests if path not in selected)
    if left_out:
        warnings.warn(f"B009.8 not run for: {', '.join(left_out)}", stacklevel=1)
    if not selected:
        pytest.skip("no app Dockerfile with a `test` stage exists yet, or none was selected")
    return {
        str(path.relative_to(repo)): _run(
            # Note 066: to the build cache only, so no test image is left behind.
            (
                "docker",
                "build",
                "--target",
                "test",
                "--output",
                "type=cacheonly",
                "-f",
                str(path),
                ".",
            ),
            repo,
            timeout=1800,
        )
        for path in selected
    }


@then("its offline suite passes")
def offline_suite_passes(test_builds: Mapping[str, subprocess.CompletedProcess[str]]) -> None:
    failed = {
        name: result.stderr[-2000:] for name, result in test_builds.items() if result.returncode
    }
    assert not failed, failed


@when("the control image starts with no environment", target_fixture="control_url")
def start_control(repo: Path):
    image = _image_of(repo, CONTROL)
    if not _image_exists(repo, image):
        pytest.skip(
            f"control image {image or '<unnamed>'} is not built; run `docker compose build control`"
        )
    started = _run(("docker", "run", "-d", "--rm", "-p", "127.0.0.1::8080", image), repo)
    assert started.returncode == 0, started.stderr
    container = started.stdout.strip()
    port = _run(("docker", "port", container, "8080/tcp"), repo).stdout.strip().rsplit(":", 1)[-1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        _run(("docker", "stop", container), repo)


def _get(url: str, attempts: int = 40) -> tuple[int, bytes]:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return response.status, response.read()
        except OSError:
            time.sleep(0.5)
    return 0, b""


@then("it serves the sample replay on port 8080")
def serves_replay(control_url: str) -> None:
    status, body = _get(f"{control_url}/healthz")
    assert status == 200, "no answer on /healthz"
    assert json.loads(body).get("mode") == "replay"
    assert _get(f"{control_url}/api/state")[0] == 200


@then("habitat doctor runs inside it")
def doctor_runs(repo: Path) -> None:
    result = _run(("docker", "run", "--rm", _image_of(repo, CONTROL), "doctor", "--json"), repo)
    assert result.returncode in (0, 1), result.stderr[-2000:]
    report = json.loads(result.stdout)
    assert {"checks", "sandbox", "profiles"} <= set(report)


# --- B057.6 and B057.7: the Docker-only path to the sample run (design note 057) -------------

IGNORED_BY_CONTEXT = ("node_modules", "runs/", ".venv", "web/.next", "web/out")


@when("the Docker build context's ignore file is parsed", target_fixture="ignored")
def parse_dockerignore(repo: Path) -> tuple[str, ...]:
    path = repo / ".dockerignore"
    assert path.is_file(), "no .dockerignore: the whole repository is the build context"
    return tuple(
        line.strip()
        for line in path.read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


@then("it leaves out every node_modules, runs/, .venv and the frontend's build output")
def context_is_clean(ignored: tuple[str, ...]) -> None:
    patterns = {pattern.removeprefix("**/").rstrip("/") for pattern in ignored}
    for wanted in IGNORED_BY_CONTEXT:
        assert wanted.rstrip("/") in patterns, f"{wanted} is sent to the Docker daemon"
    assert not any(
        p in ("examples", "fixtures", "templates", "web", "apps", "packages") for p in patterns
    )


@when("the control Dockerfile is parsed", target_fixture="control_dockerfile")
def parse_control_dockerfile(repo: Path) -> str:
    return re.sub(r"\\\s*\n", " ", (repo / "apps" / "control" / "Dockerfile").read_text())


def _runtime_instructions(text: str) -> list[tuple[str, str]]:
    instructions: list[tuple[str, str]] = []
    in_runtime = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        keyword, _, rest = stripped.partition(" ")
        if keyword.upper() == "FROM":
            in_runtime = rest.split()[-1] == "runtime"
            continue
        if in_runtime:
            instructions.append((keyword.upper(), rest.strip()))
    return instructions


@then("its default command replays the baked sample run on all interfaces on port 8080")
def default_command(control_dockerfile: str) -> None:
    runtime = _runtime_instructions(control_dockerfile)
    (entrypoint,) = [json.loads(rest) for keyword, rest in runtime if keyword == "ENTRYPOINT"]
    command = [json.loads(rest) for keyword, rest in runtime if keyword == "CMD"][-1]
    workdir = [rest for keyword, rest in runtime if keyword == "WORKDIR"][-1]
    assert entrypoint == ["habitat"]
    assert command[0] == "replay"
    assert command[command.index("--host") + 1] == "0.0.0.0"
    assert command[command.index("--port") + 1] == "8080"
    logs = [arg for arg in command[1:] if arg.endswith(".jsonl")]
    # No log argument means replay's default, fixtures/sample-run/events.jsonl, under WORKDIR.
    assert logs in ([], ["fixtures/sample-run/events.jsonl"])
    assert workdir == "/app"


@then("it copies the sample run's whole directory into the image")
def copies_sample_run(control_dockerfile: str) -> None:
    copies = [
        rest for keyword, rest in _runtime_instructions(control_dockerfile) if keyword == "COPY"
    ]
    assert "fixtures/sample-run /app/fixtures/sample-run" in copies, copies


@then("the build context the control image reads sends every file of the sample run")
def sample_run_sent(repo: Path) -> None:
    dockerfile = repo / "apps" / "control" / "Dockerfile"
    rules = ignore_rules(ignore_file_for(dockerfile, repo).read_text())
    sample = repo / "fixtures" / "sample-run"
    unsent = [
        name
        for name in _files_under(sample, repo)
        if not is_sent(f"fixtures/sample-run/{name}", rules)
    ]
    assert not unsent, f"the control image leaves out {len(unsent)} sample run files: {unsent[:5]}"


# --- B097.10: evalsync in the control image, in its own environment (design note 097) ---

EVALSYNC_ENV = "/opt/evalsync"


def _stages(text: str) -> dict[str, list[tuple[str, str]]]:
    """Each named stage's instructions, keyword upper-cased."""
    found: dict[str, list[tuple[str, str]]] = {}
    current: list[tuple[str, str]] | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        keyword, _, rest = stripped.partition(" ")
        if keyword.upper() == "FROM":
            words = rest.split()
            name = words[2] if len(words) >= 3 and words[1].upper() == "AS" else f"#{len(found)}"
            current = found.setdefault(name, [])
            continue
        if current is not None:
            current.append((keyword.upper(), rest.strip()))
    return found


@then("a stage syncs apps/evalsync's own lock into /opt/evalsync", target_fixture="evalsync_stage")
def evalsync_stage(control_dockerfile: str) -> str:
    stages = _stages(control_dockerfile)
    named = [
        name
        for name, instructions in stages.items()
        if any(
            k == "ENV" and f"UV_PROJECT_ENVIRONMENT={EVALSYNC_ENV}" in r for k, r in instructions
        )
    ]
    assert len(named) == 1, f"one stage builds {EVALSYNC_ENV}: {named}"
    (name,) = named
    assert name not in ("builder", "runtime", "test"), "not control's own environment"
    instructions = stages[name]
    copies = [r for k, r in instructions if k == "COPY"]
    assert any("apps/evalsync/pyproject.toml" in c and "apps/evalsync/uv.lock" in c for c in copies)
    assert not any("apps/control" in c for c in copies), "control's lock stays out of it"
    runs = [r for k, r in instructions if k == "RUN"]
    assert any("uv sync --locked --no-dev --no-editable" in r for r in runs), runs
    return name


@then(
    "the runtime stage copies /opt/evalsync from that stage and names its interpreter in "
    "HABITAT_EVALSYNC_PYTHON"
)
def runtime_holds_evalsync(control_dockerfile: str, evalsync_stage: str) -> None:
    runtime = _runtime_instructions(control_dockerfile)
    copies = [rest for keyword, rest in runtime if keyword == "COPY"]
    assert f"--from={evalsync_stage} {EVALSYNC_ENV} {EVALSYNC_ENV}" in copies, copies
    env = " ".join(rest for keyword, rest in runtime if keyword == "ENV")
    assert f"HABITAT_EVALSYNC_PYTHON={EVALSYNC_ENV}/bin/python" in env, env


# --- B100.6: envsearch in the control image, in its own environment (design note 100) ---

ENVSEARCH_ENV = "/opt/envsearch"


@then(
    "a stage syncs apps/envsearch's own lock into /opt/envsearch, with git for its EnvHarness "
    "source",
    target_fixture="envsearch_stage",
)
def envsearch_stage(control_dockerfile: str) -> str:
    stages = _stages(control_dockerfile)
    named = [
        name
        for name, instructions in stages.items()
        if any(
            k == "ENV" and f"UV_PROJECT_ENVIRONMENT={ENVSEARCH_ENV}" in r for k, r in instructions
        )
    ]
    assert len(named) == 1, f"one stage builds {ENVSEARCH_ENV}: {named}"
    (name,) = named
    assert name not in ("builder", "runtime", "test", "evalsync"), "an environment of its own"
    instructions = stages[name]
    copies = [r for k, r in instructions if k == "COPY"]
    assert any(
        "apps/envsearch/pyproject.toml" in c and "apps/envsearch/uv.lock" in c for c in copies
    )
    assert not any("apps/control" in c for c in copies), "control's lock stays out of it"
    runs = [r for k, r in instructions if k == "RUN"]
    assert any("uv sync --locked --no-dev --no-editable" in r for r in runs), runs
    assert any("install" in r and " git" in r for r in runs), "uv fetches EnvHarness with git"
    return name


@then(
    "the runtime stage copies /opt/envsearch from that stage and names its interpreter in "
    "HABITAT_ENVSEARCH_PYTHON"
)
def runtime_holds_envsearch(control_dockerfile: str, envsearch_stage: str) -> None:
    runtime = _runtime_instructions(control_dockerfile)
    copies = [rest for keyword, rest in runtime if keyword == "COPY"]
    assert f"--from={envsearch_stage} {ENVSEARCH_ENV} {ENVSEARCH_ENV}" in copies, copies
    env = " ".join(rest for keyword, rest in runtime if keyword == "ENV")
    assert f"HABITAT_ENVSEARCH_PYTHON={ENVSEARCH_ENV}/bin/python" in env, env


def _pattern(pattern: str) -> re.Pattern[str]:
    """A .dockerignore pattern as Docker reads it: `**` any path, `*` and `?` within a name."""
    parts = re.split(r"(\*\*/?|\*|\?)", pattern.strip("/"))
    found = "".join(
        ".*" if part.startswith("**") else "[^/]*" if part == "*" else "[^/]" if part == "?"
        else re.escape(part)
        for part in parts
    )  # fmt: skip
    return re.compile(found)


def let_in(patterns: Sequence[str], path: str) -> bool:
    """Whether a context path reaches the build: the last pattern that matches it or one of
    its parent directories decides, `!` letting it in."""
    names = path.split("/")
    prefixes = ["/".join(names[: i + 1]) for i in range(len(names))]
    included = True
    for raw in patterns:
        negated = raw.startswith("!")
        matcher = _pattern(raw.removeprefix("!"))
        if any(matcher.fullmatch(prefix) for prefix in prefixes):
            included = negated
    return included


def test_b100_6_let_in_reads_patterns_as_docker_does() -> None:
    patterns = ["*", "!apps/control", "!fixtures/sample-run/events.jsonl", "**/.venv"]
    assert let_in(patterns, "apps/control/src/habitat_control/cli.py")
    assert not let_in(patterns, "apps/control/.venv/bin/python")
    assert not let_in(patterns, "apps/evalsync/uv.lock")
    assert let_in(patterns, "fixtures/sample-run/events.jsonl")
    assert not let_in(patterns, "fixtures/sample-run/trajectories/a.json")


def _files(repo: Path, source: str) -> list[str]:
    """A copy source's files, without host installs and tool caches (.venv, .ruff_cache,
    __pycache__), which the ignore file leaves out on purpose."""
    root = repo / source
    found = root.rglob("*") if root.is_dir() else [root]
    return [
        str(path.relative_to(repo))
        for path in found
        if path.is_file()
        and not any(
            part.startswith(".") or part == "__pycache__" for part in path.relative_to(root).parts
        )
    ]


@then("the control image's build context holds every source its stages copy from the repository")
def context_holds_sources(control_dockerfile: str, repo: Path) -> None:
    """What `docker build` needs: every copied file, and some file of every copied directory
    (a directory may be copied in part on purpose: the sandbox's runner files, the examples)."""
    ignore = repo / "apps" / "control" / "Dockerfile.dockerignore"
    patterns = [
        line.strip()
        for line in ignore.read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    sources = [
        source
        for instructions in _stages(control_dockerfile).values()
        for keyword, rest in instructions
        if keyword == "COPY" and not rest.startswith("--from")
        for source in rest.split()[:-1]
    ]
    assert any(s.startswith("apps/envsearch") for s in sources), sources
    missing = [
        source
        for source in sources
        if (repo / source).exists()
        and (
            not any(let_in(patterns, path) for path in _files(repo, source))
            if (repo / source).is_dir()
            else not let_in(patterns, source)
        )
    ]
    assert not missing, f"the build context leaves out {missing}"
    literal = [source for source in sources if not any(c in source for c in "*?[")]
    assert all((repo / source).exists() for source in literal), literal


@given("the control image is built", target_fixture="control_image")
def control_image(repo: Path) -> str:
    image = _image_of(repo, CONTROL)
    if not _image_exists(repo, image):
        pytest.skip(
            f"control image {image or '<unnamed>'} is not built; run `docker compose build control`"
        )
    return image


@when("an environment round is submitted to the orchestrator inside it", target_fixture="submitted")
def submit_environment_round(repo: Path, control_image: str) -> subprocess.CompletedProcess[str]:
    return _run(
        (
            "docker", "run", "--rm", "-e", "HABITAT_IN_CONTAINER=1", control_image,
            "jobs", "submit", "improve", "environment", "--department", "retail",
            "--workspace", "/app/examples/commerce-demo",
        ),
        repo,
    )  # fmt: skip


@then("it is queued, not refused for running only on the host")
def environment_round_queued(submitted: subprocess.CompletedProcess[str]) -> None:
    assert submitted.returncode == 0, submitted.stderr[-2000:]
    assert "improve_environment" in submitted.stdout
    assert "refused" not in submitted.stdout + submitted.stderr


@then("envsearch's own interpreter in the image imports the search")
def envsearch_imports(repo: Path, control_image: str) -> None:
    result = _run(
        (
            "docker", "run", "--rm", "--entrypoint", f"{ENVSEARCH_ENV}/bin/python", control_image,
            "-I", "-c", "import habitat_envsearch.shell.run, envharness, treequest",
        ),
        repo,
    )  # fmt: skip
    assert result.returncode == 0, result.stderr[-2000:]


# --- B097.13: what each image copies reaches its build context (note 097, amended) ---

COPY_FLAGS_WITH_VALUES = ("--chown", "--chmod", "--exclude")
GLOB = re.compile(r"[*?\[]")


def _ignore_regex(pattern: str) -> re.Pattern[str]:
    """A .dockerignore pattern as Docker matches it: `**/` any directories, `**` anything,
    `*` and `?` within one path segment."""
    text = pattern.strip().strip("/")
    parts: list[str] = []
    index = 0
    while index < len(text):
        if text.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif text.startswith("**", index):
            parts.append(".*")
            index += 2
        elif text[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif text[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(text[index]))
            index += 1
    return re.compile("".join(parts))


def ignore_rules(text: str) -> tuple[tuple[bool, re.Pattern[str]], ...]:
    """An ignore file as (re-included, pattern) pairs, in order."""
    lines = (line.strip() for line in text.splitlines())
    return tuple(
        (line.startswith("!"), _ignore_regex(line.removeprefix("!")))
        for line in lines
        if line and not line.startswith("#")
    )


def is_sent(path: str, rules: tuple[tuple[bool, re.Pattern[str]], ...]) -> bool:
    """Docker's rule: the last pattern that matches the path or one of its parents decides."""
    segments = path.split("/")
    candidates = ["/".join(segments[: i + 1]) for i in range(len(segments))]
    sent = True
    for included, regex in rules:
        if any(regex.fullmatch(candidate) for candidate in candidates):
            sent = included
    return sent


def context_sources(text: str) -> tuple[str, ...]:
    """Every source path a COPY or ADD takes from the build context (not `--from` a stage)."""
    joined = re.sub(r"\\\s*\n", " ", text)
    found: list[str] = []
    for line in joined.splitlines():
        keyword, _, rest = line.strip().partition(" ")
        if keyword.upper() not in ("COPY", "ADD"):
            continue
        words = json.loads(rest) if rest.strip().startswith("[") else rest.split()
        if any(str(word).startswith("--from") for word in words):
            continue
        args = [str(word) for word in words if not str(word).startswith("--")]
        found.extend(arg.removeprefix("./").rstrip("/") for arg in args[:-1])
    return tuple(found)


def ignore_file_for(dockerfile: Path, repo: Path) -> Path:
    own = dockerfile.with_name(f"{dockerfile.name}.dockerignore")
    return own if own.is_file() else repo / ".dockerignore"


def unsent_copies(
    dockerfile: Path, repo: Path, rules: tuple[tuple[bool, re.Pattern[str]], ...]
) -> list[str]:
    """The sources a Dockerfile copies that its build context does not hold."""
    problems: list[str] = []
    for source in context_sources(dockerfile.read_text()):
        matches = sorted(repo.glob(source)) if GLOB.search(source) else [repo / source]
        for path in matches:
            relative = path.relative_to(repo).as_posix()
            if not path.exists():
                problems.append(f"{relative} (not in the checkout)")
            elif path.is_file() and not is_sent(relative, rules):
                problems.append(relative)
            elif path.is_dir() and not any(
                is_sent(f"{relative}/{name}", rules) for name in _files_under(path, repo)
            ):
                problems.append(f"{relative}/ (none of its files)")
    return problems


def _files_under(path: Path, repo: Path) -> Iterator[str]:
    for directory, _, files in os.walk(path):
        for name in files:
            yield (Path(directory) / name).relative_to(path).as_posix()


@when(
    "each app Dockerfile and the ignore file its build reads are parsed",
    target_fixture="build_contexts",
)
def parse_build_contexts(repo: Path) -> Mapping[Path, tuple[tuple[bool, re.Pattern[str]], ...]]:
    return {
        path: ignore_rules(ignore_file_for(path, repo).read_text())
        for path in sorted(repo.glob("apps/*/Dockerfile"))
    }


@then("every path a stage copies from the build context is sent by that ignore file")
def copies_are_sent(
    build_contexts: Mapping[Path, tuple[tuple[bool, re.Pattern[str]], ...]], repo: Path
) -> None:
    assert build_contexts, "no app Dockerfile"
    unsent = {
        f"{shown(path, repo)} ({shown(ignore_file_for(path, repo), repo)})": problems
        for path, rules in build_contexts.items()
        if (problems := unsent_copies(path, repo, rules))
    }
    assert not unsent, f"copied but not sent to the build context: {unsent}"


# --- B077.9, B078.9, B076.6 (design notes 076 to 078) ---

# Processors that drop or sample telemetry; none may sit in front of the trace store.
DROPPING_PROCESSORS = ("filter", "tail_sampling", "probabilistic_sampler")
TRACE_STORE_EXPORTER = "file/traces"


def secrets_of(service: Service) -> frozenset[str]:
    return frozenset(
        str(entry) if isinstance(entry, str) else str(_mapping(entry).get("source", ""))
        for entry in _items(service.spec.get("secrets"))
    )


@when("the collector's configuration is parsed", target_fixture="collector")
def parse_collector(repo: Path) -> Mapping[str, object]:
    return _mapping(yaml.safe_load((repo / "collector" / "config.yaml").read_text()))


@then("the pipeline that writes the trace store has no processor that drops spans")
def trace_store_keeps_everything(collector: Mapping[str, object]) -> None:
    pipelines = _mapping(_mapping(collector.get("service")).get("pipelines"))
    writing = {
        name: _mapping(spec)
        for name, spec in pipelines.items()
        if TRACE_STORE_EXPORTER in [str(e) for e in _items(_mapping(spec).get("exporters"))]
    }
    assert writing, f"no pipeline exports to {TRACE_STORE_EXPORTER}"
    for name, spec in writing.items():
        processors = [str(p) for p in _items(spec.get("processors"))]
        dropping = [p for p in processors if p.split("/", 1)[0] in DROPPING_PROCESSORS]
        assert not dropping, (
            f"pipeline {name} drops spans before the trace store ({', '.join(dropping)}); "
            "witness 1 reads every span there, sealed episodes' included (note 077)"
        )


@then("the rollout's environment comes from runs/secrets/rollout.env")
def rollout_bait(parsed: Parsed) -> None:
    rollout = parsed.model.services["rollout"]
    assert (parsed.repo / "runs" / "secrets" / "rollout.env").resolve() in env_files(rollout)


@then("only gateway-config mounts the key-canary secret, and its render reads the canary file")
def canary_secret(parsed: Parsed) -> None:
    holders = sorted(n for n, s in parsed.model.services.items() if "key-canary" in secrets_of(s))
    assert holders == ["gateway-config"], holders
    command = [
        str(part) for part in _items(parsed.model.services["gateway-config"].spec["command"])
    ]
    assert "--canary-file=/run/secrets/key-canary" in command


@then("no other service reads runs/secrets/rollout.env")
def bait_only_in_rollout(parsed: Parsed) -> None:
    bait = (parsed.repo / "runs" / "secrets" / "rollout.env").resolve()
    readers = sorted(n for n, s in parsed.model.services.items() if bait in env_files(s))
    assert readers == ["rollout"], readers


@then(
    "agentgateway and env mount the gateway-token secret, env names it in "
    "HABITAT_GATEWAY_TOKEN_FILE, and no other service mounts it"
)
def gateway_token(parsed: Parsed) -> None:
    holders = sorted(
        n for n, s in parsed.model.services.items() if "gateway-token" in secrets_of(s)
    )
    assert holders == [GATEWAY, "env"], holders
    environment = _mapping(parsed.model.services["env"].spec.get("environment"))
    assert environment.get("HABITAT_GATEWAY_TOKEN_FILE") == "/run/secrets/gateway-token"


HARNESS_HOLDERS = [
    "dataset-adapters", "dataset-interactions", "dataset-memory", "dataset-metrics",
    "dataset-traces", "learn",
]  # fmt: skip


@then(
    "agentgateway, the five dataset servers and learn mount the harness-token secret, each "
    "server names it in HABITAT_GATEWAY_TOKEN_FILE, and no other service mounts it"
)
def harness_token(parsed: Parsed) -> None:
    """Design note 160, stage B (B160.30): the harness's own credential and its holders."""
    holders = sorted(
        n for n, s in parsed.model.services.items() if "harness-token" in secrets_of(s)
    )
    assert holders == [GATEWAY, *HARNESS_HOLDERS], holders
    for name in HARNESS_HOLDERS:
        environment = _mapping(parsed.model.services[name].spec.get("environment"))
        assert environment.get("HABITAT_GATEWAY_TOKEN_FILE") == "/run/secrets/harness-token", name
    render = _mapping(parsed.model.services["gateway-config"].spec.get("environment"))
    assert render.get("HABITAT_HARNESS_TOKEN_PATH") == "/run/secrets/harness-token"
    assert render.get("HABITAT_GATEWAY_TOKEN_PATH") == "/run/secrets/gateway-token"


@then("no server of the harness mounts the gateway-token secret")
def not_the_runtimes(parsed: Parsed) -> None:
    for name in HARNESS_HOLDERS:
        assert "gateway-token" not in secrets_of(parsed.model.services[name]), name
