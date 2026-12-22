"""The agents' interpreter as a sandbox session (design note 159, "The interpreter is a sandbox
worker"). Standard library only; mounted beside the worker and loaded by path in the container.

Three roles in one file, like `session.py`, whose frames, link and kill it reuses:

- **The step child** (`python -I interpreter.py --child`): one process that keeps one Python
  namespace for the whole session. It reads steps as JSON lines, `{"call": {"code", "variables",
  "tools", "fields"}}`, runs each step's code in that namespace with what it prints captured, and
  answers `{"done": {...}}`. Each named tool is a global function that writes
  `{"broker": {"tool", "arguments", "positional"}}` and waits for the answer line, `{"value": ...}`
  or `{"error": "..."}`; calls from several threads are answered one at a time. `SUBMIT(...)` ends
  the step with a final value. The child holds no connection to anything, and its standard input
  and output are pointed at /dev/null so the code cannot read or forge a line by accident.
- **`StepChild`**, the trusted side of the child: it starts it, reads its lines with a deadline,
  and kills it and starts a fresh one.
- **The interpreter server** (`run_interpreter`): serves one session's frames on a `FrameLink`.
  `{"op": "call", "code", "variables", "tools", "fields"}` runs one step and answers
  `{"broker": {...}}` for each tool call, which `{"op": "answer", "result"}` answers (`result` is
  `{"value": ...}` or `{"error": "..."}`), and finally `{"done": {...}}`; `{"op": "close"}` ends
  it. The pool worker serves it over its socket for the one-shot entry `interpreter`;
  `python -I interpreter.py --serve` serves it over standard input and output.

`done` has a `kind`: `result` (with `output`, what the code printed), `final` (with `fields`,
what `SUBMIT` was given), `syntax` and `error` (with `error`, the message or the trimmed
traceback), and `restarted` when the child computed past the step clock, or ended, and a fresh
one was started: its `error` says that every variable is gone.

Two clocks (B159.41): the child's own computing between two frames, 120 s, and the session's
lifetime, four hours. The time a tool takes outside the sandbox counts for neither step clock.
"""

import argparse
import ast
import builtins
import contextlib
import importlib
import importlib.util
import io
import json
import keyword
import linecache
import os
import queue
import signal
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any, Protocol, cast

STEP_S = 120.0
LIFETIME_S = 4 * 60 * 60.0
OPEN_S = 60.0
MAX_LINE = 8 * 1024 * 1024
ANSWER_LIMIT = 1024 * 1024
ARGUMENTS_LIMIT = 4 * 1024 * 1024
OUTPUT_CHARS = 200_000
ERROR_CHARS = 4000
STDERR_TAIL = 500
EX_USAGE = 64
EX_LOST = 65
CHILD = "--child"
SERVE = "--serve"
ENTRY = "interpreter"
RESERVED = frozenset({"SUBMIT", "__builtins__", "__name__"})
GONE = (
    "Every variable, import and function of the earlier steps is gone: define what you need again."
)

Json = Any
Clock = Callable[[], float]


class Link(Protocol):
    def send(self, message: Mapping[str, Json]) -> None: ...

    def receive(self, timeout: float) -> dict[str, Json] | None: ...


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


def _name(value: object) -> bool:
    return (
        isinstance(value, str)
        and value.isidentifier()
        and not keyword.iskeyword(value)
        and value not in RESERVED
    )


def step_request(frame: Mapping[str, Json]) -> tuple[dict[str, Json] | None, str]:
    """A call frame as the child takes it, or None and what is wrong with it."""
    code, variables = frame.get("code"), frame.get("variables", {})
    tools, fields = frame.get("tools", []), frame.get("fields", [])
    if not isinstance(code, str):
        return None, "a step's code is text"
    if not isinstance(tools, list) or not all(_name(t) for t in cast("list[Json]", tools)):
        return None, "a step's tools are names that are Python identifiers"
    if not isinstance(fields, list) or not all(_name(f) for f in cast("list[Json]", fields)):
        return None, "a step's fields are names that are Python identifiers"
    if not isinstance(variables, dict):
        return None, "a step's variables are an object"
    names = cast("dict[str, Json]", variables)
    taken = set(cast("list[str]", tools))
    if not all(_name(v) and v not in taken for v in names):
        return None, "a step's variables have names that are identifiers and no tool's name"
    return {"code": code, "variables": names, "tools": tools, "fields": fields}, ""


