"""The contract run's shell (design note 087): the documented contracts and the probes'
prompts from files, the prerequisites, a gateway of the run's own in Docker (or a running
one), the calls, and what the run leaves in `runs/contracts/<run>/`."""

import io
import json
import shutil
import subprocess
import tarfile
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import httpx
import yaml
from habitat_core.gateway import GatewayPlan, render
from habitat_core.judging import Rubric
from habitat_core.problems import Problems
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control.core import contracts as core
from habitat_control.shell import gateway as gateway_shell
from habitat_control.shell.judges import read_rubrics
from habitat_control.shell.persons import read_personas

READY_SECONDS = 30.0
CALL_TIMEOUT = httpx.Timeout(300.0, connect=10.0)
# The collector writes the gateway's spans to a file the run copies out (note 088's second
# source, and the check of its attribute names).
COLLECTOR_CONFIG: dict[str, object] = {
    "receivers": {"otlp": {"protocols": {"grpc": {"endpoint": "0.0.0.0:4317"}}}},
    "processors": {"batch": {"timeout": "1s"}},
    "exporters": {"file/traces": {"path": "/out/traces.jsonl"}},
    "service": {
        "pipelines": {
            "traces": {"receivers": ["otlp"], "processors": ["batch"], "exporters": ["file/traces"]}
        }
    },
}


def load_contracts(path: Path) -> core.Contracts:
    return core.Contracts.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_prompts() -> core.ProbePrompts:
    text = (resources.files("habitat_control") / "contracts" / "prompts.json").read_text(
        encoding="utf-8"
    )
    return core.ProbePrompts.model_validate_json(text)


def repository_of(root: Path) -> Path:
    """The checkout that holds a workspace: the nearest parent with `compose.yaml`."""
    for parent in (root.resolve(), *root.resolve().parents):
        if (parent / "compose.yaml").is_file() and (parent / "gateway").is_dir():
            return parent
    raise FileNotFoundError(f"no repository checkout above {root}")


def plan_probes(
    workspace: Workspace, root: Path, profile: str, prompts: core.ProbePrompts
) -> core.ProbePlan | Problems:
    rubrics = read_rubrics(root, workspace)
    personas = read_personas(root, workspace)
    found: dict[str, Rubric] = (
        {r.name: r for r in rubrics.rubrics}
        if rubrics is not None and not isinstance(rubrics, tuple)
        else {}
    )
    return core.probes(
        workspace,
        profile,
        prompts,
        found,
        personas.personas if personas is not None else (),
    )


def _docker_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def prerequisites(environ: Mapping[str, str]) -> tuple[str, ...]:
    """What the run lacks on this machine (B087.1)."""
    named = bool(environ.get("HABITAT_CONTRACT_GATEWAY_URL"))
    return core.missing(
        environ,
        credentials=Path(core.credentials_path(environ)).expanduser().is_file(),
        docker=named or _docker_running(),
    )


# --- The gateway -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Gateway:
    url: str
    keys: Mapping[str, str]


def _docker(*args: str) -> str:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=True).stdout


def _images(repo: Path) -> tuple[str, str]:
    """The pinned agentgateway and collector images, from `compose.yaml` (one pin)."""
    services = yaml.safe_load((repo / "compose.yaml").read_text(encoding="utf-8"))["services"]
    return str(services["agentgateway"]["image"]), str(services["otel-collector"]["image"])


def _credentials_tar(source: Path, step: core.CopyCredentials) -> bytes:
    """The credentials as a one-file archive owned by the gateway's user, read-only, so
    `docker cp` places them without a shell in the image (B087.7)."""
    data = source.expanduser().read_bytes()
    info = tarfile.TarInfo(step.target.lstrip("/"))
    info.size = len(data)
    info.uid = info.gid = step.uid
    info.mode = step.mode
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _render(
    workspace: Workspace, root: Path, environ: Mapping[str, str], collector: str, run: str
) -> tuple[str, dict[str, str]]:
    lock = gateway_shell.read_tool_lock(root, workspace)
    if isinstance(lock, tuple):
        raise RuntimeError("; ".join(p.render() for p in lock))
    keys = gateway_shell.generate_keys(workspace)
    plan = gateway_shell.build_plan(
        workspace,
        profile="fast",
        run=run,
        keys=keys,
        environ={
            "GOOGLE_CLOUD_PROJECT": environ["GOOGLE_CLOUD_PROJECT"],
            # The run sends no tool calls; the MCP targets must name some runtime.
            "HABITAT_ENV_URL": "http://127.0.0.1:9",
            "HABITAT_COLLECTOR": f"{collector}:4317",
        },
        lifetime=timedelta(hours=2),
        now=datetime.now(UTC),
        tools=lock,
    )
    if not isinstance(plan, GatewayPlan):
        raise RuntimeError("; ".join(p.render() for p in plan))
    return render(plan), keys


