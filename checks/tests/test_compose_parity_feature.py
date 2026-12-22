"""Bindings for features/compose_parity.feature (design notes 072 to 075): the stack's new
trust-zone rules, checked against the parsed compose file and the workspaces' models. No Docker
engine needed."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

import pytest
import yaml
from pytest_bdd import scenarios, then, when

from .test_containers_feature import ComposeModel, Service, load_compose, networks_of

scenarios("compose_parity.feature")

# The pool's workers and the agents' interpreter workers (design note 159, B159.44).
WORKER = re.compile(r"sandbox(-agent)?(-\d+)?")
INTERPRETER = re.compile(r"sandbox-agent(-\d+)?")
POOL = "sandbox-pool"
ALLOWED_ENV = frozenset({"PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE"})
SUITES = "/opt/habitat/suites"
SCRIPTED = "scripted-model"


def _mapping(value: object) -> Mapping[str, object]:
    return cast("Mapping[str, object]", value) if isinstance(value, Mapping) else {}


def _items(value: object) -> Sequence[object]:
    return cast("list[object]", value) if isinstance(value, list) else ()


@pytest.fixture
def compose(repo: Path) -> ComposeModel:
    return load_compose(repo / "compose.yaml")


@pytest.fixture
def volumes(repo: Path) -> Mapping[str, object]:
    document = _mapping(yaml.safe_load((repo / "compose.yaml").read_text()))
    return _mapping(document.get("volumes"))


@when("the compose file is parsed", target_fixture="model")
def parsed(compose: ComposeModel) -> ComposeModel:
    return compose


def on(model: ComposeModel, network: str) -> set[str]:
    return {name for name, service in model.services.items() if network in networks_of(service)}


def address(service: Service, network: str) -> str:
    entry = _mapping(_mapping(service.spec.get("networks")).get(network))
    found = entry.get("ipv4_address")
    assert isinstance(found, str), f"{service.name} has no fixed address on {network}"
    return found


def environment(service: Service) -> Mapping[str, str]:
    return {str(k): str(v) for k, v in _mapping(service.spec.get("environment")).items()}


def command(service: Service) -> list[str]:
    return [str(part) for part in _items(service.spec.get("command"))]


# --- B072.5 ---------------------------------------------------------------------------------


@then("only control and learn are on the learning network")
def learning_network(model: ComposeModel) -> None:
    assert on(model, "learning") == {"control", "learn"}
    assert _mapping(model.networks.get("learning")).get("internal") is True


@then("control's round job API binds to control's fixed address on it")
def jobs_host(model: ComposeModel) -> None:
    control = model.services["control"]
    assert environment(control)["HABITAT_JOBS_HOST"] == address(control, "learning")


@then("control's services name the learn service")
def names_learn(model: ComposeModel) -> None:
    services = environment(model.services["control"])["HABITAT_SERVICES"]
    assert "learn=http://learn:8080" in services.split(",")


# --- B073.4 ---------------------------------------------------------------------------------


@then("only the grader, env and the rollout are on the sealed network")
def sealed_network(model: ComposeModel) -> None:
    assert on(model, "sealed") == {"grader", "env", "rollout"}
    assert _mapping(model.networks.get("sealed")).get("internal") is True


@then("the grader listens only on its fixed address on the grader network")
def grader_listens(model: ComposeModel) -> None:
    grader = model.services["grader"]
    hosts = [part.split("=", 1)[1] for part in command(grader) if part.startswith("--host=")]
    assert hosts == [address(grader, "grader")]
    assert on(model, "grader") == {"grader", "control"}


@then("its health check asks that address")
def grader_health(model: ComposeModel) -> None:
    grader = model.services["grader"]
    test = " ".join(str(part) for part in _items(_mapping(grader.spec.get("healthcheck"))["test"]))
    assert f"http://{address(grader, 'grader')}:8080/healthz" in test


# --- B074.6 ---------------------------------------------------------------------------------


def workers(model: ComposeModel) -> list[Service]:
    found = [s for name, s in model.services.items() if WORKER.fullmatch(name)]
    assert len(found) >= 2, "the pool has workers"
    return found


def mounts(service: Service) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for entry in _items(service.spec.get("volumes")):
        # From the right: a source such as ${HABITAT_WORKSPACE:-./x} holds a colon itself.
        text = str(entry)
        mode = "rw"
        if text.endswith((":ro", ":rw")):
            text, mode = text[:-3], text[-2:]
        source, target = text.rsplit(":", 1)
        found.append((source, target, mode))
    return found


@then("every sandbox worker runs under runsc-uds with no network")
def worker_runtime(model: ComposeModel) -> None:
    for worker in workers(model):
        assert worker.spec.get("runtime") == "runsc-uds", worker.name
        assert worker.spec.get("network_mode") == "none", worker.name
        assert "networks" not in worker.spec, worker.name


@then(
    "every sandbox worker has a read-only root, drops every capability, sets no-new-privileges "
    "and runs as 10001"
)
def worker_privileges(model: ComposeModel) -> None:
    for worker in workers(model):
        assert worker.spec.get("read_only") is True, worker.name
        assert list(_items(worker.spec.get("cap_drop"))) == ["ALL"], worker.name
        assert "no-new-privileges:true" in _items(worker.spec.get("security_opt")), worker.name
        assert worker.spec.get("user") == "10001:10001", worker.name
        assert worker.spec.get("privileged") in (None, False), worker.name


@then(
    "every sandbox worker limits processes to 256, memory to 256 MiB without swap and /tmp to a "
    "16 MiB noexec tmpfs"
)
def worker_limits(model: ComposeModel) -> None:
    for worker in workers(model):
        assert worker.spec.get("pids_limit") == 256, worker.name
        assert worker.spec.get("mem_limit") == "256m", worker.name
        assert worker.spec.get("memswap_limit") == "256m", worker.name
        tmpfs = [str(t) for t in _items(worker.spec.get("tmpfs"))]
        assert tmpfs == ["/tmp:size=16m,noexec,nosuid,nodev"], worker.name


@then("every sandbox worker writes no engine logs and gets no environment beyond the allow-list")
def worker_logs_and_env(model: ComposeModel) -> None:
    for worker in workers(model):
        assert _mapping(worker.spec.get("logging")).get("driver") == "none", worker.name
        assert set(environment(worker)) <= ALLOWED_ENV, worker.name
        assert "env_file" not in worker.spec, worker.name
        assert "secrets" not in worker.spec, worker.name


@then("every sandbox worker mounts its own tmpfs socket volume and the plugin suites read-only")
def worker_mounts(model: ComposeModel, volumes: Mapping[str, object]) -> None:
    sockets: list[str] = []
    for worker in workers(model):
        found = mounts(worker)
        own = [source for source, target, mode in found if target == "/sock" and mode == "rw"]
        assert len(own) == 1, worker.name
        options = _mapping(_mapping(volumes.get(own[0])).get("driver_opts"))
        assert options.get("type") == "tmpfs", own[0]
        assert "size=1m" in str(options.get("o")), own[0]
        sockets.append(own[0])
        suites = [mode for _, target, mode in found if target == SUITES]
        if INTERPRETER.fullmatch(worker.name):
            assert len(found) == 1, f"{worker.name} mounts nothing but its socket"
            continue
        assert suites == ["ro"], worker.name
        assert len(found) == 2, f"{worker.name} mounts nothing else"
    assert len(set(sockets)) == len(sockets), "every worker has a socket volume of its own"


@then("the two interpreter workers are sandbox workers that mount their socket volume only")
def interpreter_workers(model: ComposeModel, repo: Path) -> None:
    found = [w for w in workers(model) if INTERPRETER.fullmatch(w.name)]
    assert len(found) == 2
    assert all([target for _, target, _ in mounts(w)] == ["/sock"] for w in found)
    override = _mapping(yaml.safe_load((repo / "compose.runc.yaml").read_text()))
    under_runc = _mapping(override.get("services"))
    for worker in workers(model):
        assert _mapping(under_runc.get(worker.name)).get("runtime") == "runc", worker.name


@then("only the sandbox pool mounts the socket volumes")
def pool_mounts(model: ComposeModel) -> None:
    sockets = {
        source for w in workers(model) for source, target, _ in mounts(w) if target == "/sock"
    }
    for name, service in model.services.items():
        if WORKER.fullmatch(name):
            continue
        shared = {source for source, _, _ in mounts(service)} & sockets
        assert not shared or name == POOL, f"{name} mounts {shared}"
    assert {source for source, _, _ in mounts(model.services[POOL])} == sockets


@then("env, the rollout and control reach the sandbox pool")
def callers_reach_pool(model: ComposeModel) -> None:
    pool = model.services[POOL]
    pool_networks = networks_of(pool)
    for name in ("env", "rollout", "control"):
        assert networks_of(model.services[name]) & pool_networks, name
    for name in ("env", "rollout"):
        assert environment(model.services[name])["HABITAT_SANDBOX_URL"] == f"http://{POOL}:8080"
    services = environment(model.services["control"])["HABITAT_SERVICES"].split(",")
    assert f"sandbox=http://{POOL}:8080" in services
    hosts = [str(h) for h in _items(model.services["rollout"].spec.get("extra_hosts"))]
    assert f"{POOL}:{address(pool, 'sandbox')}" in hosts, "the rollout finds the pool by address"


@then(
    "learn reaches the sandbox pool, which names the interpreter workers' sockets apart from "
    "the pool's"
)
def learn_reaches_pool(model: ComposeModel) -> None:
    pool, learn = model.services[POOL], model.services["learn"]
    assert networks_of(learn) & networks_of(pool) == {"sandbox"}
    assert environment(learn)["HABITAT_SANDBOX_URL"] == f"http://{POOL}:8080"

    def named(variable: str) -> set[str]:
        return {str(Path(p).parent) for p in environment(pool)[variable].split(",")}

    def mounted(pattern: re.Pattern[str], inverse: bool = False) -> set[str]:
        sockets = {
            source
            for w in workers(model)
            if bool(pattern.fullmatch(w.name)) != inverse
            for source, target, _ in mounts(w)
            if target == "/sock"
        }
        return {target for source, target, _ in mounts(pool) if source in sockets}

    assert named("HABITAT_SANDBOX_INTERPRETERS") == mounted(INTERPRETER)
    assert named("HABITAT_SANDBOX_POOL") == mounted(INTERPRETER, inverse=True)
    assert len(named("HABITAT_SANDBOX_INTERPRETERS")) == 2
    assert not named("HABITAT_SANDBOX_INTERPRETERS") & named("HABITAT_SANDBOX_POOL")


# --- B075.1 ---------------------------------------------------------------------------------


@then("the scripted model runs only in the test profile")
def scripted_profile(model: ComposeModel) -> None:
    assert SCRIPTED in model.services
    assert list(_items(model.services[SCRIPTED].spec.get("profiles"))) == ["test"]


@then("it shares a network only with agentgateway")
def scripted_network(model: ComposeModel) -> None:
    own = networks_of(model.services[SCRIPTED])
    assert own
    for name, service in model.services.items():
        if name in (SCRIPTED, "agentgateway", "ollama"):
            continue
        assert not (networks_of(service) & own), f"{name} shares a network with the scripted model"
    assert own <= networks_of(model.services["agentgateway"])


OFFLINE_PROFILES = ("test", "stub")


def backends_of(routes: object) -> frozenset[str]:
    return frozenset(str(_mapping(route).get("backend")) for route in _mapping(routes).values())


def profile_backends(repo: Path) -> list[tuple[Path, str, frozenset[str]]]:
    """Every workspace's profiles with the backends their roles route to."""
    return [
        (models, str(profile), backends_of(routes))
        for root in ("examples", "fixtures", "templates")
        for models in sorted((repo / root).glob("*/models.yaml"))
        for profile, routes in _mapping(
            _mapping(yaml.safe_load(models.read_text())).get("profiles")
        ).items()
    ]


