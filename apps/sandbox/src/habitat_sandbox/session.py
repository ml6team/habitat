"""One warm sandbox per episode, a fresh interpreter per hook call (design note 108 §5).
Standard library only; mounted beside the worker and loaded by path in the container.

Three roles in one file:

- **The hook child** (`python -I session.py --child`): reads one plugin, then hook calls, as JSON
  lines on its standard input. It checks the plugin once with the shared rules, then runs the
  module in a fresh namespace for every call and answers `{"done": {"answer", "error"}}`. A
  `run` hook's `broker.call(tool, arguments)` writes `{"broker": {"tool", "arguments"}}` and reads
  the answer line `{"result": ...}`: the child never holds a connection to anything. Its own
  standard output is pointed at /dev/null, so nothing the plugin writes can forge a line.
- **`HookChild`**, the trusted side of a child: it answers broker requests through a callback and
  stops the child at a deadline. The session server starts one per hook call (a fresh
  interpreter each time); the suite runner and the ladder start one per round and answer the
  broker from a cassette, judging in their own process.
- **The session server** (`run_session`): serves a session's frames on a `FrameLink`, one hook
  call at a time, each in a fresh child under the call's wall clock, relaying broker requests
  and answers, and killing every process of a call before answering it. The pool worker serves
  it over its socket; `python -I session.py --serve` serves it over standard input and output
  (the `docker` backend's container).

Frames between the dispatcher and the server are JSON objects in the pool worker's
length-prefixed frames: `{"op": "open", "plugins": [...]}` (the pool's first frame is the
one-shot request `session` with `{"plugins": [...]}`), `{"op": "call", "plugin", "hook",
"event", "state"}`, `{"op": "answer", "result"}` and `{"op": "close"}`; the server answers
`{"opened": true}`, `{"broker": {...}}`, `{"done": {"answer", "error", "seconds"}}` and
`{"closed": true}`.
"""

import argparse
import contextlib
import importlib
import importlib.util
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import types
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any, cast

WALL_S = 20.0
LIFETIME_S = 30 * 60.0
OPEN_S = 60.0
MAX_LINE = 4 * 1024 * 1024
ANSWER_LIMIT = 1024 * 1024
ARGUMENTS_LIMIT = 65_536
STDERR_TAIL = 2000
EX_USAGE = 64
EX_LOST = 65
CHILD = "--child"
SERVE = "--serve"
ENTRY = "session"

Json = Any
Broker = Callable[[str, dict[str, Json]], dict[str, Json]]
Clock = Callable[[], float]


def _sibling(module: str, installed: str) -> Any:
    """`installed` when it imports (tests, the pool's image); else the file of that name beside
    this one (the native runner's container, where only the mounted files exist)."""
    try:
        return importlib.import_module(installed)
    except ImportError:
        pass
    path = Path(__file__).with_name(f"{module}.py")
    spec = importlib.util.spec_from_file_location(f"habitat_sandbox_{module}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{module} is neither installed nor beside {Path(__file__).name}")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def _line(message: Mapping[str, Json]) -> bytes:
    return json.dumps(message, allow_nan=False).encode() + b"\n"


def _read_line(stream: IO[bytes]) -> dict[str, Json] | None:
    """One JSON object line, or None at the end of the stream; ValueError on anything else."""
    raw = stream.readline(MAX_LINE + 1)
    if not raw:
        return None
    if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
        raise ValueError("a line is longer than the limit")
    found = json.loads(raw)
    if not isinstance(found, dict):
        raise ValueError("a line is not a JSON object")
    return cast("dict[str, Json]", found)


# --- The hook child ---------------------------------------------------------------------------