@contextmanager
def standalone_gateway(
    workspace: Workspace, root: Path, environ: Mapping[str, str], out: Path
) -> Generator[Gateway]:
    """The pinned agentgateway and a collector in Docker, removed at the end; the gateway's
    spans are copied to `out/traces.jsonl` first."""
    tag = uuid.uuid4().hex[:8]
    names = core.gateway_names(tag)
    gateway_image, collector_image = _images(repository_of(root))
    config, keys = _render(workspace, root, environ, names.collector, f"contracts-{tag}")
    files = {
        "config": config,
        "collector_config": yaml.safe_dump(COLLECTOR_CONFIG, sort_keys=False),
    }
    credentials = Path(core.credentials_path(environ)).expanduser()
    steps = core.gateway_commands(
        tag=tag,
        gateway_image=gateway_image,
        collector_image=collector_image,
        credentials=str(credentials),
    )
    staging = out / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    try:
        for step in steps:
            match step:
                case core.Docker(args=args):
                    _docker(*args)
                case core.CopyFile(container=container, source=source, target=target):
                    path = staging / Path(target).name
                    path.write_text(files[source], encoding="utf-8")
                    _docker("cp", str(path), f"{container}:{target}")
                case core.CopyCredentials():
                    # `-a` keeps the archive's owner: without it the file is root's,
                    # and mode 0400 would hide it from the gateway's user.
                    subprocess.run(
                        ["docker", "cp", "-a", "-", f"{step.container}:/"],
                        input=_credentials_tar(credentials, step),
                        capture_output=True,
                        check=True,
                    )
        port = _docker("port", names.gateway, "4000").strip().splitlines()[0].rsplit(":", 1)[1]
        ready = _docker("port", names.gateway, "15021").strip().splitlines()[0].rsplit(":", 1)[1]
        _wait_ready(f"http://127.0.0.1:{ready}/healthz/ready", names.gateway)
        yield Gateway(url=f"http://127.0.0.1:{port}", keys=keys)
    finally:
        time.sleep(2.0)  # the collector's batch, before its file is read
        subprocess.run(
            ["docker", "cp", f"{names.collector}:/out/traces.jsonl", str(out / "traces.jsonl")],
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["docker", "rm", "-f", names.gateway, names.collector], capture_output=True, check=False
        )
        subprocess.run(["docker", "network", "rm", names.network], capture_output=True, check=False)
        subprocess.run(["docker", "volume", "rm", names.volume], capture_output=True, check=False)
        shutil.rmtree(staging, ignore_errors=True)


def _wait_ready(url: str, container: str) -> None:
    deadline = time.monotonic() + READY_SECONDS
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    logs = subprocess.run(
        ["docker", "logs", container], capture_output=True, text=True, check=False
    )
    raise RuntimeError(f"agentgateway did not become ready:\n{(logs.stdout + logs.stderr)[-2000:]}")


@contextmanager
def named_gateway(environ: Mapping[str, str]) -> Generator[Gateway]:
    keys = json.loads(Path(environ["HABITAT_CONTRACT_KEYS"]).read_text(encoding="utf-8"))
    yield Gateway(url=environ["HABITAT_CONTRACT_GATEWAY_URL"].rstrip("/"), keys=keys)


# --- The calls and the run -------------------------------------------------------------------


def sender(gateway: Gateway, client: httpx.Client) -> core.Send:
    def send(probe: core.Probe) -> core.Reply:
        key = gateway.keys.get(probe.role, "")
        started = time.monotonic()
        try:
            response = client.post(
                f"{gateway.url}/v1/chat/completions",
                json=probe.body(),
                headers={"authorization": f"Bearer {key}"},
            )
        except httpx.HTTPError as error:
            return core.Reply(
                status=599,
                body={"error": {"message": f"unreachable: {type(error).__name__}"}},
                seconds=time.monotonic() - started,
            )
        seconds = time.monotonic() - started
        try:
            body: object = response.json()
        except ValueError:
            body = {"error": {"message": response.text[:300]}}
        return core.Reply.model_validate(
            {"status": response.status_code, "body": body, "seconds": seconds}
        )

    return send


def write_run(run: core.ContractRun, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = (json.dumps(r, sort_keys=True) for r in run.records)
    (out / "calls.jsonl").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    responses = (json.dumps(r, sort_keys=True) for r in run.responses)
    (out / "responses.jsonl").write_text(
        "".join(f"{line}\n" for line in responses), encoding="utf-8"
    )
    (out / "report.md").write_text(core.report(run), encoding="utf-8")


def run_directory(root: Path, environ: Mapping[str, str]) -> Path:
    named = environ.get("HABITAT_CONTRACT_OUT")
    if named:
        return Path(named)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return repository_of(root) / "runs" / "contracts" / stamp


def contract_run(
    root: Path,
    environ: Mapping[str, str],
    *,
    contracts: core.Contracts,
    prompts: core.ProbePrompts,
    profile: str = "fast",
) -> core.ContractRun:
    """Every probe once, under the cap, through a gateway of the run's own or a named one."""
    workspace = load_workspace(root)
    if not isinstance(workspace, Workspace):
        raise RuntimeError("; ".join(p.render() for p in workspace))
    planned = plan_probes(workspace, root, profile, prompts)
    if not isinstance(planned, core.ProbePlan):
        raise RuntimeError("; ".join(p.render() for p in planned))
    cap = float(environ.get("HABITAT_CONTRACT_CAP_USD", core.DEFAULT_CAP))
    out = run_directory(root, environ)
    out.mkdir(parents=True, exist_ok=True)
    opened = (
        named_gateway(environ)
        if environ.get("HABITAT_CONTRACT_GATEWAY_URL")
        else standalone_gateway(workspace, root, environ, out)
    )
    with opened as gateway, httpx.Client(timeout=CALL_TIMEOUT) as client:
        run = core.run_probes(
            planned.probes,
            sender(gateway, client),
            prices=workspace.prices,
            contracts=contracts,
            cap=cap,
            prompts=prompts,
        )
    write_run(run, out)
    return run
