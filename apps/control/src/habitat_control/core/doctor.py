"""`habitat doctor`: probe values in, a report out (design note 004). Pure."""

from collections.abc import Mapping
from typing import Literal

from habitat_core.workspace import Workspace
from pydantic import BaseModel, ConfigDict

Status = Literal["ok", "warn", "fail", "skip"]
ProfileName = Literal["replay", "test", "local", "fast", "cloud", "workstation"]
PROFILES: tuple[ProfileName, ...] = ("replay", "test", "local", "fast", "cloud", "workstation")
GATEWAY_PROFILES = ("local", "fast", "cloud", "workstation")
# tau2 imports audioop, which Python 3.13 removed.
SUPPORTED_PYTHON = ("3.12",)

# Names only: the doctor never receives a value.
PROVIDER_KEY_VARS = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "AZURE_OPENAI_API_KEY",
        "AZURE_API_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "MISTRAL_API_KEY",
        "COHERE_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "TOGETHER_API_KEY",
        "XAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "FIREWORKS_API_KEY",
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
    }
)


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Failed(Frozen):
    reason: Literal["timeout", "unreachable", "error"]
    detail: str = ""


class DockerInfo(Frozen):
    runtimes: tuple[str, ...]


class OllamaInfo(Frozen):
    models: tuple[str, ...]


class ServerInfo(Frozen):
    """What a local server's `GET /models` lists (design note 124, amendment §4)."""

    models: tuple[str, ...]


class Probes(Frozen):
    python: str
    system: str
    machine: str
    in_container: bool
    data_dir_writable: bool
    docker: DockerInfo | Failed
    ollama: OllamaInfo | Failed
    gateway: Literal["ready"] | Failed
    env_names: tuple[str, ...]
    dotenv_files: tuple[str, ...]
    google_project: bool
    google_adc: bool
    web_export: bool
    node: str | None
    pnpm: str | None
    tau_data: bool | None
    # Design note 124, amendment §4: each server backend's answer to `GET /models`.
    servers: dict[str, ServerInfo | Failed] = {}


class ServerNeed(Frozen):
    """A server backend a profile reaches, where it is probed and the models it must list."""

    backend: str
    url: str
    models: tuple[str, ...]


class Needs(Frozen):
    """What a workspace asks of the machine; `profiles` is None when no workspace was given."""

    profiles: tuple[str, ...] | None
    ollama_models: dict[str, tuple[str, ...]]
    servers: dict[str, tuple[ServerNeed, ...]] = {}

    @property
    def server_urls(self) -> dict[str, str]:
        """Every server backend to probe, once."""
        return {n.backend: n.url for needs in self.servers.values() for n in needs}


class Check(Frozen):
    name: str
    status: Status
    reason: str
    remedy: str = ""


class ProfileStatus(Frozen):
    name: str
    runnable: bool
    reasons: tuple[str, ...]


class Report(Frozen):
    checks: tuple[Check, ...]
    sandbox: Literal["gvisor", "runc", "none"]
    profiles: tuple[ProfileStatus, ...]
    exit_code: int


def server_url(
    workspace: Workspace, backend: str, environ: Mapping[str, str], in_container: bool
) -> str:
    """Where a server backend answers (amendment §4): its variable, else compose's default on
    its port; outside a container the host's name for itself is localhost."""
    found = workspace.models.backends[backend]
    port = found.server.port if found.server else None
    configured = environ.get(found.base_url_env) if found.base_url_env else None
    url = (configured or f"http://host.docker.internal:{port}/v1").rstrip("/")
    return url if in_container else url.replace("host.docker.internal", "localhost")


def _servers(
    workspace: Workspace, environ: Mapping[str, str], in_container: bool
) -> dict[str, tuple[ServerNeed, ...]]:
    """B124.18: per profile, each openai_compatible backend with a server that its routes, its
    options and its simulators reach, and the models it must list."""
    models = workspace.models
    found: dict[str, tuple[ServerNeed, ...]] = {}
    for profile, routes in sorted(models.profiles.items()):
        reached = (
            *routes.values(),
            *models.options.get(profile, {}).values(),
            *models.simulators.get(profile, {}).values(),
        )
        backends = sorted(
            {
                r.backend
                for r in reached
                if models.backends[r.backend].kind == "openai_compatible"
                and models.backends[r.backend].server is not None
            }
        )
        if backends:
            found[profile] = tuple(
                ServerNeed(
                    backend=b,
                    url=server_url(workspace, b, environ, in_container),
                    models=tuple(sorted({r.model for r in reached if r.backend == b})),
                )
                for b in backends
            )
    return found