@then("in every workspace the test and stub profiles route every role to the fake backend")
def offline_profiles_on_fake(repo: Path) -> None:
    found = profile_backends(repo)
    for name in OFFLINE_PROFILES:
        assert any(profile == name for _, profile, _ in found), f"no workspace has {name}"
    for models, profile, backends in found:
        if profile in OFFLINE_PROFILES:
            assert backends == {"fake"}, f"{models}: profile {profile} routes to {sorted(backends)}"


@then("in every workspace no other profile routes a role to the fake backend")
def fake_only_offline(repo: Path) -> None:
    for models, profile, backends in profile_backends(repo):
        if profile not in OFFLINE_PROFILES:
            assert "fake" not in backends, f"{models}: profile {profile} routes to fake"


# --- B083.12 --------------------------------------------------------------------------------


@then("control is on the models network")
def control_on_models(model: ComposeModel) -> None:
    assert "models" in networks_of(model.services["control"])
    assert _mapping(model.networks.get("models")).get("internal") is True


@then("control resolves agentgateway to the gateway's fixed address on the models network")
def control_gateway_address(model: ComposeModel) -> None:
    gateway = address(model.services["agentgateway"], "models")
    hosts = [str(h) for h in _items(model.services["control"].spec.get("extra_hosts"))]
    assert f"agentgateway:{gateway}" in hosts, "control's model calls never cross telemetry"
    assert environment(model.services["control"])["HABITAT_GATEWAY_URL"] == (
        "http://agentgateway:4000"
    )


