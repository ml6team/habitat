"""A small supervisor for the local apps, and typed clients for them (design note 016).

`habitat up` starts the env runtime, the rollout worker and the grader with `uv run`,
waits for their health checks, and records where they listen in `services.json`. The
sealed-session token goes to the env runtime and the grader only, never to that file.
"""

import os
import secrets
import signal
import subprocess
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict

APPS: Final = {
    # The sandbox runner (design note 026) runs on the host, where the Docker CLI is.
    "sandbox": ("habitat_sandbox.api:create_app_from_environ", 8084),
    "env": ("habitat_env.api:create_app_from_environ", 8081),
    "rollout": ("habitat_rollout.api:create_app", 8082),
    "grader": ("habitat_grader.api:create_app_from_environ", 8083),
}
SEALED_HOLDERS: Final = ("env", "grader")
# Design note 069: `HABITAT_PORT_BASE=18600` puts the apps on 18601 to 18604, so a second
# set of native services (another worktree, a stub gate) does not collide with the first.
PORT_BASE_ENV: Final = "HABITAT_PORT_BASE"
DEFAULT_BASE: Final = 8080


def port_of(name: str, environ: Mapping[str, str]) -> int:
    base = environ.get(PORT_BASE_ENV, "").strip()
    return APPS[name][1] - DEFAULT_BASE + (int(base) if base else DEFAULT_BASE)


EXTRAS: Final = {"sandbox": ("--extra", "runner")}
HASH_SEED: Final = "0"


class Service(BaseModel):
    model_config = ConfigDict(frozen=True)

    url: str
    pid: int


class Registry(BaseModel):
    model_config = ConfigDict(frozen=True)

    workspace: str
    services: dict[str, Service]


class ServiceError(Exception):
    pass


class ServicesDownError(ServiceError):
    """The apps do not answer: a temporary condition, so a job exits 75 (B037.13)."""


def repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "apps").is_dir() and (parent / "packages").is_dir():
            return parent
    raise ServiceError("cannot find the repository root from the control app")


def registry_path(data_dir: Path) -> Path:
    return data_dir / "dev" / "services.json"


def read_registry(data_dir: Path) -> Registry | None:
    path = registry_path(data_dir)
    if not path.is_file():
        return None
    return Registry.model_validate_json(path.read_text(encoding="utf-8"))