# --- The step child ---------------------------------------------------------------------------


class _Submitted(BaseException):
    """Raised by SUBMIT: not an Exception, so the code's own handlers let it through."""

    def __init__(self, fields: dict[str, Json]) -> None:
        super().__init__("SUBMIT")
        self.fields = fields


def _trace(error: BaseException) -> str:
    """The traceback without this file's own frames above the code, trimmed to its end."""
    tb = error.__traceback__
    while tb is not None and tb.tb_frame.f_code.co_filename == __file__:
        tb = tb.tb_next
    try:
        text = "".join(traceback.format_exception(type(error), error, tb)).strip()
    except Exception:
        text = type(error).__name__
    return text if len(text) <= ERROR_CHARS else "... " + text[-ERROR_CHARS:]


def _clip(output: str) -> str:
    if len(output) <= OUTPUT_CHARS:
        return output
    return output[:OUTPUT_CHARS] + f"\n... ({len(output) - OUTPUT_CHARS} more characters)"


class _Namespace:
    """The child's one namespace, and the lines it exchanges with the trusted side."""

    def __init__(self, read: IO[bytes], write: IO[bytes]) -> None:
        self.read = read
        self.write = write
        self.lock = threading.Lock()
        self.active = False
        self.steps = 0
        self.tools: set[str] = set()
        self.fields: list[str] = []
        self.globals: dict[str, Any] = {"__name__": "__main__", "__builtins__": builtins}

    def tool(self, name: str) -> Callable[..., Json]:
        def call(*positional: Json, **arguments: Json) -> Json:
            request = {"tool": name, "arguments": arguments, "positional": list(positional)}
            try:
                line = _line({"broker": request})
            except (TypeError, ValueError, RecursionError) as error:
                raise TypeError(f"the arguments of {name} are not JSON: {error}") from None
            if len(line) > ARGUMENTS_LIMIT:
                raise ValueError(f"the arguments of {name} are larger than {ARGUMENTS_LIMIT} bytes")
            with self.lock:  # one request and its answer at a time, whatever the thread
                if not self.active:
                    raise RuntimeError(f"{name} was called after its step had ended")
                self.write.write(line)
                self.write.flush()
                try:
                    answer = _read_line(self.read)
                except ValueError:
                    answer = None
                if answer is None:
                    os._exit(EX_LOST)  # the trusted side is gone: nothing may run on
            if "error" in answer:
                raise RuntimeError(str(answer["error"]))
            return answer.get("value")

        call.__name__ = call.__qualname__ = name
        return call

    def submit(self, *positional: Json, **named: Json) -> None:
        if not self.fields:
            if len(positional) != 1 or named:
                raise TypeError("SUBMIT takes one value")
            values: dict[str, Json] = {"output": positional[0]}
        else:
            if positional and named:
                raise TypeError("SUBMIT takes positional or keyword values, not both")
            if len(positional) > len(self.fields):
                raise TypeError(f"SUBMIT takes {', '.join(self.fields)}")
            values = dict(zip(self.fields, positional, strict=False)) if positional else named
            if set(values) != set(self.fields):
                raise TypeError(f"SUBMIT takes {', '.join(self.fields)}")
        for field, value in values.items():
            try:
                json.dumps(value, allow_nan=False)
            except (TypeError, ValueError, RecursionError) as error:
                raise TypeError(f"SUBMIT's {field} is not JSON: {error}") from None
        raise _Submitted(values)

    def configure(self, request: Mapping[str, Json]) -> None:
        for name in self.tools:
            self.globals.pop(name, None)
        self.tools = {str(t) for t in request["tools"]}
        self.fields = [str(f) for f in request["fields"]]
        for name in self.tools:
            self.globals[name] = self.tool(name)
        self.globals["SUBMIT"] = self.submit
        self.globals["__builtins__"] = builtins
        self.globals.update(request["variables"])

    def step(self, request: Mapping[str, Json]) -> dict[str, Json]:
        """Run one step's code; a last line that is an expression is printed, as at a prompt."""
        self.configure(request)
        self.steps += 1
        code, name = str(request["code"]), f"<step {self.steps}>"
        try:
            tree = ast.parse(code, name, "exec")
            last = tree.body[-1] if tree.body else None
            tail = None
            if isinstance(last, ast.Expr):
                tree.body.pop()
                tail = compile(ast.Expression(last.value), name, "eval")
            body = compile(tree, name, "exec")
        except SyntaxError as error:
            return {"kind": "syntax", "error": "".join(traceback.format_exception_only(error))}
        except (ValueError, RecursionError, MemoryError) as error:
            return {"kind": "syntax", "error": f"{type(error).__name__}: {error}"}
        linecache.cache[name] = (len(code), None, code.splitlines(keepends=True), name)
        printed = io.StringIO()
        done: dict[str, Json]
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            try:
                exec(body, self.globals)
                value = None if tail is None else eval(tail, self.globals)
                if value is not None:
                    print(repr(value))
                done = {"kind": "result"}
            except _Submitted as submitted:
                done = {"kind": "final", "fields": submitted.fields}
            except BaseException as error:
                done = {"kind": "error", "error": _trace(error)}
        done["output"] = _clip(printed.getvalue())
        return done


