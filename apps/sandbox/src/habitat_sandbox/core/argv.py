"""The hardened `docker run` command line, the CLI's environment and the worker request.

`docker_argv` is the only way a command line is made, and it refuses an invalid
spec, so every container Habitat starts carries the same hardening (B006.1).
"""

import re
from collections.abc import Mapping, Sequence

from habitat_core.problems import Problems

from .policy import policy_hash
from .spec import SandboxSpec, validate

GATEWAY_NETWORK = "habitat_sandbox_gateway"
CONTAINER_PREFIX = "habitat-sbx-"
CALL_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
ENTRYPOINT = re.compile(r"[A-Za-z0-9_.:]{1,200}")
# What the docker CLI needs to find and reach its engine; nothing else is forwarded.
CLI_ENV: frozenset[str] = frozenset(
    {
        "PATH",
        "HOME",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_CERT_PATH",
        "DOCKER_TLS_VERIFY",
    }
)


class InvalidSpecError(ValueError):
    def __init__(self, problems: Problems) -> None:
        super().__init__("; ".join(problem.render() for problem in problems))
        self.problems = problems


def container_name(call_id: str) -> str:
    if CALL_ID.fullmatch(call_id) is None:
        raise ValueError(f"call id {call_id!r} is not 1 to 40 lowercase letters, digits or dashes")
    return CONTAINER_PREFIX + call_id


def _mount_args(spec: SandboxSpec) -> tuple[str, ...]:
    return tuple(
        token
        for mount in spec.ro_mounts
        for token in ("--mount", f"type=bind,source={mount.source},target={mount.target},readonly")
    )


def _env_args(spec: SandboxSpec, call_id: str) -> tuple[str, ...]:
    pairs = (*spec.env, ("HABITAT_CALL_ID", call_id))
    return tuple(token for name, value in pairs for token in ("--env", f"{name}={value}"))


def docker_argv(spec: SandboxSpec, call_id: str, command: Sequence[str]) -> tuple[str, ...]:
    """The full `docker run` command line for one call. Raises on an invalid spec."""
    # Whether runc is acceptable is the backend's profile decision; the hardening is not.
    problems = validate(spec, allow_runc=True)
    if problems:
        raise InvalidSpecError(problems)
    name = container_name(call_id)
    network = "none" if spec.network == "none" else GATEWAY_NETWORK
    return (
        "docker", "run", "--rm", "--interactive",
        "--name", name,
        "--label", f"habitat.sandbox.policy={policy_hash(spec)}",
        "--runtime", spec.runtime,
        "--network", network,
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", str(spec.pids),
        "--memory", f"{spec.memory_mb}m",
        "--memory-swap", f"{spec.memory_mb}m",
        "--cpus", format(spec.cpus, "g"),
        "--user", spec.user,
        "--tmpfs", f"/tmp:rw,noexec,nosuid,nodev,size={spec.tmpfs_mb}m,mode=1777",
        "--log-driver", "none",
        "--pull", "missing",
        *_mount_args(spec),
        *_env_args(spec, call_id),
        spec.image,
        *command,
    )  # fmt: skip


def cli_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment the docker CLI runs with: only what it needs to reach the engine."""
    return {name: value for name, value in environ.items() if name in CLI_ENV}


def worker_request(entrypoint: str, payload: bytes) -> bytes:
    """The worker's stdin: the entry point name on the first line, then the payload."""
    if ENTRYPOINT.fullmatch(entrypoint) is None:
        raise ValueError(f"entry point {entrypoint!r} is not a plain name or module:function")
    return entrypoint.encode("ascii") + b"\n" + payload