def healthy(url: str) -> bool:
    try:
        return httpx.get(f"{url}/healthz", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _environment(
    name: str,
    workspace: Path,
    token: str,
    environ: Mapping[str, str],
    root: Path,
    data_dir: Path,
    exposed: bool = False,
    suites: Path | None = None,
) -> dict[str, str]:
    env = {
        **environ,
        "HABITAT_WORKSPACE": str(workspace),
        "PYTHON_DOTENV_DISABLED": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        # The grader replays in another process and compares results byte for byte; a pinned
        # hash seed keeps any tool output that iterates a set in the same order everywhere.
        "PYTHONHASHSEED": HASH_SEED,
    }
    vendored = root / ".vendor" / "tau2-bench" / "data"
    if "TAU2_DATA_DIR" not in env and vendored.is_dir():
        env["TAU2_DATA_DIR"] = str(vendored)
    env.pop("HABITAT_SEALED_TOKEN", None)
    env.pop("VIRTUAL_ENV", None)
    if name in SEALED_HOLDERS:
        env["HABITAT_SEALED_TOKEN"] = token
    if name == "grader":
        # Sealed archives stay with the grader; the control API never serves this folder.
        env["HABITAT_SEALED_DIR"] = str(data_dir / "sealed")
    env.pop("HABITAT_ENV_ALLOW_EXPOSED", None)
    env.pop("HABITAT_SANDBOX_SUITES", None)
    if name == "sandbox" and suites is not None:
        # Design note 052: the workspace's plugin suites, mounted read-only for tests.
        env["HABITAT_SANDBOX_SUITES"] = str(suites)
    if name == "rollout":
        # Design note 051: plugin hooks run in the sandbox runner, never in the rollout.
        env["HABITAT_SANDBOX_URL"] = f"http://127.0.0.1:{port_of('sandbox', environ)}"
    if name == "env":
        env["HABITAT_SANDBOX_URL"] = f"http://127.0.0.1:{port_of('sandbox', environ)}"
        if exposed:
            # Principle 2's exposed arm only (design note 028): hooks' writes may land.
            env["HABITAT_ENV_ALLOW_EXPOSED"] = "1"
    return env


def start(
    workspace: Path,
    data_dir: Path,
    environ: Mapping[str, str],
    wait: float = 180,
    exposed: bool = False,
    suites: Path | None = None,
) -> Registry:
    root = repo_root()
    logs = data_dir / "dev" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    services: dict[str, Service] = {}
    processes: dict[str, subprocess.Popen[bytes]] = {}
    for name, (factory, _) in APPS.items():
        port = port_of(name, environ)
        url = f"http://127.0.0.1:{port}"
        if healthy(url):
            raise ServiceError(f"something already answers on {url}: run `habitat down` first")
        command = [
            "uv", "run", "--frozen", "--project", str(root / "apps" / name), *EXTRAS.get(name, ()),
            "uvicorn", "--factory", factory, "--host", "127.0.0.1", "--port", str(port),
            "--log-level", "warning",
            # Note 069: clients drop idle connections before the server does, so a reused
            # connection is never one the server closed a moment earlier.
            "--timeout-keep-alive", "120",
        ]  # fmt: skip
        with (logs / f"{name}.log").open("ab") as log:
            process = subprocess.Popen(
                command,
                cwd=root,
                env=_environment(name, workspace, token, environ, root, data_dir, exposed, suites),
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        services[name] = Service(url=url, pid=process.pid)
        processes[name] = process
    registry = Registry(workspace=str(workspace), services=services)
    path = registry_path(data_dir)
    path.write_text(registry.model_dump_json(indent=2), encoding="utf-8")
    deadline = time.monotonic() + wait
    pending = set(services)
    while pending and time.monotonic() < deadline:
        pending = {n for n in pending if not healthy(services[n].url)}
        ended = sorted(n for n in pending if processes[n].poll() is not None)
        if ended:
            stop(data_dir)
            raise ServiceError(
                "; ".join(
                    f"{n} ended while starting (exit {processes[n].returncode}): "
                    f"{last_line(logs / f'{n}.log')}"
                    for n in ended
                )
                + f"; see {logs}"
            )
        if pending:
            time.sleep(0.5)
    if pending:
        stop(data_dir)
        raise ServiceError(
            f"not healthy after {wait:.0f}s: {', '.join(sorted(pending))}; see {logs}"
        )
    return registry


def last_line(log: Path) -> str:
    """The last line a service wrote: for a Python traceback, the error itself."""
    lines = [x.strip() for x in log.read_text(encoding="utf-8", errors="replace").splitlines()]
    return next((x for x in reversed(lines) if x), "it wrote nothing")


def stop(data_dir: Path) -> tuple[str, ...]:
    registry = read_registry(data_dir)
    if registry is None:
        return ()
    stopped: list[str] = []
    for name, service in registry.services.items():
        try:
            os.killpg(service.pid, signal.SIGTERM)
            stopped.append(name)
        except ProcessLookupError:
            pass
    registry_path(data_dir).unlink(missing_ok=True)
    return tuple(stopped)


SERVICES_ENV = "HABITAT_SERVICES"


def from_environment(environ: Mapping[str, str]) -> Registry | None:
    """`HABITAT_SERVICES=env=http://env:8080,rollout=...`: the apps' addresses in compose,
    where no `services.json` exists (note 038, B038.3)."""
    value = environ.get(SERVICES_ENV, "").strip()
    if not value:
        return None
    services: dict[str, Service] = {}
    for item in value.split(","):
        name, _, url = item.partition("=")
        if not name.strip() or not url.strip():
            raise ServiceError(f"{SERVICES_ENV} entries are name=url, not {item!r}")
        services[name.strip()] = Service(url=url.strip().rstrip("/"), pid=0)
    return Registry(workspace=environ.get("HABITAT_WORKSPACE", "workspace"), services=services)


def require(data_dir: Path, environ: Mapping[str, str] | None = None) -> Registry:
    """The running services, or a clear instruction to start them (B016.9)."""
    registry = from_environment(os.environ if environ is None else environ)
    if registry is None:
        registry = read_registry(data_dir)
    if registry is None or not all(healthy(s.url) for s in registry.services.values()):
        raise ServicesDownError(
            "the env, rollout and grader services are not running: run `make up` "
            "(Docker Compose) or `habitat up`"
        )
    return registry