def child_main() -> int:
    """Serve the steps of one session on standard input and output, then exit at its end."""
    read = os.fdopen(os.dup(0), "rb")
    write = os.fdopen(os.dup(1), "wb")
    devnull = os.open(os.devnull, os.O_RDWR)
    os.dup2(devnull, 0)
    os.dup2(devnull, 1)
    os.close(devnull)
    namespace = _Namespace(read, write)
    while True:
        try:
            message = _read_line(read)
        except ValueError:
            return EX_USAGE
        if message is None:
            return 0
        request = message.get("call")
        if not isinstance(request, dict):
            return EX_USAGE
        with namespace.lock:
            namespace.active = True
        done = namespace.step(cast("dict[str, Json]", request))
        try:
            line = _line({"done": done})
        except (TypeError, ValueError, RecursionError):
            line = _line({"done": {"kind": "error", "error": "the step's answer is not JSON"}})
        if len(line) > ANSWER_LIMIT:
            line = _line({"done": {"kind": "error", "error": "the answer is larger than 1 MiB"}})
        with namespace.lock:  # after every tool call in flight has its answer
            namespace.active = False
            write.write(line)
            write.flush()


# --- The trusted side of the child ------------------------------------------------------------


def _session() -> Any:
    """`session.py`: installed (tests, the pool's image), or the file beside this one."""
    try:
        return importlib.import_module("habitat_sandbox.session")
    except ImportError:
        pass
    name = "habitat_sandbox_session"
    if name in sys.modules:
        return sys.modules[name]
    path = Path(__file__).with_name("session.py")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"session is neither installed nor beside {Path(__file__).name}")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[name] = loaded
    spec.loader.exec_module(loaded)
    return loaded


class ChildGoneError(Exception):
    """The child ended, or wrote something other than a line of the protocol."""


def child_command(here: Path | None = None) -> tuple[str, ...]:
    """A fresh interpreter on this file, isolated from the environment and the user's site."""
    return (sys.executable, "-I", str(here or Path(__file__)), CHILD)


