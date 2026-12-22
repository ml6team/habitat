"""An adapter on groups of records inside the sandbox (design note 163 §3 and §6). Standard
library only.

The worker's `adapter` entry point loads this module: in the container from the file mounted
beside the worker, in tests as `habitat_sandbox.adapter_host`. It checks the adapter's source
with every rule of `adapter_rules` (mounted beside it); a source that breaks one is a violation,
named with its rule and line, and nothing of it runs. Then it imports every listed module,
installs an audit hook that ends the call at the first file, socket, process or import it
sees, and runs `adapt` through the kit's loop: each group twice, the fields of each record
read, and each group stopped at its limits.

Limits are per group: its records (counted before it runs), the CPU it uses (a profiling
timer), the memory it holds (traced while it runs, and a hard ceiling on Linux) and the size
of the items it returns. A caller may lower a limit, never raise it.

Request: `{"source": str, "groups": [[key, {stream: [{"pointer", "record"}]}]], "limits": {}}`.
Answer: `{"violation": null | {"rule", "line", "message"}, "answers": [...], "limits": {}}`,
each answer as `adapter_kit.run` gives it.
"""

import importlib
import importlib.util
import json
import signal
import sys
import tracemalloc
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

MAX_MESSAGE = 300
TICK_S = 0.02  # how often the profiling timer looks at the CPU used and the memory held
# Audit events that end the call: an adapter reads records it is given and nothing else.
DENIED_EVENTS = ("open", "os.", "socket.", "subprocess.", "shutil.", "ctypes.", "import",
                 "sys._getframe", "sys.settrace", "sys.setprofile", "code.__new__",
                 "function.__new__", "urllib.", "http.", "ftplib.", "webbrowser.")  # fmt: skip


def _sibling(module: str, installed: str) -> Any:
    """`installed` when it imports (tests); else the file of that name beside this one."""
    try:
        return importlib.import_module(installed)
    except ImportError:
        pass
    path = Path(__file__).with_name(f"{module}.py")
    spec = importlib.util.spec_from_file_location(module, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{module} is neither installed nor beside {Path(__file__).name}")
    loaded = importlib.util.module_from_spec(spec)
    sys.modules[module] = loaded  # the kit imports the rules by this name
    spec.loader.exec_module(loaded)
    return loaded


rules: Any = _sibling("adapter_rules", "habitat_core.adapter_rules")
kit: Any = _sibling("adapter_kit", "habitat_core.adapter_kit")


def limits_of(given: object) -> dict[str, float]:
    """The defaults, each lowered where the request asks for less."""
    found: dict[str, float] = {
        "cpu_seconds": float(rules.CPU_SECONDS),
        "memory_bytes": float(rules.MEMORY_BYTES),
        "items_bytes": float(rules.ITEMS_BYTES),
        "records": float(rules.RECORDS),
    }
    if isinstance(given, Mapping):
        for name, value in cast(Mapping[str, object], given).items():
            if (
                name in found
                and isinstance(value, int | float)
                and not isinstance(value, bool)
                and 0 < value < found[name]
            ):
                found[name] = float(value)
    return found


class _Stop(BaseException):
    """Raised by the timer inside the adapter's code: not an `Exception`, so an adapter's
    `except Exception` cannot keep it from stopping."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit


class Watch:
    """The audit hook and the per-group limits of one call. The hook cannot be removed, so it
    is installed only in the worker's own process (`serve`)."""

    def __init__(self, limits: Mapping[str, float]) -> None:
        self.limits = limits
        self.violation: dict[str, Any] | None = None
        self.armed = False
        self.used = 0.0
        self.base = 0
        self.over: str | None = None

    def audit(self, event: str, args: tuple[object, ...]) -> None:
        if not self.armed or not event.startswith(DENIED_EVENTS):
            return
        if self.violation is None:
            self.violation = {
                "rule": "audit",
                "line": 0,
                "message": f"the adapter reached {event} {str(args[:1])[:120]}",
            }
        raise RuntimeError(f"the sandbox refused {event}")

    def _tick(self, _signal: int, _frame: object) -> None:
        self.used += TICK_S
        if self.used >= self.limits["cpu_seconds"]:
            self.over = self.over or "cpu"
        elif tracemalloc.get_traced_memory()[0] - self.base > self.limits["memory_bytes"]:
            self.over = self.over or "memory"
        if self.over is not None:
            raise _Stop(self.over)

    def arm(self) -> None:
        self.used, self.over = 0.0, None
        self.base = tracemalloc.get_traced_memory()[0]
        tracemalloc.reset_peak()
        signal.signal(signal.SIGPROF, self._tick)
        signal.setitimer(signal.ITIMER_PROF, TICK_S, TICK_S)
        self.armed = True

    def disarm(self) -> None:
        self.armed = False
        signal.setitimer(signal.ITIMER_PROF, 0, 0)
        signal.signal(signal.SIGPROF, signal.SIG_DFL)

    def call(self, adapt: Callable[[Any], Any], group: Any) -> object:
        """One group under its limits; an exceeded limit is the kit's `LimitExceeded`."""
        held = cast(Mapping[str, Any], group)["records"]
        if sum(len(records) for records in held.values()) > self.limits["records"]:
            raise kit.LimitExceeded("records")
        self.arm()
        try:
            answer: object = adapt(group)
        except _Stop as stop:
            raise kit.LimitExceeded(stop.limit) from None
        except MemoryError:
            raise kit.LimitExceeded("memory") from None
        finally:
            self.disarm()
        if self.violation is not None:
            raise kit.LimitExceeded("violation")
        if self.over is not None:  # stopped, and the adapter caught it
            raise kit.LimitExceeded(self.over)
        if tracemalloc.get_traced_memory()[1] - self.base > self.limits["memory_bytes"]:
            raise kit.LimitExceeded("memory")
        if isinstance(answer, list | tuple):
            items: object = kit.plain(cast(object, answer))
            size = len(json.dumps(items, separators=(",", ":"), default=str))
            if size > self.limits["items_bytes"]:
                raise kit.LimitExceeded("items")
        return cast(object, answer)


def _ceiling(memory: float) -> None:
    """A hard ceiling on the address space, on Linux, well above the traced limit: the
    interpreter's own memory is not traced."""
    if not sys.platform.startswith("linux"):
        return
    import resource

    ceiling = int(memory) * 4 + 512 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (ceiling, ceiling))