# --- B097.6 to B097.9 (design note 097) -------------------------------------------------------

JUDGING = "judging"


def subnet(model: ComposeModel, network: str) -> str:
    configs = _items(_mapping(_mapping(model.networks.get(network)).get("ipam")).get("config"))
    (found,) = [str(_mapping(c).get("subnet")) for c in configs]
    return found


@then(
    "only the grader and agentgateway are on the judging network, which is internal with a "
    "fixed subnet"
)
def judging_network(model: ComposeModel) -> None:
    assert on(model, JUDGING) == {"grader", "agentgateway"}
    assert _mapping(model.networks.get(JUDGING)).get("internal") is True
    assert subnet(model, JUDGING) == "${HABITAT_SUBNET_PREFIX:-10.231}.7.0/24"


@then("the grader resolves agentgateway to the gateway's fixed address on the judging network")
def grader_gateway_address(model: ComposeModel) -> None:
    gateway = address(model.services["agentgateway"], JUDGING)
    assert gateway == "${HABITAT_SUBNET_PREFIX:-10.231}.7.10"
    hosts = [str(h) for h in _items(model.services["grader"].spec.get("extra_hosts"))]
    assert hosts == [f"agentgateway:{gateway}"], hosts


@then("gateway-config renders the gateway with the judging network's subnet")
def renders_judging(model: ComposeModel) -> None:
    found = environment(model.services["gateway-config"])
    assert found["HABITAT_JUDGING_CIDR"] == subnet(model, JUDGING)