class StepChild:
    """The step child and the lines it writes, read by a thread so a step can wait with a
    deadline. `restart` kills it and starts a fresh one in its place."""

    def __init__(self, command: Sequence[str], contained: bool) -> None:
        self.command = list(command)
        self.contained = contained
        self.session = _session()
        self.process: subprocess.Popen[bytes]
        self.lines: queue.Queue[bytes | None]
        self.stderr: list[bytes]
        self._start()

    def _start(self) -> None:
        self.process = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.lines = queue.Queue()
        self.stderr = []
        drain, tail = self.session._drain, self.session._tail
        for target, stream, into in (
            (drain, self.process.stdout, self.lines),
            (tail, self.process.stderr, self.stderr),
        ):
            threading.Thread(target=target, args=(stream, into), daemon=True).start()

    def tail(self) -> str:
        return b"".join(self.stderr)[-STDERR_TAIL:].decode("utf-8", errors="replace").strip()

    def send(self, message: Mapping[str, Json]) -> None:
        stdin = self.process.stdin
        assert stdin is not None
        try:
            stdin.write(_line(message))
            stdin.flush()
        except (OSError, ValueError) as error:
            raise ChildGoneError(f"it stopped reading: {error}") from error

    def receive(self, timeout: float) -> dict[str, Json] | None:
        """The child's next line, or None when none came within `timeout` seconds."""
        try:
            raw = self.lines.get(timeout=max(timeout, 0.0))
        except queue.Empty:
            return None
        if raw is None:
            code = self.process.poll()
            raise ChildGoneError(self.tail() or f"it ended with code {code}")
        try:
            found = json.loads(raw)
        except ValueError as error:
            raise ChildGoneError("it wrote something other than a line") from error
        if not isinstance(found, dict):
            raise ChildGoneError("it wrote something other than an object")
        return cast("dict[str, Json]", found)

    def stop(self) -> None:
        self.session.kill(self.process, self.contained)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None:
                with contextlib.suppress(OSError):
                    stream.close()

    def restart(self) -> None:
        self.stop()
        self._start()


# --- The interpreter server -------------------------------------------------------------------


class _EndedError(Exception):
    """The dispatcher closed the session, its link ended or its lifetime ran out, in a step."""

    def __init__(self, closing: bool) -> None:
        super().__init__("the session ended in a step")
        self.closing = closing