def needs_from_workspace(
    workspace: Workspace, environ: Mapping[str, str] | None = None, in_container: bool = False
) -> Needs:
    """Per profile, the Ollama models its routes, its options and its simulators reach (notes
    124 §5 and 122 §2), and the servers they reach (amendment §4)."""
    ollama_backends = {
        b for b, backend in workspace.models.backends.items() if backend.kind == "ollama"
    }
    models = {
        profile: tuple(
            sorted(
                {
                    r.model
                    for r in (
                        *routes.values(),
                        *workspace.models.options.get(profile, {}).values(),
                        *workspace.models.simulators.get(profile, {}).values(),
                    )
                    if r.backend in ollama_backends
                }
            )
        )
        for profile, routes in workspace.models.profiles.items()
    }
    return Needs(
        profiles=tuple(sorted(workspace.models.profiles)),
        ollama_models=models,
        servers=_servers(workspace, environ or {}, in_container),
    )


def _failure(probe: Failed) -> str:
    return probe.reason + (f": {probe.detail}" if probe.detail else "")


def _has_model(available: tuple[str, ...], wanted: str) -> bool:
    return wanted in available or (":" not in wanted and f"{wanted}:latest" in available)


def _checks(p: Probes) -> tuple[Check, ...]:
    leaked = sorted(PROVIDER_KEY_VARS & set(p.env_names))
    checks = [
        Check(name="python", status="ok", reason=p.python)
        if p.python.rsplit(".", 1)[0] in SUPPORTED_PYTHON
        else Check(
            name="python",
            status="fail",
            reason=f"{p.python} is not 3.12",
            remedy="uv python install 3.12",
        ),
        Check(name="data directory", status="ok", reason="writable")
        if p.data_dir_writable
        else Check(
            name="data directory",
            status="fail",
            reason="not writable",
            remedy="set HABITAT_DATA_DIR to a writable folder",
        ),
        Check(name="keys only in the gateway", status="ok", reason="no provider key visible")
        if not leaked
        else Check(
            name="keys only in the gateway",
            status="fail",
            reason=f"provider key variables visible to the orchestrator: {', '.join(leaked)}",
            remedy="unset them; provider keys belong only in gateway/.env (ADR-004)",
        ),
        Check(name="no .env in the repository", status="ok", reason="none found")
        if not p.dotenv_files
        else Check(
            name="no .env in the repository",
            status="warn",
            reason=f"tau2 loads the nearest .env at import: {', '.join(p.dotenv_files)}",
            remedy="move provider keys to gateway/.env; set PYTHON_DOTENV_DISABLED=1",
        ),
    ]
    match p.docker:
        case DockerInfo(runtimes=runtimes):
            checks.append(Check(name="docker", status="ok", reason="engine reachable"))
            checks.append(
                Check(name="sandbox", status="ok", reason="gVisor (runsc) registered")
                if "runsc" in runtimes
                else Check(
                    name="sandbox",
                    status="warn",
                    reason="no runsc runtime: untrusted code would run under runc",
                    remedy="scripts/colima-gvisor.sh install (ADR-007)",
                )
            )
        case Failed() as failed:
            checks.append(
                Check(
                    name="docker",
                    status="warn",
                    reason=_failure(failed),
                    remedy="start Colima or Docker",
                )
            )
            checks.append(Check(name="sandbox", status="skip", reason="no Docker engine"))
    match p.ollama:
        case OllamaInfo(models=models):
            checks.append(Check(name="ollama", status="ok", reason=f"{len(models)} models"))
        case Failed() as failed:
            checks.append(
                Check(name="ollama", status="warn", reason=_failure(failed), remedy="ollama serve")
            )
    checks.append(
        Check(name="gateway", status="ok", reason="ready")
        if p.gateway == "ready"
        else Check(
            name="gateway",
            status="warn",
            reason=_failure(p.gateway),
            remedy="docker compose up agentgateway",
        )
    )
    checks.append(
        Check(
            name="google cloud", status="ok", reason="project and application default credentials"
        )
        if p.google_project and p.google_adc
        else Check(
            name="google cloud",
            status="warn",
            reason="GOOGLE_CLOUD_PROJECT or application default credentials missing",
            remedy="gcloud auth application-default login",
        )
    )
    checks.append(
        Check(name="frontend", status="ok", reason="built export present")
        if p.web_export
        else Check(
            name="frontend",
            status="warn",
            reason="no built export: replay serves the API only",
            remedy="pnpm -C web build",
        )
    )
    if p.tau_data is not None:
        checks.append(
            Check(name="tau data", status="ok", reason="TAU2_DATA_DIR readable")
            if p.tau_data
            else Check(name="tau data", status="warn", reason="TAU2_DATA_DIR not readable")
        )
    return tuple(checks)


