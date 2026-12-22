"""A sandbox pool worker (design note 074): one call per container, over a Unix socket on the
worker's own volume. Standard library only.

    python -I -m habitat_sandbox.pool_worker --socket /sock/worker.sock

Process 1 of a container under `runsc-uds` with no network. It empties its socket directory,
binds the socket and waits for one connection; on it, it closes and removes its listener, reads
one frame (the one-shot worker's request: the entry point, a newline, the payload), runs the
one-shot worker (`habitat_sandbox.worker`) as a child with that request on its standard input,
stops it at the wall clock, kills every other process in the container, answers one frame and
exits once it has lived long enough for Docker to restart it without back-off.

Frames are a 4-byte big-endian length, then the bytes. The answer is two frames: a JSON header
(exit code, whether it timed out, the tail of standard error, the time taken) and the child's
standard output.

A first frame for the entry point `session` (design note 108 §5) binds the worker to one
episode's sandbox session instead: it serves that session's hook calls over its one connection,
each in a fresh interpreter (`habitat_sandbox.session`), until the session closes, its
connection ends or its 30-minute wall clock runs out, then exits like after any call.

A first frame for the entry point `interpreter` (design note 159) binds the worker to one
agent's interpreter session: one child process keeps a namespace across the session's steps
(`habitat_sandbox.interpreter`), until the session closes, its connection ends or its four hours
run out.
"""

import argparse
import contextlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, cast

MAX_FRAME = 64 * 1024 * 1024
WALL_S = 20.0
# Docker doubles a container's restart delay, up to a minute, each time it exits within 10
# seconds of starting; a container that ran 10 seconds or more is restarted after 100 ms.
MIN_LIFETIME_S = 10.5
READ_S = 30.0
STDERR_TAIL = 2000
CHILD = ("-I", "-m", "habitat_sandbox.worker")
SESSION = b"session\n"
SESSION_LIFETIME_S = 30 * 60.0
INTERPRETER = b"interpreter\n"
INTERPRETER_STEP_S = 120.0
INTERPRETER_LIFETIME_S = 4 * 60 * 60.0
_LENGTH = struct.Struct(">I")


class FrameError(Exception):
    pass


def encode(data: bytes) -> bytes:
    if len(data) > MAX_FRAME:
        raise FrameError(f"a frame holds at most {MAX_FRAME} bytes")
    return _LENGTH.pack(len(data)) + data


def _exactly(read: Callable[[int], bytes], n: int) -> bytes:
    chunks: list[bytes] = []
    left = n
    while left:
        chunk = read(min(left, 1 << 20))
        if not chunk:
            raise FrameError("the connection closed inside a frame")
        chunks.append(chunk)
        left -= len(chunk)
    return b"".join(chunks)


def read_frame(read: Callable[[int], bytes]) -> bytes:
    """One frame from a byte source (`socket.recv`), refusing one over the limit."""
    (size,) = _LENGTH.unpack(_exactly(read, _LENGTH.size))
    if size > MAX_FRAME:
        raise FrameError(f"a frame holds at most {MAX_FRAME} bytes, not {size}")
    return _exactly(read, size)


def header(exit_code: int | None, timed_out: bool, stderr_tail: str, wall_ms: float) -> bytes:
    return json.dumps(
        {
            "exit_code": exit_code,
            "timed_out": timed_out,
            "stderr_tail": stderr_tail[-STDERR_TAIL:],
            "wall_ms": round(wall_ms, 3),
        },
        sort_keys=True,
    ).encode()


def empty(directory: Path) -> None:
    """Remove everything an earlier call left in the socket directory (B074.2)."""
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    for entry in directory.iterdir():
        if entry.is_dir() and not entry.is_symlink():
            shutil.rmtree(entry, ignore_errors=True)
        else:
            entry.unlink(missing_ok=True)


def kill_others(contained: bool, child: int) -> None:
    """Nothing the call started may outlive its answer (B074.2). As process 1 of its
    container the worker signals every other process; anywhere else (tests) only the child's
    process group, never the host's processes."""
    if contained and os.getpid() == 1:
        with contextlib.suppress(ProcessLookupError):
            os.kill(-1, signal.SIGKILL)
        while True:
            try:
                pid, _ = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                time.sleep(0.01)
    else:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child, signal.SIGKILL)


def _drain(stream: IO[bytes], into: list[bytes]) -> None:
    while chunk := stream.read(1 << 16):
        into.append(chunk)


def _feed(stream: IO[bytes], data: bytes) -> None:
    with contextlib.suppress(BrokenPipeError, OSError):
        stream.write(data)
        stream.close()


