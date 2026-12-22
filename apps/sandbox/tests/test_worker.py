"""The in-container worker: one request in, one response out (design note 006)."""

import hashlib
import io
import subprocess
import sys
from pathlib import Path

import pytest

import habitat_sandbox.worker as worker


def run(request: bytes) -> tuple[int, bytes, str]:
    stdout, stderr = io.BytesIO(), io.StringIO()
    code = worker.main(io.BytesIO(request), stdout, stderr)
    return code, stdout.getvalue(), stderr.getvalue()


def test_echo_returns_the_payload() -> None:
    assert run(b"echo\n\x00\x01binary\npayload") == (0, b"\x00\x01binary\npayload", "")


def test_sha256_returns_the_digest() -> None:
    code, out, _ = run(b"sha256\nabc")
    assert (code, out) == (0, hashlib.sha256(b"abc").digest())


def test_module_function_entry_points_are_imported() -> None:
    code, out, _ = run(b"base64:b64encode\nhi")
    assert (code, out) == (0, b"aGk=")


@pytest.mark.parametrize(
    "request_bytes",
    [b"", b"echo", b"\npayload", b"x" * 201 + b"\n", b"\xff\xfe\npayload"],
)
def test_malformed_requests_exit_64(request_bytes: bytes) -> None:
    code, out, err = run(request_bytes)
    assert (code, out) == (64, b"")
    assert "malformed request" in err


@pytest.mark.parametrize("name", [b"nope", b"os:nothing_here", b"no_such_module_xyz:f", b"os:sep"])
def test_unknown_entry_points_exit_64(name: bytes) -> None:
    code, out, err = run(name + b"\npayload")
    assert (code, out) == (64, b"")
    assert "unknown entry point" in err


def test_a_raising_entry_point_exits_1_without_a_traceback() -> None:
    code, out, err = run(b"json:loads\nnot json")
    assert (code, out) == (1, b"")
    assert err.strip() == "entry point raised JSONDecodeError"


def test_a_non_bytes_response_exits_1() -> None:
    code, out, err = run(b"builtins:len\nabc")
    assert (code, out) == (1, b"")
    assert err.strip() == "entry point returned int, not bytes"


def test_runs_as_a_script_from_a_file_with_isolated_python() -> None:
    script = Path(worker.__file__)
    done = subprocess.run(
        [sys.executable, "-I", str(script)], input=b"sha256\nabc", capture_output=True, check=False
    )
    assert done.returncode == 0
    assert done.stdout == hashlib.sha256(b"abc").digest()