def _broker(read: IO[bytes], write: IO[bytes]) -> types.SimpleNamespace:
    """The only object of the child's a plugin may touch, and only as `broker.call(...)`."""

    def call(tool: object, arguments: object) -> dict[str, Json]:
        if not isinstance(tool, str) or not isinstance(arguments, dict):
            return {"refused": "broker.call takes a tool's name and a JSON object of arguments"}
        try:
            line = _line({"broker": {"tool": tool, "arguments": arguments}})
        except (TypeError, ValueError, RecursionError):
            return {"refused": "the arguments are not JSON"}
        if len(line) > ARGUMENTS_LIMIT:
            return {"refused": f"the arguments are larger than {ARGUMENTS_LIMIT} bytes"}
        write.write(line)
        write.flush()
        try:
            answer = _read_line(read)
        except ValueError:
            answer = None
        if answer is None:
            os._exit(EX_LOST)  # the trusted side is gone: nothing may run on
        result = answer.get("result")
        if not isinstance(result, dict):
            return {"refused": "the broker's answer was not a result"}
        return dict(cast("dict[str, Json]", result))

    return types.SimpleNamespace(call=call)


def _render(rules: Any, problems: Sequence[Mapping[str, Json]]) -> str:
    return "refused: " + "; ".join(rules.render(p) for p in problems)


def child_main() -> int:
    """Serve hook calls for one plugin on standard input and output, then exit at its end."""
    read = sys.stdin.buffer
    write = os.fdopen(os.dup(1), "wb")
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)
    host = _sibling("plugin_host", "habitat_sandbox.plugin_host")
    try:
        first = _read_line(read)
    except ValueError:
        return EX_USAGE
    plugin = first.get("plugin") if first is not None else None
    if not isinstance(plugin, dict):
        return EX_USAGE if first is not None else 0
    spec = cast("dict[str, Json]", plugin)
    name = str(spec.get("name", "plugin"))
    listed = spec.get("hooks")
    hooks = [str(h) for h in cast("list[Json]", listed)] if isinstance(listed, list) else []
    protocol = str(spec.get("protocol") or host.rules.PROTOCOL_V2)
    code, problems, error = host.prepare(
        str(spec.get("source", "")), hooks, name, protocol=protocol, manifest=spec.get("manifest")
    )
    refusal = _render(host.rules, problems) if problems else error
    broker = _broker(read, write)
    while True:
        try:
            message = _read_line(read)
        except ValueError:
            return EX_USAGE
        if message is None:
            return 0
        call = message.get("call")
        if not isinstance(call, dict):
            return EX_USAGE
        request = cast("dict[str, Json]", call)
        hook = str(request.get("hook", ""))
        answer: Json = None
        if code is None:
            failed = refusal
        elif hook not in hooks:
            failed = f"the plugin does not declare {hook!r}"
        else:
            namespace, failed = host.instantiate(code, name)
            if namespace is not None:
                answer, failed = host.call_v2(
                    namespace, hook, request.get("event"), request.get("state"), broker, protocol
                )
        line = _line({"done": {"answer": answer, "error": failed}})
        if len(line) > ANSWER_LIMIT:
            line = _line({"done": {"answer": None, "error": "the answer is larger than 1 MiB"}})
        write.write(line)
        write.flush()


# --- The trusted side of a child -------------------------------------------------------------


class ChildTimeoutError(Exception):
    """The call's wall clock ran out."""


class ChildLostError(Exception):
    """The child ended, or wrote something other than a line of the protocol."""


def child_command(here: Path | None = None) -> tuple[str, ...]:
    """A fresh interpreter on this file, isolated from the environment and the user's site."""
    return (sys.executable, "-I", str(here or Path(__file__)), CHILD)


def _drain(stream: IO[bytes], into: "queue.Queue[bytes | None]") -> None:
    with contextlib.suppress(OSError, ValueError):
        while raw := stream.readline(MAX_LINE + 1):
            into.put(raw)
    into.put(None)


def _tail(stream: IO[bytes], into: list[bytes]) -> None:
    with contextlib.suppress(OSError, ValueError):
        while chunk := stream.read(4096):
            into.append(chunk)
            del into[:-4]