@then(
    "no service, network or volume of any profile names Langfuse, and no other compose file "
    "is included"
)
def no_langfuse(repo: Path) -> None:
    """The file as written, every profile's services included: nothing is filtered out."""
    document = _mapping(yaml.safe_load((repo / "compose.yaml").read_text()))
    assert "include" not in document
    for section in ("services", "networks", "volumes", "secrets"):
        named = [name for name in _mapping(document.get(section)) if "langfuse" in str(name)]
        assert not named, (section, named)
    for name, service in _mapping(document.get("services")).items():
        spec = _mapping(service)
        networks = spec.get("networks")
        joined = list(_mapping(networks)) if isinstance(networks, Mapping) else _items(networks)
        assert not [n for n in joined if "langfuse" in str(n)], name
        assert "langfuse" not in str(spec.get("image", "")), name
        assert not [d for d in _mapping(spec.get("depends_on")) if "langfuse" in str(d)], name
    assert not (repo / "langfuse" / "compose.yaml").exists()


@then("no service is given a profile named observability")
def no_observability_profile(repo: Path) -> None:
    document = _mapping(yaml.safe_load((repo / "compose.yaml").read_text()))
    for name, service in _mapping(document.get("services")).items():
        assert "observability" not in _items(_mapping(service).get("profiles")), name


