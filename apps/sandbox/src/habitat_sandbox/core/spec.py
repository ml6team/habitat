"""The sandbox spec, its defaults and its validation (design note 006).

Validation returns problems instead of raising, and never puts an environment
value into a message, so a refusal cannot leak the secret it refused.
"""

import re
from collections import Counter
from collections.abc import Iterator
from typing import Literal

from habitat_core.problems import Problem, Problems
from habitat_core.secrets import SECRET_KEY_NAMES, looks_like_credential
from pydantic import BaseModel, ConfigDict

Runtime = Literal["runsc", "runsc-uds", "runc"]
Network = Literal["none", "gateway"]

GVISOR_RUNTIMES: frozenset[str] = frozenset({"runsc", "runsc-uds"})
ALLOWED_ENV: frozenset[str] = frozenset({"PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE"})
RESERVED_ENV: frozenset[str] = frozenset({"HABITAT_CALL_ID"})
WORKER_COMMAND: tuple[str, ...] = ("python", "-I", "-m", "habitat_sandbox.worker")

LIMITS: dict[str, tuple[float, float]] = {
    "cpus": (0.1, 16.0),
    "memory_mb": (32, 16_384),
    "pids": (32, 4_096),
    "tmpfs_mb": (1, 1_024),
    "wall_s": (0.5, 3_600.0),
}

DIGEST_PINNED = re.compile(r"[^\s@]+@sha256:[0-9a-f]{64}")
NUMERIC_USER = re.compile(r"(\d+):(\d+)")
PRINTABLE = re.compile(r"[\x20-\x7e]*")
# Ancestors of the well-known engine socket paths: mounting one exposes the socket.
SOCKET_ANCESTORS: frozenset[str] = frozenset({"/", "/var", "/var/run", "/run", "/run/containerd"})
ENGINE_DIRS: frozenset[str] = frozenset({".docker", ".colima", ".lima", ".orbstack"})
SYSTEM_TARGETS: tuple[str, ...] = ("/proc", "/sys", "/dev")


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Mount(Frozen):
    """A read-only bind mount from the host into the sandbox."""

    source: str
    target: str


class SandboxSpec(Frozen):
    """Everything that decides what code in a sandbox can see and do. Defaults: spike 03."""

    image: str
    runtime: Runtime = "runsc"
    network: Network = "none"
    cpus: float = 1.0
    memory_mb: int = 256
    pids: int = 256
    tmpfs_mb: int = 16
    wall_s: float = 30.0
    user: str = "10001:10001"
    ro_mounts: tuple[Mount, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    worker_command: tuple[str, ...] = WORKER_COMMAND


def _problem(code: str, message: str, path: str) -> Problem:
    return Problem(code=code, message=message, path=path)


def _normalised(path: str) -> str:
    parts = [part for part in path.split("/") if part not in ("", ".")]
    return "/" + "/".join(parts)


def _is_plain_absolute(path: str) -> bool:
    return (
        path.startswith("/")
        and PRINTABLE.fullmatch(path) is not None
        and not any(char in path for char in ",=")
    )


def _mount_problems(index: int, mount: Mount) -> Iterator[Problem]:
    where = f"ro_mounts[{index}]"
    if not _is_plain_absolute(mount.source) or ".." in mount.source.split("/"):
        yield _problem("mount_source", "mount sources are absolute paths without , or =", where)
    else:
        source = _normalised(mount.source)
        if (
            source.endswith(".sock")
            or source in SOCKET_ANCESTORS
            or any(part in ENGINE_DIRS for part in source.split("/"))
        ):
            yield _problem("engine_socket", "a container engine socket may not be mounted", where)
    target = _normalised(mount.target) if mount.target.startswith("/") else ""
    if (
        not _is_plain_absolute(mount.target)
        or ".." in mount.target.split("/")
        or target in ("/", "/tmp")
        or any(target == root or target.startswith(root + "/") for root in SYSTEM_TARGETS)
    ):
        yield _problem(
            "mount_target", "mount targets stay out of /, /tmp, /proc, /sys, /dev", where
        )


def _env_problems(env: tuple[tuple[str, str], ...]) -> Iterator[Problem]:
    for name, count in Counter(name for name, _ in env).items():
        if count > 1:
            yield _problem("env_duplicate", f"environment variable {name} is set twice", "env")
    for index, (name, value) in enumerate(env):
        where = f"env[{index}]"
        if SECRET_KEY_NAMES.search(name) or looks_like_credential(value):
            # The name may be shown; the value never is.
            yield _problem(
                "env_credential",
                f"environment variable {name} looks like a credential and may not enter a sandbox",
                where,
            )
        elif name in RESERVED_ENV:
            yield _problem("env_reserved", f"{name} is set by the runner for each call", where)
        elif name not in ALLOWED_ENV:
            yield _problem("env_not_allowed", f"{name} is not in the sandbox allow-list", where)
        elif PRINTABLE.fullmatch(value) is None or len(value) > 256:
            yield _problem("env_value", f"the value of {name} is not short printable text", where)


def _limit_problems(spec: SandboxSpec) -> Iterator[Problem]:
    for name, (low, high) in LIMITS.items():
        value: float = getattr(spec, name)
        if not low <= value <= high:
            yield _problem("limit", f"{name} must be between {low:g} and {high:g}", name)


def _user_problems(user: str) -> Iterator[Problem]:
    match = NUMERIC_USER.fullmatch(user)
    if match is None or 0 in (int(match.group(1)), int(match.group(2))):
        yield _problem("user", "the user is a numeric uid:gid, neither of them 0", "user")


def validate(spec: SandboxSpec, *, allow_runc: bool = False) -> Problems:
    """Every reason this spec may not run, in field order; empty when it may."""
    problems: list[Problem] = []
    if DIGEST_PINNED.fullmatch(spec.image) is None:
        problems.append(_problem("image_not_pinned", "images are pinned by sha256 digest", "image"))
    if spec.runtime == "runc" and not allow_runc:
        problems.append(
            _problem(
                "runc_not_allowed", "runc needs an explicit allowance in the profile", "runtime"
            )
        )
    problems.extend(_limit_problems(spec))
    problems.extend(_user_problems(spec.user))
    for index, mount in enumerate(spec.ro_mounts):
        problems.extend(_mount_problems(index, mount))
    problems.extend(_env_problems(spec.env))
    if not spec.worker_command or not all(
        part and PRINTABLE.fullmatch(part) for part in spec.worker_command
    ):
        problems.append(
            _problem("worker_command", "the worker command is non-empty printable text", "worker")
        )
    return tuple(problems)


def runtime_problems(spec: SandboxSpec, available: frozenset[str] | None) -> Problems:
    """Fail closed: refuse when the engine cannot be asked or lacks the requested runtime."""
    if available is None:
        return (_problem("engine_unreachable", "the container engine did not answer", "runtime"),)
    if spec.runtime not in available:
        return (
            _problem(
                "runtime_missing",
                f"the engine has no {spec.runtime} runtime; it is never replaced silently",
                "runtime",
            ),
        )
    return ()