def _profile(name: str, p: Probes, needs: Needs) -> ProfileStatus:
    reasons: list[str] = []
    if needs.profiles is not None and name not in ("replay", "test") and name not in needs.profiles:
        reasons.append(f"profile {name!r} is not declared in models.yaml")
    if name != "replay" and isinstance(p.docker, Failed):
        reasons.append(f"Docker engine {_failure(p.docker)}")
    servers = needs.servers.get(name, ())
    if (
        name in GATEWAY_PROFILES or needs.ollama_models.get(name) or servers
    ) and p.gateway != "ready":
        reasons.append(f"gateway {_failure(p.gateway)}")
    if name == "local" or needs.ollama_models.get(name):
        match p.ollama:
            case Failed() as failed:
                reasons.append(f"Ollama {_failure(failed)}")
            case OllamaInfo(models=available):
                missing = [
                    m for m in needs.ollama_models.get(name, ()) if not _has_model(available, m)
                ]
                reasons.extend(f"Ollama lacks model {m}" for m in missing)
    if name in ("fast", "cloud") and not (p.google_project and p.google_adc):
        reasons.append("GOOGLE_CLOUD_PROJECT or application default credentials missing")
    # B124.18: a server profile needs its servers answering with their models; CUDA is the
    # servers' concern, not this machine's.
    for need in servers:
        match p.servers.get(need.backend):
            case None:
                reasons.append(f"server {need.backend} was not probed")
            case Failed() as failed:
                reasons.append(f"server {need.backend} at {need.url}: {_failure(failed)}")
            case ServerInfo(models=listed):
                reasons.extend(
                    f"server {need.backend} lacks model {m}" for m in need.models if m not in listed
                )
    return ProfileStatus(name=name, runnable=not reasons, reasons=tuple(reasons))


def _profile_names(needs: Needs) -> tuple[str, ...]:
    """The fixed compute profiles, then every other profile of the workspace on Ollama or on
    a server."""
    reached = {n for n, models in needs.ollama_models.items() if models} | set(needs.servers)
    extra = sorted(n for n in reached if n not in PROFILES)
    return (*PROFILES, *extra)


def assess(probes: Probes, needs: Needs) -> Report:
    checks = _checks(probes)
    match probes.docker:
        case DockerInfo(runtimes=runtimes):
            sandbox: Literal["gvisor", "runc", "none"] = "gvisor" if "runsc" in runtimes else "runc"
        case Failed():
            sandbox = "none"
    return Report(
        checks=checks,
        sandbox=sandbox,
        profiles=tuple(_profile(name, probes, needs) for name in _profile_names(needs)),
        exit_code=1 if any(c.status == "fail" for c in checks) else 0,
    )


SYMBOLS: dict[Status, str] = {"ok": "ok  ", "warn": "WARN", "fail": "FAIL", "skip": "skip"}


def render_table(report: Report) -> str:
    width = max(len(c.name) for c in report.checks)
    lines = ["Checks"]
    for c in report.checks:
        remedy = f"  ({c.remedy})" if c.remedy and c.status in ("warn", "fail") else ""
        lines.append(f"  {SYMBOLS[c.status]}  {c.name.ljust(width)}  {c.reason}{remedy}")
    lines.append(f"\nSandbox backend: {report.sandbox}\n\nProfiles")
    for profile in report.profiles:
        state = "runnable" if profile.runnable else "not runnable: " + "; ".join(profile.reasons)
        lines.append(f"  {profile.name.ljust(11)}  {state}")
    return "\n".join(lines) + "\n"