@then("the collector's default configuration has no Langfuse exporter and no advisory pipeline")
def collector_default(repo: Path) -> None:
    config = _mapping(yaml.safe_load((repo / "collector" / "config.yaml").read_text()))
    assert not [name for name in _mapping(config.get("exporters")) if "langfuse" in name]
    pipelines = _mapping(_mapping(config.get("service")).get("pipelines"))
    assert "traces/advisory" not in pipelines
    assert not [name for name in pipelines if "langfuse" in name]
    command = _mapping(
        _mapping(yaml.safe_load((repo / "compose.yaml").read_text())).get("services")
    )["otel-collector"]
    assert _mapping(command).get("command") == ["--config=/etc/otelcol/config.yaml"]


@then(
    "the Langfuse pipeline is an optional file with the sealed filter, the episode as its "
    "session and its exporter"
)
def langfuse_pipeline(repo: Path) -> None:
    found = _mapping(
        yaml.safe_load((repo / "collector" / "pipelines" / "langfuse.yaml").read_text())
    )
    pipeline = _mapping(
        _mapping(_mapping(found.get("service")).get("pipelines")).get("traces/langfuse")
    )
    processors = [str(p) for p in _items(pipeline.get("processors"))]
    assert processors.index("filter/sealed") < processors.index("transform/langfuse")
    assert processors.index("filter/sealed") < processors.index("batch")
    assert _items(pipeline.get("exporters")) == ["otlphttp/langfuse"]
    statements = _items(
        _mapping(
            _items(
                _mapping(_mapping(found.get("processors")).get("transform/langfuse")).get(
                    "trace_statements"
                )
            )[0]
        ).get("statements")
    )
    assert statements == [
        'set(attributes["session.id"], attributes["habitat.episode"]) '
        'where attributes["habitat.episode"] != nil'
    ]
    assert "otlphttp/langfuse" in _mapping(found.get("exporters"))
    # The sealed filter itself is the default configuration's: one definition.
    assert "filter/sealed" not in _mapping(found.get("processors"))


@then("no workspace switches the Langfuse pipeline on or links a Langfuse")
def workspaces_off(repo: Path) -> None:
    files = [
        repo / "examples" / "commerce-demo" / "telemetry.yaml",
        repo / "fixtures" / "library-desk" / "telemetry.yaml",
        repo / "templates" / "scaffold" / "telemetry.yaml",
    ]
    for path in files:
        found = _mapping(yaml.safe_load(path.read_text()))
        assert _mapping(found.get("pipelines")).get("langfuse") in (None, False), path
        assert not _mapping(found.get("links")).get("langfuse"), path


@then("the Makefile has no target that needs a Langfuse")
def makefile_targets(repo: Path) -> None:
    targets = [
        line.split(":", 1)[0]
        for line in (repo / "Makefile").read_text().splitlines()
        if re.match(r"^[a-zA-Z0-9_-]+:.*## ", line)
    ]
    assert "judges-push" not in targets
    assert "judges-pull" not in targets
    described = [
        line
        for line in (repo / "Makefile").read_text().splitlines()
        if re.match(r"^[a-zA-Z0-9_-]+:.*## ", line) and "langfuse" in line.lower()
    ]
    assert not described, described


@then("control's environment sets HABITAT_JUDGES to off unless the shell sets it")
def judges_off(model: ComposeModel) -> None:
    assert environment(model.services["control"])["HABITAT_JUDGES"] == "${HABITAT_JUDGES:-off}"


@then("control's LANGFUSE_URL is the shell's, and names no service of the stack")
def langfuse_url(model: ComposeModel) -> None:
    assert environment(model.services["control"])["LANGFUSE_URL"] == "${LANGFUSE_URL:-}"


@then("control takes the Langfuse project keys from the shell")
def langfuse_keys(model: ComposeModel) -> None:
    found = environment(model.services["control"])
    for name in ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        assert found[name] == f"${{{name}:-}}", found.get(name)


def published(service: Service) -> set[int]:
    """The host ports a service publishes: `host:port`, `ip:host:port` and ranges."""
    found: set[int] = set()
    for entry in _items(service.spec.get("ports")):
        parts = str(entry).split("/")[0].split(":")
        host = parts[-2] if len(parts) >= 2 else parts[-1]
        first, _, last = host.partition("-")
        found.update(range(int(first), int(last or first) + 1))
    return found