def _pair(given: object) -> bool:
    """A group as the request holds it: its key and its records per stream."""
    if not isinstance(given, list | tuple):
        return False
    pair = cast(list[object], given)
    return len(pair) == 2 and isinstance(pair[0], str) and isinstance(pair[1], dict)


def run(request: Mapping[str, Any], audit: bool = False) -> dict[str, Any]:
    """The adapter checked, then run on every group under the limits."""
    limits = limits_of(request.get("limits"))
    source = request.get("source")
    raw_groups = request.get("groups")
    pairs = cast(list[object], raw_groups) if isinstance(raw_groups, list) else None
    if not isinstance(source, str) or pairs is None or not all(_pair(p) for p in pairs):
        return {"violation": {"rule": "request", "line": 0, "message": "source and groups"},
                "answers": [], "limits": limits}  # fmt: skip
    problems = cast(list[dict[str, Any]], rules.source_problems(source))
    if problems:
        first = problems[0]
        return {
            "violation": {
                "rule": first.get("rule"),
                "line": first.get("line"),
                "message": str(first.get("message"))[:MAX_MESSAGE],
            },
            "answers": [],
            "limits": limits,
        }
    groups = [
        (str(cast(list[object], p)[0]), cast(Mapping[str, Any], cast(list[object], p)[1]))
        for p in pairs
    ]
    kit.warm()
    watch = Watch(limits)
    if audit:
        _ceiling(limits["memory_bytes"])
        sys.addaudithook(watch.audit)
    tracemalloc.start()
    watch.arm()  # the module's own top level runs under the same watch as `adapt`
    try:
        adapt = kit.instantiate(source)
    except (Exception, _Stop) as error:  # the adapter's module failed: data, not a crash
        watch.disarm()
        tracemalloc.stop()
        if watch.violation is not None:
            return {"violation": watch.violation, "answers": [], "limits": limits}
        message = f"{type(error).__name__}: {error}"[:MAX_MESSAGE]
        return {"violation": None, "error": message, "answers": [], "limits": limits}
    watch.disarm()
    answers = cast(list[dict[str, Any]], kit.run(adapt, groups, call=watch.call))
    tracemalloc.stop()
    if watch.violation is not None:
        return {"violation": watch.violation, "answers": [], "limits": limits}
    return {"violation": None, "answers": answers, "limits": limits}


def serve(payload: bytes) -> bytes:
    """The worker's `adapter` entry point: one request in, one answer out, in its own
    process, with the audit hook installed."""
    try:
        request = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        request = None
    if not isinstance(request, dict):
        answer: dict[str, Any] = {
            "violation": {"rule": "request", "line": 0, "message": "a JSON object"},
            "answers": [],
        }
    else:
        answer = run(cast(Mapping[str, Any], request), audit=True)
    return json.dumps(answer, separators=(",", ":"), default=str).encode("utf-8")