def run_child(
    request: bytes, command: Sequence[str], wall_s: float, contained: bool
) -> tuple[int | None, bytes, bytes, bool]:
    """The one-shot worker on the request, stopped at the wall clock. The worker waits for the
    child's exit, not for its pipes to close: a process the call left running may hold them, so
    every other process is killed before the output is read to its end (B074.2)."""
    child = subprocess.Popen(
        list(command),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    assert child.stdin is not None
    assert child.stdout is not None
    assert child.stderr is not None
    stdout: list[bytes] = []
    stderr: list[bytes] = []
    threads = [
        threading.Thread(target=_feed, args=(child.stdin, request), daemon=True),
        threading.Thread(target=_drain, args=(child.stdout, stdout), daemon=True),
        threading.Thread(target=_drain, args=(child.stderr, stderr), daemon=True),
    ]
    for thread in threads:
        thread.start()
    timed_out = False
    try:
        child.wait(timeout=wall_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGKILL)
        child.wait()
    kill_others(contained, child.pid)
    for thread in threads:
        thread.join(timeout=READ_S)
    code = None if timed_out else child.returncode
    return code, b"".join(stdout), b"".join(stderr), timed_out


def serve_session(
    connection: socket.socket,
    opened: bytes,
    *,
    wall_s: float,
    lifetime_s: float,
    contained: bool,
) -> None:
    """One episode's session over this connection (design note 108 §5)."""
    import habitat_sandbox.session as sessions  # standard library only, like this module

    try:
        found = json.loads(opened)
    except ValueError:
        return
    connection.settimeout(None)
    link = sessions.FrameLink(connection.recv, connection.sendall)
    empty: dict[str, object] = {}
    sessions.run_session(
        link,
        cast("dict[str, object]", found) if isinstance(found, dict) else empty,
        wall_s=wall_s,
        lifetime_s=lifetime_s,
        contained=contained,
    )


def serve_interpreter(
    connection: socket.socket,
    opened: bytes,
    *,
    step_s: float,
    lifetime_s: float,
    contained: bool,
) -> None:
    """One agent's interpreter session over this connection (design note 159, B159.43)."""
    import habitat_sandbox.interpreter as interpreters  # standard library only, like this module
    import habitat_sandbox.session as sessions

    try:
        found = json.loads(opened or b"{}")
    except ValueError:
        return
    connection.settimeout(None)
    link = sessions.FrameLink(connection.recv, connection.sendall)
    empty: dict[str, object] = {}
    interpreters.run_interpreter(
        link,
        cast("dict[str, object]", found) if isinstance(found, dict) else empty,
        step_s=step_s,
        lifetime_s=lifetime_s,
        contained=contained,
    )


def serve_once(
    path: Path,
    *,
    command: Sequence[str],
    wall_s: float = WALL_S,
    contained: bool = True,
    started: float,
    min_lifetime_s: float = MIN_LIFETIME_S,
    session_lifetime_s: float = SESSION_LIFETIME_S,
    interpreter_step_s: float = INTERPRETER_STEP_S,
    interpreter_lifetime_s: float = INTERPRETER_LIFETIME_S,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    ready: Callable[[], None] = lambda: None,
) -> int:
    """Serve one call, or one session, on the socket at `path`, then wait out the minimum
    lifetime."""
    empty(path.parent)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    ready()
    connection, _ = listener.accept()
    # One call per worker (B074.1): nothing else can connect to this process.
    listener.close()
    path.unlink(missing_ok=True)
    try:
        connection.settimeout(READ_S)
        try:
            request = read_frame(connection.recv)
        except (FrameError, OSError):
            return 64
        if request.startswith(SESSION):
            serve_session(
                connection,
                request[len(SESSION) :],
                wall_s=wall_s,
                lifetime_s=session_lifetime_s,
                contained=contained,
            )
            # Wakes the session's frame reader, still waiting on this connection.
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
        elif request.startswith(INTERPRETER):
            serve_interpreter(
                connection,
                request[len(INTERPRETER) :],
                step_s=interpreter_step_s,
                lifetime_s=interpreter_lifetime_s,
                contained=contained,
            )
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_RDWR)
        else:
            began = clock()
            code, stdout, stderr, timed_out = run_child(request, command, wall_s, contained)
            wall_ms = (clock() - began) * 1000
            path.unlink(missing_ok=True)
            tail = stderr[-STDERR_TAIL:].decode("utf-8", errors="replace")
            connection.settimeout(READ_S)
            connection.sendall(encode(header(code, timed_out, tail, wall_ms)) + encode(stdout))
    finally:
        connection.close()
    left = min_lifetime_s - (clock() - started)
    if left > 0:
        sleep(left)
    return 0


def _stop(signum: int, frame: object) -> None:  # noqa: ARG001 (a signal handler's shape)
    sys.exit(0)


def main(argv: Sequence[str] | None = None) -> int:
    started = time.monotonic()
    parser = argparse.ArgumentParser(prog="habitat_sandbox.pool_worker")
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--wall", type=float, default=WALL_S)
    parser.add_argument("--min-lifetime", type=float, default=MIN_LIFETIME_S)
    parser.add_argument("--session-lifetime", type=float, default=SESSION_LIFETIME_S)
    parser.add_argument("--interpreter-step", type=float, default=INTERPRETER_STEP_S)
    parser.add_argument("--interpreter-lifetime", type=float, default=INTERPRETER_LIFETIME_S)
    parser.add_argument(
        "--not-contained", action="store_true", help="tests: kill only the child's group"
    )
    options = parser.parse_args(argv)
    # Process 1 ignores signals it has no handler for: stop on SIGTERM like any process.
    signal.signal(signal.SIGTERM, _stop)
    return serve_once(
        options.socket,
        command=(sys.executable, *CHILD),
        wall_s=options.wall,
        contained=not options.not_contained,
        started=started,
        min_lifetime_s=options.min_lifetime,
        session_lifetime_s=options.session_lifetime,
        interpreter_step_s=options.interpreter_step,
        interpreter_lifetime_s=options.interpreter_lifetime,
    )


if __name__ == "__main__":
    sys.exit(main())