@then("no server port in the reference workspace's models is a host port compose publishes")
def tunnel_ports_free(model: ComposeModel, repo: Path) -> None:
    # Design note 124, amendment §3: the tunnel listens on the Mac's loopback at each server's
    # port; a port compose publishes there (the live floors' 8090 to 8094) would refuse it.
    models = yaml.safe_load((repo / "examples/commerce-demo/models.yaml").read_text())
    ports = {
        int(server["port"])
        for backend in _mapping(models.get("backends")).values()
        if (server := _mapping(_mapping(backend).get("server"))).get("port") is not None
    }
    taken = set().union(*(published(s) for s in model.services.values()))
    assert ports
    assert not ports & taken, sorted(ports & taken)


# --- B130.7 ---------------------------------------------------------------------------------


@then("the gateway configuration renders its keys for 168 hours")
def keys_for_a_week(model: ComposeModel) -> None:
    assert "--hours=168" in command(model.services["gateway-config"])


# --- B160.5 ---------------------------------------------------------------------------------

HARNESS_SERVERS = {
    "dataset-interactions": "interactions",
    "dataset-traces": "traces",
    "dataset-metrics": "metrics",
    "dataset-memory": "memory",
    # Design note 163 §7: the `adapters` server, behind the same gateway; its target admits the
    # intake key alone (B163.11), so it is on this network as the four are.
    "dataset-adapters": "adapters",
}


def secrets_of(service: Service) -> set[str]:
    return {str(item) for item in _items(service.spec.get("secrets"))}


@then(
    "only agentgateway, the harness's four servers and the adapters server are on the harness "
    "network, which is internal"
)
def harness_network(model: ComposeModel) -> None:
    assert on(model, "harness") == {"agentgateway", *HARNESS_SERVERS}
    assert _mapping(model.networks.get("harness")).get("internal") is True
    for name, served in HARNESS_SERVERS.items():
        service = model.services[name]
        assert command(service) == ["serve", served]
        # `core` beside it for the database, and nothing else; the `adapters` server also
        # reaches the sandbox pool, where an agent's adapter runs (design note 163 §9), on a
        # network of the two alone.
        beside = {"intake-sandbox"} if served == "adapters" else set[str]()
        assert networks_of(service) == {"core", "harness", *beside}, name
    assert on(model, "intake-sandbox") == {"dataset-adapters", POOL}
    assert _mapping(model.networks.get("intake-sandbox")).get("internal") is True


@then(
    "every harness server holds the harness-token secret and reads it as the gateway's credential"
)
def harness_credential(model: ComposeModel) -> None:
    """Stage B (B160.30): the harness's own credential, and never the env runtime's."""
    for name in HARNESS_SERVERS:
        service = model.services[name]
        assert "harness-token" in secrets_of(service), name
        assert "gateway-token" not in secrets_of(service), name
        assert environment(service)["HABITAT_GATEWAY_TOKEN_FILE"] == "/run/secrets/harness-token"


@then(
    "each of them has a fixed address of its own on it, so a restarted server is found where it was"
)
def harness_addresses(model: ComposeModel) -> None:
    """Found on the live stack (note 160, "The build of stage A"): the gateway keeps the
    address a target's name resolved to, and Docker hands a recreated container the next free
    one, so without fixed addresses a target reached another server after a restart."""
    members = sorted(on(model, "harness"))
    found = [address(model.services[name], "harness") for name in members]
    assert len(set(found)) == len(members) == 1 + len(HARNESS_SERVERS)

    def subnets(network: Mapping[str, object]) -> list[str]:
        configs = _items(_mapping(network.get("ipam")).get("config"))
        return [str(_mapping(config).get("subnet")) for config in configs]

    (subnet,) = subnets(model.networks["harness"])
    assert all(one.startswith(subnet.removesuffix("0/24")) for one in found)
    others = [
        s for name, network in model.networks.items() if name != "harness" for s in subnets(network)
    ]
    assert subnet not in others


@then(
    "agentgateway holds the gateway-token secret and the harness-token secret, and the render "
    "names both"
)
def gateway_credential(model: ComposeModel) -> None:
    assert {"gateway-token", "harness-token"} <= secrets_of(model.services["agentgateway"])
    render = environment(model.services["gateway-config"])
    assert render["HABITAT_GATEWAY_TOKEN_PATH"] == "/run/secrets/gateway-token"
    assert render["HABITAT_HARNESS_TOKEN_PATH"] == "/run/secrets/harness-token"


