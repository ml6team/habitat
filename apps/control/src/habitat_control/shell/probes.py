"""Collects doctor probes from this machine. Reads environment variable names, never values,
except the few non-secret Habitat settings named below."""

import json
import os
import platform
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

import httpx

from habitat_control.core.doctor import DockerInfo, Failed, OllamaInfo, Probes, ServerInfo

DEFAULT_OLLAMA_URL = "http://localhost:11434"
DEFAULT_GATEWAY_READY_URL = "http://localhost:15021/healthz/ready"
ADC_FILE = Path.home() / ".config" / "gcloud" / "application_default_credentials.json"


def gateway_ready_url(environ: Mapping[str, str]) -> str:
    """B004.10: the gateway's readiness endpoint: as set; else on the host of the gateway the
    process calls (`agentgateway` in the stack); else on this machine's loopback, where the
    stack publishes it."""
    if found := environ.get("HABITAT_GATEWAY_READY_URL"):
        return found
    gateway = environ.get("HABITAT_GATEWAY_URL")
    if gateway:
        parsed = httpx.URL(gateway)
        return str(parsed.copy_with(port=15021, path="/healthz/ready", query=None))
    return DEFAULT_GATEWAY_READY_URL


def env_names(environ: Mapping[str, str]) -> tuple[str, ...]:
    return tuple(sorted(environ.keys()))


def _http(url: str, timeout: float) -> httpx.Response | Failed:
    try:
        return httpx.get(url, timeout=timeout)
    except httpx.TimeoutException:
        return Failed(reason="timeout", detail=f"no answer within {timeout:g} s")
    except httpx.HTTPError as error:
        return Failed(reason="unreachable", detail=type(error).__name__)


def probe_docker(timeout: float) -> DockerInfo | Failed:
    if shutil.which("docker") is None:
        return Failed(reason="unreachable", detail="docker CLI not found")
    try:
        result = subprocess.run(
            ["docker", "info", "--format", "{{json .Runtimes}}"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return Failed(reason="timeout", detail=f"no answer within {timeout:g} s")
    if result.returncode != 0:
        return Failed(reason="unreachable", detail="docker info failed")
    runtimes = json.loads(result.stdout or "{}")
    return DockerInfo(runtimes=tuple(sorted(runtimes)))


def probe_ollama(url: str, timeout: float) -> OllamaInfo | Failed:
    response = _http(f"{url.rstrip('/')}/api/tags", timeout)
    if isinstance(response, Failed):
        return response
    if response.status_code != 200:
        return Failed(reason="error", detail=f"HTTP {response.status_code}")
    models = response.json().get("models", [])
    return OllamaInfo(models=tuple(sorted(str(m.get("name", "")) for m in models)))


def probe_server(url: str, timeout: float) -> ServerInfo | Failed:
    """An OpenAI-compatible server's `GET /models` (design note 124, amendment §4)."""
    response = _http(f"{url.rstrip('/')}/models", timeout)
    if isinstance(response, Failed):
        return response
    if response.status_code != 200:
        return Failed(reason="error", detail=f"HTTP {response.status_code}")
    try:
        listed = response.json().get("data", [])
    except ValueError:
        return Failed(reason="error", detail="not a model list")
    return ServerInfo(models=tuple(sorted(str(m.get("id", "")) for m in listed)))


def probe_gateway(url: str, timeout: float) -> Literal["ready"] | Failed:
    response = _http(url, timeout)
    if isinstance(response, Failed):
        return response
    return (
        "ready"
        if response.status_code == 200
        else Failed(reason="error", detail=f"HTTP {response.status_code}")
    )


def dotenv_files(cwd: Path) -> tuple[str, ...]:
    """`.env` files from cwd up to the repository root, which tau2's load_dotenv would find."""
    found: list[str] = []
    for folder in (cwd, *cwd.parents):
        if (folder / ".env").is_file():
            found.append(str((folder / ".env").relative_to(folder.parent)))
        if (folder / ".git").exists():
            break
    return tuple(found)


def writable(folder: Path) -> bool:
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def _version(command: str) -> str | None:
    if shutil.which(command) is None:
        return None
    result = subprocess.run(
        [command, "--version"], capture_output=True, text=True, timeout=5, check=False
    )
    return result.stdout.strip() or None


def in_container() -> bool:
    return Path("/.dockerenv").exists()


def collect(
    environ: Mapping[str, str],
    *,
    cwd: Path,
    data_dir: Path,
    timeout: float = 2.0,
    servers: Mapping[str, str] | None = None,
) -> Probes:
    """`servers` are the server backends to probe and their URLs (`Needs.server_urls`)."""
    web_dir = Path(environ.get("HABITAT_WEB_DIR", "web/out"))
    tau_dir = environ.get("TAU2_DATA_DIR")
    return Probes(
        python=platform.python_version(),
        system=platform.system(),
        machine=platform.machine(),
        in_container=in_container(),
        data_dir_writable=writable(data_dir),
        docker=probe_docker(timeout),
        ollama=probe_ollama(environ.get("HABITAT_OLLAMA_URL", DEFAULT_OLLAMA_URL), timeout),
        gateway=probe_gateway(gateway_ready_url(environ), timeout),
        env_names=env_names(environ),
        dotenv_files=dotenv_files(cwd),
        google_project="GOOGLE_CLOUD_PROJECT" in environ,
        google_adc=ADC_FILE.is_file(),
        web_export=(web_dir / "index.html").is_file(),
        node=_version("node"),
        pnpm=_version("pnpm"),
        tau_data=None if tau_dir is None else os.access(tau_dir, os.R_OK),
        servers={b: probe_server(url, timeout) for b, url in sorted((servers or {}).items())},
    )


def default_data_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("HABITAT_DATA_DIR", "runs"))


__all__ = ["collect", "default_data_dir", "env_names"]
