"""Renders the gateway configuration for a run: generates keys, resolves non-secret backend
settings, and writes the configuration and the keys file (design note 003)."""

import json
import os
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habitat_core.gateway import (
    BackendEndpoint,
    GatewayPlan,
    GatewayTargets,
    key_names,
    plan,
    render,
)
from habitat_core.problems import Problem, Problems
from habitat_core.tool_grants import TOOL_LOCK_FILE, ToolLock
from habitat_core.workspace import Workspace

from habitat_control.core.stack_profile import (
    RENDER_RECORD,
    profile_refusal,
    render_record,
    rendered_profile,
    unreadable_record,
)

DEFAULT_ENV_URL = "http://env:8080"
DEFAULT_COLLECTOR = "otel-collector:4317"
# Design note 160: the harness's servers the gateway fronts, `name=http://host:port`,
# comma-separated; compose names them, and unset renders no harness target (B160.6).
HARNESS_SERVERS_ENV = "HABITAT_HARNESS_SERVERS"
# Stage B: where the gateway reads its credential for the harness's servers, which is not
# the env runtime's (`HABITAT_GATEWAY_TOKEN_PATH`); a render that names the servers names it.
HARNESS_TOKEN_ENV = "HABITAT_HARNESS_TOKEN_PATH"


def harness_servers(environ: Mapping[str, str]) -> dict[str, str] | None:
    """The harness's servers as `HABITAT_HARNESS_SERVERS` names them; none when unset."""
    named = environ.get(HARNESS_SERVERS_ENV, "").strip()
    if not named:
        return None
    return {
        name.strip(): url.strip().rstrip("/")
        for name, _, url in (item.partition("=") for item in named.split(",") if item.strip())
    }


def endpoints(workspace: Workspace, environ: Mapping[str, str]) -> dict[str, BackendEndpoint]:
    """Non-secret backend settings from the variables `models.yaml` names. Never credentials."""
    resolved: dict[str, BackendEndpoint] = {}
    for backend_id, backend in workspace.models.backends.items():
        resolved[backend_id] = BackendEndpoint(
            base_url=environ.get(backend.base_url_env) if backend.base_url_env else None,
            project=environ.get(backend.project_env) if backend.project_env else None,
            region=backend.region,
        )
    return resolved


def generate_keys(workspace: Workspace) -> dict[str, str]:
    return {name: f"hab-{secrets.token_urlsafe(32)}" for name in key_names(workspace)}


def read_tool_lock(root: Path, workspace: Workspace) -> ToolLock | Problems:
    """The constitution's tool lock (design note 076); without one nothing is rendered."""
    path = root / workspace.habitat.constitution / TOOL_LOCK_FILE
    if not path.is_file():
        return (
            Problem(
                code="tool_lock",
                message=(
                    f"no tool lock in {workspace.habitat.constitution}/: run `habitat tools lock "
                    "--workspace ...`, review the tools it grants and commit it"
                ),
                file=TOOL_LOCK_FILE,
            ),
        )
    return ToolLock.model_validate_json(path.read_text(encoding="utf-8"))


def build_plan(
    workspace: Workspace,
    *,
    profile: str,
    run: str,
    keys: Mapping[str, str],
    environ: Mapping[str, str],
    lifetime: timedelta,
    now: datetime,
    tools: ToolLock,
    canary: str | None = None,
) -> GatewayPlan | Problems:
    """`environ` names the env runtime, the collector and, in compose, where the gateway reads
    its credential for the runtime (`HABITAT_GATEWAY_TOKEN_PATH`, note 076) and the network
    from which it serves only the judges (`HABITAT_JUDGING_CIDR`, note 097). The environment
    every span is stamped with (design note 159 §2a, B159.23) is `HABITAT_ENVIRONMENT`, else
    the workspace's first environment, as db-init gives the first one the existing database;
    a workspace with none stamps nothing. `HABITAT_HARNESS_SERVERS` names the learning
    harness's servers, which then become targets of a listener of their own (design note
    160), sent the credential `HABITAT_HARNESS_TOKEN_PATH` names."""
    declared = workspace.org.environments
    environment = environ.get("HABITAT_ENVIRONMENT", "").strip() or (
        declared[0].id if declared else None
    )
    expires = (
        (now.astimezone(UTC) + lifetime).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    )
    return plan(
        workspace,
        profile=profile,
        run=run,
        expires_at=expires,
        keys=keys,
        endpoints=endpoints(workspace, environ),
        targets=GatewayTargets(
            env_url=environ.get("HABITAT_ENV_URL", DEFAULT_ENV_URL),
            collector=environ.get("HABITAT_COLLECTOR", DEFAULT_COLLECTOR),
            env_token_file=environ.get("HABITAT_GATEWAY_TOKEN_PATH") or None,
            judging=environ.get("HABITAT_JUDGING_CIDR") or None,
            environment=environment,
            harness=harness_servers(environ),
            harness_token_file=environ.get(HARNESS_TOKEN_ENV) or None,
        ),
        tools=tools,
        canary=canary,
    )


def write(plan_: GatewayPlan, keys: Mapping[str, str], out: Path, keys_out: Path) -> None:
    """Write the keys and the render record beside them first, and the configuration last,
    each atomically, so the gateway's file watcher only ever sees a complete configuration.
    The record names the profile the render routes for (note 101)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    keys_out.parent.mkdir(parents=True, exist_ok=True)
    _atomic(keys_out, json.dumps(dict(sorted(keys.items())), indent=2) + "\n", mode=0o600)
    _atomic(keys_out.with_name(RENDER_RECORD), render_record(plan_.profile), mode=0o644)
    _atomic(out, render(plan_), mode=0o644)


def stack_profile_problem(
    asked: str, *, direct: bool, environ: Mapping[str, str], data_dir: Path
) -> str | None:
    """In the stack, work on the gateway's models under another profile than the one its
    render records is refused (note 101). Direct calls, native runs and a render without a
    record compare nothing."""
    if direct or not environ.get("HABITAT_IN_CONTAINER"):
        return None
    record = data_dir / "dev" / "gateway" / RENDER_RECORD
    if not record.is_file():
        return None
    rendered = rendered_profile(record.read_text(encoding="utf-8"))
    return unreadable_record(str(record)) if rendered is None else profile_refusal(asked, rendered)


def _atomic(path: Path, text: str, *, mode: int) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.chmod(temporary, mode)
    temporary.replace(path)