def tool_answer(result: Json) -> dict[str, Json]:
    """The line the child reads for a tool's answer: its value, or the error the code gets in
    its place when the answer is malformed, not JSON or larger than 1 MiB (B159.40)."""
    if not isinstance(result, dict):
        return {"error": "the tool's answer was malformed"}
    found = cast("dict[str, Json]", result)
    if set(found) == {"error"} and isinstance(found["error"], str):
        return {"error": found["error"][:ERROR_CHARS]}
    if set(found) != {"value"}:
        return {"error": "the tool's answer was malformed"}
    try:
        size = len(json.dumps(found, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        return {"error": "the tool's answer is not JSON"}
    if size > ANSWER_LIMIT:
        return {"error": "the tool's answer is larger than 1 MiB"}
    return {"value": found["value"]}


def _await_answer(link: Link, end: float, clock: Clock) -> dict[str, Json]:
    session = _session()
    try:
        while (left := end - clock()) > 0:
            frame = link.receive(left)
            if frame is None:
                break
            op = frame.get("op")
            if op == "answer":
                return tool_answer(frame.get("result"))
            if op == "close":
                raise _EndedError(closing=True)
    except session.LinkClosedError as closed:
        raise _EndedError(closing=False) from closed
    raise _EndedError(closing=False)


def _restarted(child: StepChild, why: str) -> dict[str, Json]:
    child.restart()
    return {"kind": "restarted", "error": f"{why}. {GONE}", "output": ""}


def _serve_step(
    link: Link, child: StepChild, request: Mapping[str, Json], *, step_s: float, end: float,
    clock: Clock,
) -> dict[str, Json]:  # fmt: skip
    given = set(cast("list[str]", request["tools"]))
    try:
        child.send({"call": dict(request)})
        while True:
            deadline = min(clock() + step_s, end)
            message = child.receive(deadline - clock())
            if message is None:
                if clock() >= end:
                    raise _EndedError(closing=False)
                return _restarted(
                    child,
                    f"the step computed for more than {step_s:g} s between two frames, so its "
                    "process was killed and a fresh one started",
                )
            asked, done = message.get("broker"), message.get("done")
            if isinstance(asked, dict):
                ask = cast("dict[str, Json]", asked)
                tool, arguments = ask.get("tool"), ask.get("arguments")
                positional = ask.get("positional", [])
                if not isinstance(arguments, dict) or not isinstance(positional, list):
                    raise ChildGoneError("it wrote a request without arguments")
                if tool not in given:  # the child's own functions never ask this (B159.40)
                    child.send({"error": f"no tool {tool!r} was given to this step"})
                    continue
                forwarded: dict[str, Json] = {
                    "tool": tool,
                    "arguments": cast("dict[str, Json]", arguments),
                    "positional": cast("list[Json]", positional),
                }
                link.send({"broker": forwarded})
                child.send(_await_answer(link, end, clock))
            elif isinstance(done, dict):
                return cast("dict[str, Json]", done)
            else:
                raise ChildGoneError("it wrote an unknown line")
    except ChildGoneError as gone:
        why = f"the step's process ended ({str(gone)[:STDERR_TAIL]}), and a fresh one was started"
        return _restarted(child, why)


def run_interpreter(
    link: Link,
    opened: Mapping[str, Json],
    *,
    here: Path | None = None,
    step_s: float = STEP_S,
    lifetime_s: float = LIFETIME_S,
    contained: bool = True,
    clock: Clock = time.monotonic,
) -> None:
    """Serve one interpreter session's steps until it closes, its link ends or its lifetime
    runs out. `opened` is the session's first frame; an interpreter opens with nothing."""
    del opened
    session = _session()
    end = clock() + lifetime_s
    child = StepChild(child_command(here), contained)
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
                continue  # a tool's answer that came after its step ended
            if op != "call":
                return
            started = clock()
            request, problem = step_request(frame)
            if request is None:
                done: dict[str, Json] = {"kind": "error", "error": problem, "output": ""}
            else:
                try:
                    done = _serve_step(link, child, request, step_s=step_s, end=end, clock=clock)
                except _EndedError as ended:
                    if ended.closing:
                        link.send({"closed": True})
                    return
            link.send({"done": {**done, "seconds": round(clock() - started, 3)}})
    except session.LinkClosedError:
        return
    finally:
        child.stop()


def _stop(signum: int, frame: object) -> None:  # noqa: ARG001 (a signal handler's shape)
    sys.exit(0)


def serve_stdio(argv: Sequence[str]) -> int:
    """`--serve`: one session on standard input and output, as process 1 of a container."""
    parser = argparse.ArgumentParser(prog="interpreter.py --serve")
    parser.add_argument("--step", type=float, default=STEP_S)
    parser.add_argument("--lifetime", type=float, default=LIFETIME_S)
    options = parser.parse_args(argv)
    signal.signal(signal.SIGTERM, _stop)
    session = _session()
    stdin = sys.stdin.buffer
    stdout = os.fdopen(os.dup(1), "wb")
    devnull = os.open(os.devnull, os.O_WRONLY)
    os.dup2(devnull, 1)
    os.close(devnull)

    def write(data: bytes) -> None:
        stdout.write(data)
        stdout.flush()

    def read(size: int) -> bytes:
        return os.read(stdin.fileno(), size)

    link = session.FrameLink(read, write)
    try:
        opened = link.receive(OPEN_S)
    except session.LinkClosedError:
        return EX_USAGE
    if opened is None or opened.get("op") != "open":
        return EX_USAGE
    run_interpreter(link, opened, step_s=options.step, lifetime_s=options.lifetime)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == [CHILD]:
        return child_main()
    if arguments[:1] == [SERVE]:
        return serve_stdio(arguments[1:])
    print(f"usage: interpreter.py {CHILD} | {SERVE} [--step S] [--lifetime S]", file=sys.stderr)
    return EX_USAGE


if __name__ == "__main__":
    sys.exit(main())