def kill(process: "subprocess.Popen[bytes]", contained: bool) -> None:
    """Every process of the call: as process 1 of its container, every other process there;
    anywhere else (tests, the suite runner) the child's own process group."""
    framing = _sibling("pool_worker", "habitat_sandbox.pool_worker")
    framing.kill_others(contained, process.pid)
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=5)


class HookChild:
    """A hook child and the lines it writes, read by a thread so a call can wait with a
    deadline."""

    def __init__(self, plugin: Mapping[str, Json], command: Sequence[str]) -> None:
        self.process = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        assert self.process.stdout is not None
        assert self.process.stderr is not None
        self.lines: queue.Queue[bytes | None] = queue.Queue()
        self.stderr: list[bytes] = []
        self.threads = [
            threading.Thread(target=_drain, args=(self.process.stdout, self.lines), daemon=True),
            threading.Thread(target=_tail, args=(self.process.stderr, self.stderr), daemon=True),
        ]
        for thread in self.threads:
            thread.start()
        self._send({"plugin": dict(plugin)})

    def tail(self) -> str:
        return b"".join(self.stderr)[-STDERR_TAIL:].decode("utf-8", errors="replace").strip()

    def _send(self, message: Mapping[str, Json]) -> None:
        stdin = self.process.stdin
        assert stdin is not None
        try:
            stdin.write(_line(message))
            stdin.flush()
        except (OSError, ValueError) as error:
            raise ChildLostError(f"the hook's process stopped reading: {error}") from error

    def call(
        self,
        hook: str,
        event: Mapping[str, Json],
        state: Mapping[str, Json],
        broker: Broker,
        deadline: float,
        clock: Clock = time.monotonic,
    ) -> tuple[Json, str | None]:
        """(answer, error) of one hook call; broker requests are answered by `broker`."""
        self._send({"call": {"hook": hook, "event": dict(event), "state": dict(state)}})
        while True:
            left = deadline - clock()
            if left <= 0:
                raise ChildTimeoutError
            try:
                raw = self.lines.get(timeout=left)
            except queue.Empty as empty:
                raise ChildTimeoutError from empty
            if raw is None:
                raise ChildLostError(self.tail() or "the hook's process ended")
            try:
                message = json.loads(raw)
            except ValueError as error:
                raise ChildLostError(
                    "the hook's process wrote something other than a line"
                ) from error
            if not isinstance(message, dict):
                raise ChildLostError("the hook's process wrote something other than an object")
            found = cast("dict[str, Json]", message)
            if isinstance(found.get("broker"), dict):
                request = cast("dict[str, Json]", found["broker"])
                tool, arguments = request.get("tool"), request.get("arguments")
                if not isinstance(tool, str) or not isinstance(arguments, dict):
                    raise ChildLostError("a broker request without a tool and arguments")
                self._send({"result": broker(tool, cast("dict[str, Json]", arguments))})
            elif isinstance(found.get("done"), dict):
                done = cast("dict[str, Json]", found["done"])
                error = done.get("error")
                return done.get("answer"), (None if error is None else str(error))
            else:
                raise ChildLostError("the hook's process wrote an unknown line")

    def stop(self, contained: bool = False) -> None:
        kill(self.process, contained)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()
        for thread in self.threads:
            thread.join(timeout=1)


# --- Frames ----------------------------------------------------------------------------------


class LinkClosedError(Exception):
    """The other end of a frame link is gone, or wrote something that is not a frame."""