def named_servers(model: ComposeModel, service: str) -> dict[str, str]:
    named = environment(model.services[service])["HABITAT_HARNESS_SERVERS"]
    return dict(item.split("=", 1) for item in named.split(","))


def learn_address(model: ComposeModel) -> str:
    return address(model.services["learn"], "harness-learn")


@then(
    "the gateway's render and control both name the four harness servers and the adapters server "
    "at their addresses, "
    "and the workshop and the lab server at learn's"
)
def harness_named(model: ComposeModel) -> None:
    wanted = {
        **{served: f"http://{name}:8080" for name, served in HARNESS_SERVERS.items()},
        "workshop": f"http://{learn_address(model)}:8080",
        "lab": f"http://{learn_address(model)}:8080",
    }
    for name in ("gateway-config", "control"):
        assert named_servers(model, name) == wanted, name
    control = environment(model.services["control"])
    assert control["HABITAT_GATEWAY_MCP_URL"] == "http://agentgateway:3000/mcp"


@then(
    "only agentgateway and learn are on the harness-learn network, which is internal, each at "
    "a fixed address"
)
def learn_network(model: ComposeModel) -> None:
    """B160.41: the network the gateway calls the workshop back on, apart from `harness`."""
    assert on(model, "harness-learn") == {"agentgateway", "learn"}
    network = _mapping(model.networks.get("harness-learn"))
    assert network.get("internal") is True
    found = [address(model.services[name], "harness-learn") for name in ("agentgateway", "learn")]
    assert len(set(found)) == 2
    (config,) = _items(_mapping(network.get("ipam")).get("config"))
    subnet = str(_mapping(config).get("subnet"))
    assert all(one.startswith(subnet.removesuffix("0/24")) for one in found)
    others = [
        str(_mapping(c).get("subnet"))
        for name, other in model.networks.items()
        if name != "harness-learn"
        for c in _items(_mapping(other.get("ipam")).get("config"))
    ]
    assert subnet not in others


@then(
    "learn holds the harness-token secret, reads it as the gateway's credential and is told "
    "its address there"
)
def learn_locked(model: ComposeModel) -> None:
    learn = model.services["learn"]
    assert secrets_of(learn) == {"harness-token"}
    found = environment(learn)
    assert found["HABITAT_GATEWAY_TOKEN_FILE"] == "/run/secrets/harness-token"
    assert found["HABITAT_HARNESS_HOST"] == learn_address(model)


@then(
    "the render and control name the workshop at that address, and control the harness's listener"
)
def workshop_named(model: ComposeModel) -> None:
    for name in ("gateway-config", "control"):
        assert named_servers(model, name)["workshop"] == f"http://{learn_address(model)}:8080"
    control = environment(model.services["control"])
    assert control["HABITAT_GATEWAY_HARNESS_URL"] == "http://agentgateway:3001/mcp"
    # The learn service's own name resolves on the networks control shares with it; the
    # gateway is given the one address on the network it shares, and no name.
    assert "learn:8080" not in named_servers(model, "gateway-config")["workshop"]


@then("the render and control name the lab server at that address too (B160.73)")
def lab_named(model: ComposeModel) -> None:
    for name in ("gateway-config", "control"):
        assert named_servers(model, name)["lab"] == f"http://{learn_address(model)}:8080"
    assert "learn:8080" not in named_servers(model, "gateway-config")["lab"]


@then("learn shares no network with a harness server")
def learn_apart(model: ComposeModel) -> None:
    learn = networks_of(model.services["learn"])
    for name in HARNESS_SERVERS:
        assert not learn & networks_of(model.services[name]), name
    # It reaches the gateway, which is the way to them.
    assert learn & networks_of(model.services["agentgateway"])


@then("no service's environment names a harness server's MCP address")
def no_own_address(model: ComposeModel) -> None:
    for name, service in model.services.items():
        for variable, value in environment(service).items():
            assert not any(f"{server}:8080/mcp" in value for server in HARNESS_SERVERS), (
                name,
                variable,
            )
