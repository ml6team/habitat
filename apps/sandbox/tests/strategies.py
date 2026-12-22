"""Hypothesis strategies for sandbox specs, and the hardening check shared by tests."""

from collections.abc import Sequence
from itertools import pairwise
from typing import Any

from hypothesis import strategies as st

from habitat_sandbox.core import ALLOWED_ENV, Mount, SandboxSpec

TEST_IMAGE = (
    "python:3.12-slim@sha256:05cda9777409a9c3ffddd94a4c476b79f0769a0b4857f0c7ed9226b6800b0d6f"
)

_segment = st.from_regex(r"[a-z0-9][a-z0-9_-]{0,11}", fullmatch=True)
_path = st.lists(_segment, min_size=1, max_size=4).map(lambda parts: "/" + "/".join(parts))
_digest = st.from_regex(r"[0-9a-f]{64}", fullmatch=True)
_repo = st.lists(_segment, min_size=1, max_size=3).map("/".join)
_tag = st.one_of(st.just(""), _segment.map(lambda tag: f":{tag}"))

images = st.builds(lambda repo, tag, digest: f"{repo}{tag}@sha256:{digest}", _repo, _tag, _digest)
# Mount sources live under a neutral prefix so no generated path can reach an engine socket.
mounts = st.builds(
    Mount,
    source=_path.map(lambda path: f"/srv/habitat{path}"),
    target=_path.map(lambda path: f"/opt{path}"),
)
env_entries = st.lists(
    st.tuples(st.sampled_from(sorted(ALLOWED_ENV)), st.sampled_from(["0", "1"])),
    unique_by=lambda entry: entry[0],
    max_size=len(ALLOWED_ENV),
).map(tuple)
users = st.tuples(st.integers(1, 65_535), st.integers(1, 65_535)).map(lambda ug: f"{ug[0]}:{ug[1]}")
commands = st.lists(
    st.text(st.characters(codec="ascii", exclude_categories=("Cc",)), min_size=1, max_size=12),
    min_size=1,
    max_size=4,
).map(tuple)
call_ids = st.from_regex(r"[a-z0-9]{1,8}(-[a-z0-9]{1,8}){0,2}", fullmatch=True)

FIELD_STRATEGIES: dict[str, st.SearchStrategy[Any]] = {
    "image": images,
    "runtime": st.sampled_from(["runsc", "runsc-uds", "runc"]),
    "network": st.sampled_from(["none", "gateway"]),
    "cpus": st.floats(0.1, 16.0, allow_nan=False, allow_infinity=False),
    "memory_mb": st.integers(32, 16_384),
    "pids": st.integers(32, 4_096),
    "tmpfs_mb": st.integers(1, 1_024),
    "wall_s": st.floats(0.5, 3_600.0, allow_nan=False, allow_infinity=False),
    "user": users,
    "ro_mounts": st.lists(mounts, max_size=3).map(tuple),
    "env": env_entries,
    "worker_command": commands,
}

valid_specs = st.fixed_dictionaries(FIELD_STRATEGIES).map(lambda fields: SandboxSpec(**fields))


def docker_options(argv: Sequence[str], spec: SandboxSpec, command: Sequence[str]) -> list[str]:
    """The tokens Docker reads as options: everything before the image."""
    assert argv[len(argv) - len(command) - 1] == spec.image
    return list(argv[: len(argv) - len(command) - 1])


def assert_hardened(options: Sequence[str]) -> None:
    joined = " ".join(options)
    pairs = set(pairwise(options))
    assert options[:2] == ["docker", "run"]
    assert "--rm" in options
    assert "docker.sock" not in joined
    assert "--privileged" not in options
    assert not any(token.startswith("--privileged") for token in options)
    assert ("--network", "host") not in pairs
    assert not any(token in ("--net=host", "--network=host") for token in options)
    assert not any(token == "--pid" or token.startswith("--pid=") for token in options)
    assert not any(token == "--cap-add" or token.startswith("--cap-add=") for token in options)
    assert not any(token.startswith("--volume") or token == "-v" for token in options)
    assert ("--cap-drop", "ALL") in pairs
    assert ("--security-opt", "no-new-privileges") in pairs
    assert "--read-only" in options
    mounts = [value for flag, value in pairs if flag == "--mount"]
    assert all(value.startswith("type=bind,") and value.endswith(",readonly") for value in mounts)