class FrameLink:
    """JSON objects in length-prefixed frames over a byte stream (a socket or a pipe), read by a
    thread so a receive can wait with a deadline."""

    def __init__(
        self,
        read: Callable[[int], bytes],
        write: Callable[[bytes], object],
        close: Callable[[], None] = lambda: None,
    ) -> None:
        framing = _sibling("pool_worker", "habitat_sandbox.pool_worker")
        self._encode: Callable[[bytes], bytes] = framing.encode
        self._write = write
        self._close = close
        self._lock = threading.Lock()
        self._frames: queue.Queue[bytes | None] = queue.Queue()
        self._ended = False
        self._closed = False

        def reader() -> None:
            with contextlib.suppress(framing.FrameError, OSError, ValueError):
                while True:
                    self._frames.put(framing.read_frame(read))
            self._frames.put(None)

        threading.Thread(target=reader, daemon=True).start()

    def send(self, message: Mapping[str, Json]) -> None:
        try:
            data = self._encode(json.dumps(message, allow_nan=False).encode())
        except (TypeError, ValueError) as error:
            raise LinkClosedError(f"a frame could not be encoded: {error}") from error
        with self._lock:
            try:
                self._write(data)
            except (OSError, ValueError) as error:
                raise LinkClosedError(str(error)) from error

    def receive(self, timeout: float) -> dict[str, Json] | None:
        """The next frame, or None when none came within `timeout` seconds."""
        if self._ended:
            raise LinkClosedError("the link ended")
        try:
            raw = self._frames.get(timeout=max(timeout, 0.0))
        except queue.Empty:
            return None
        if raw is None:
            self._ended = True
            raise LinkClosedError("the link ended")
        try:
            found = json.loads(raw)
        except ValueError as error:
            raise LinkClosedError("a frame is not JSON") from error
        if not isinstance(found, dict):
            raise LinkClosedError("a frame is not a JSON object")
        return cast("dict[str, Json]", found)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._close()


# --- The session server ----------------------------------------------------------------------


class SessionEndedError(Exception):
    """The dispatcher closed the session (or the link ended) in the middle of a call."""

    def __init__(self, closing: bool) -> None:
        super().__init__("the session ended in a call")
        self.closing = closing


def session_plugins(opened: Mapping[str, Json]) -> dict[str, dict[str, Json]] | None:
    """The plugins a session was opened with, by name, as the child takes them."""
    plugins = opened.get("plugins")
    if not isinstance(plugins, list):
        return None
    found: dict[str, dict[str, Json]] = {}
    for item in cast("list[Json]", plugins):
        if not isinstance(item, dict):
            return None
        plugin = cast("dict[str, Json]", item)
        name, hooks = plugin.get("name"), plugin.get("hooks")
        if not isinstance(name, str) or not isinstance(hooks, list):
            return None
        found[name] = {
            "name": name,
            "source": str(plugin.get("source", "")),
            "hooks": [str(h) for h in cast("list[Json]", hooks)],
            "protocol": str(plugin.get("protocol") or "habitat.plugin/2"),
            "manifest": plugin.get("manifest"),
        }
    return found


def _result(result: Json) -> dict[str, Json]:
    if isinstance(result, dict):
        found = cast("dict[str, Json]", result)
        if set(found) == {"refused"} and isinstance(found["refused"], str):
            return {"refused": found["refused"]}
        content, error = found.get("content"), found.get("error")
        if (
            set(found) == {"content", "error"}
            and isinstance(content, str)
            and isinstance(error, bool)
        ):
            return {"content": content, "error": error}
    return {"refused": "the broker's answer was malformed"}


def _relay(link: FrameLink, deadline: float, clock: Clock) -> Broker:
    """A broker that asks the dispatcher and waits for its answer within the call's clock."""

    def broker(tool: str, arguments: dict[str, Json]) -> dict[str, Json]:
        try:
            link.send({"broker": {"tool": tool, "arguments": arguments}})
            while True:
                left = deadline - clock()
                if left <= 0:
                    raise ChildTimeoutError
                frame = link.receive(left)
                if frame is None:
                    raise ChildTimeoutError
                op = frame.get("op")
                if op == "answer":
                    return _result(frame.get("result"))
                if op == "close":
                    raise SessionEndedError(closing=True)
        except LinkClosedError as closed:
            raise SessionEndedError(closing=False) from closed

    return broker


def _serve_call(
    link: FrameLink,
    plugins: Mapping[str, Mapping[str, Json]],
    frame: Mapping[str, Json],
    *,
    here: Path,
    wall_s: float,
    end: float,
    contained: bool,
    clock: Clock,
) -> dict[str, Json]:
    started = clock()
    name, hook = frame.get("plugin"), frame.get("hook")
    plugin = plugins.get(name) if isinstance(name, str) else None
    if plugin is None:
        return {"answer": None, "error": f"the session holds no plugin {name!r}", "seconds": 0.0}
    if hook not in plugin["hooks"]:
        error = f"the plugin {name} does not declare {hook!r}"
        return {"answer": None, "error": error, "seconds": 0.0}
    event, state = frame.get("event"), frame.get("state")
    deadline = min(started + wall_s, end)
    child = HookChild(plugin, child_command(here))
    answer: Json = None
    try:
        answer, error = child.call(
            str(hook),
            cast("dict[str, Json]", event) if isinstance(event, dict) else {},
            cast("dict[str, Json]", state) if isinstance(state, dict) else {},
            _relay(link, deadline, clock),
            deadline,
            clock,
        )
    except ChildTimeoutError:
        error = f"timed out after {wall_s:g} s"
    except ChildLostError as lost:
        error = f"the hook's process ended without an answer: {lost}"[:300]
    finally:
        child.stop(contained)
    return {"answer": answer, "error": error, "seconds": round(clock() - started, 3)}


def run_session(
    link: FrameLink,
    opened: Mapping[str, Json],
    *,
    here: Path | None = None,
    wall_s: float = WALL_S,
    lifetime_s: float = LIFETIME_S,
    contained: bool = True,
    clock: Clock = time.monotonic,
) -> None:
    """Serve one session's calls until it closes, its link ends or its wall clock runs out."""
    plugins = session_plugins(opened)
    if plugins is None:
        with contextlib.suppress(LinkClosedError):
            link.send({"error": "a session opens with a list of plugins"})
        return
    end = clock() + lifetime_s
    try:
        link.send({"opened": True})
        while (left := end - clock()) > 0:
            frame = link.receive(left)
            if frame is None:
                return
            op = frame.get("op")
            if op == "close":
                link.send({"closed": True})
                return
            if op == "answer":
                continue  # a broker answer that came after its call ended
            if op != "call":
                return
            try:
                done = _serve_call(
                    link, plugins, frame, here=here or Path(__file__), wall_s=wall_s, end=end,
                    contained=contained, clock=clock,
                )  # fmt: skip
            except SessionEndedError as ended:
                if ended.closing:
                    link.send({"closed": True})
                return
            link.send({"done": done})
    except LinkClosedError:
        return


def _stop(signum: int, frame: object) -> None:  # noqa: ARG001 (a signal handler's shape)
    sys.exit(0)


def serve_stdio(argv: Sequence[str]) -> int:
    """`--serve`: one session on standard input and output, as process 1 of the native runner's
    session container."""
    parser = argparse.ArgumentParser(prog="session.py --serve")
    parser.add_argument("--wall", type=float, default=WALL_S)
    parser.add_argument("--lifetime", type=float, default=LIFETIME_S)
    options = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, _stop)
    stdin = sys.stdin.buffer
    stdout = os.fdopen(os.dup(1), "wb")
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)

    def write(data: bytes) -> None:
        stdout.write(data)
        stdout.flush()

    link = FrameLink(lambda size: os.read(stdin.fileno(), size), write)
    try:
        opened = link.receive(OPEN_S)
    except LinkClosedError:
        return EX_USAGE
    if opened is None or opened.get("op") != "open":
        return EX_USAGE
    run_session(link, opened, wall_s=options.wall, lifetime_s=options.lifetime, contained=True)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == [CHILD]:
        return child_main()
    if arguments[:1] == [SERVE]:
        return serve_stdio(arguments[1:])
    print(f"usage: session.py {CHILD} | {SERVE} [--wall S] [--lifetime S]", file=sys.stderr)
    return EX_USAGE


if __name__ == "__main__":
    sys.exit(main())
