"""Sandbox worker: one request on stdin, one response on stdout, then exit (design note 006).

Standard library only, so any Python image can run it from a read-only mount:

    python -I -m habitat_sandbox.worker      (installed in the worker image)
    python -I /opt/habitat/worker.py         (mounted into another image)

Request: the entry point name on the first line, then the payload bytes until EOF.
Entry points: the built-ins `echo`, `sha256`, `rules`, `plugin` and `adapter`, or
`module:function` importable here. `plugin` (design notes 051 and 052) loads the plugin host and
suite runner from the files mounted beside this one, with the shared rules they check every
plugin with; `adapter` (design note 163 §6) loads the adapter host, with the adapter rules and
the kit beside it.
Exit codes: 0 response written, 1 the entry point raised or returned non-bytes, 64 malformed
request or unknown entry point. Never 2: the runner reads 2 as a sandbox violation.
"""

import hashlib
import importlib
import importlib.util
import json
import random
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, TextIO, cast

EX_OK = 0
EX_RAISED = 1
EX_USAGE = 64
MAX_NAME = 200
MAX_ERROR = 300

EntryPoint = Callable[[bytes], object]


def echo(payload: bytes) -> bytes:
    return payload


def sha256(payload: bytes) -> bytes:
    return hashlib.sha256(payload).digest()


# --- EnvHarness rules on a copy of the state (design note 026) -------------------------------
#
# Model-written code written for EnvHarness's `Rules` runs here, never in a trusted process.
# The five names it expects are plain classes with EnvHarness's field names, so the image
# needs neither EnvHarness nor pydantic. A hook gets a copy of the state as JSON values; the
# copy comes back as the hook left it, and the caller, outside, decides what a change means.


class Action:
    def __init__(self, name: str = "", kwargs: dict[str, Any] | None = None) -> None:
        self.name = name
        self.kwargs = dict(kwargs or {})

    def __repr__(self) -> str:
        return f"Action(name={self.name!r}, kwargs={self.kwargs!r})"


class Blocked:
    kind = "blocked"

    def __init__(self, reason: str = "") -> None:
        self.reason = reason


class Observation:
    def __init__(self, text: str = "", data: dict[str, Any] | None = None) -> None:
        self.text = text
        self.data = dict(data or {})


class EnvResponse:
    def __init__(
        self,
        observation: Observation | None = None,
        reward: float = 0.0,
        terminated: bool = False,
        truncated: bool = False,
        info: dict[str, Any] | None = None,
    ) -> None:
        self.observation = observation if observation is not None else Observation()
        self.reward = reward
        self.terminated = terminated
        self.truncated = truncated
        self.info = dict(info or {})


class Rules:
    """Pass-through hooks, as in EnvHarness; `_Rules` overrides any of them. The signatures
    are EnvHarness's, so the unused arguments stay."""

    def __init__(self, inner: object = None) -> None:
        self.inner = inner
        self.history: list[dict[str, Any]] = []

    def filter_action(self, action: Action, env_state: Any) -> Action | Blocked:  # noqa: ARG002
        return action

    def modify_transition(
        self,
        action: Action,  # noqa: ARG002
        raw_response: EnvResponse,
        env_state: Any,  # noqa: ARG002
    ) -> EnvResponse:
        return raw_response

    def filter_observation(self, obs: Observation, env_state: Any) -> Observation:  # noqa: ARG002
        return obs


HOOKS = ("filter_action", "modify_transition", "filter_observation")


def _error(prefix: str, error: BaseException) -> str:
    return f"{prefix}{type(error).__name__}: {error}"[:MAX_ERROR]


def _load(source: str) -> tuple[type[Rules] | None, str | None]:
    namespace: dict[str, Any] = {
        "__name__": "habitat_rules",
        "Rules": Rules,
        "Action": Action,
        "Blocked": Blocked,
        "Observation": Observation,
        "EnvResponse": EnvResponse,
    }
    try:
        exec(compile(source, "<rules>", "exec"), namespace)  # inside the sandbox only
    except BaseException as error:
        return None, _error("load: ", error)
    found = namespace.get("_Rules")
    if not isinstance(found, type) or not issubclass(found, Rules):
        return None, "load: the source defines no class _Rules(Rules)"
    return found, None


def _overridden(cls: type[Rules]) -> list[str]:
    return [hook for hook in HOOKS if getattr(cls, hook) is not getattr(Rules, hook)]


def _decide(hook: str, request: dict[str, Any], state: Any, rules: Rules) -> dict[str, Any]:
    action = Action(**request.get("action", {}))
    if hook == "filter_action":
        returned = rules.filter_action(action, state)
        if isinstance(returned, Blocked) or getattr(returned, "kind", "") == "blocked":
            return {"action": "block", "reason": str(getattr(returned, "reason", ""))}
        return {"action": "pass"}
    text = str(request.get("text", ""))
    if hook == "modify_transition":
        response = EnvResponse(Observation(text), info={"error": bool(request.get("error"))})
        returned = rules.modify_transition(action, response, state)
        shown = getattr(getattr(returned, "observation", None), "text", text)
    else:
        returned = rules.filter_observation(Observation(text), state)
        shown = getattr(returned, "text", text)
    if isinstance(shown, str) and shown != text:
        return {"action": "replace", "text": shown}
    return {"action": "pass"}


def rules(payload: bytes) -> bytes:
    """`load`: which hooks the source overrides. `call`: one hook on a copy of the state,
    with `random` seeded by `draw`. Failures of the source are data, never a crash."""
    request = json.loads(payload)
    found, error = _load(str(request.get("source", "")))
    response: dict[str, Any] = {"hooks": _overridden(found) if found else [], "error": error}
    if request.get("op") == "call" and found is not None:
        state = json.loads(json.dumps(request.get("state")))
        hook = str(request.get("hook", ""))
        response["decision"] = {"action": "pass"}
        if hook in HOOKS:
            random.seed(int(request.get("draw", 0)))
            try:
                rules = found(None)
                # Each call runs in a fresh process: the episode's earlier agent calls stand in
                # for anything a rule would otherwise remember between calls.
                rules.history = list(request.get("history") or [])
                response["decision"] = _decide(hook, request, state, rules)
            except BaseException as raised:
                response["error"] = _error("", raised)
        else:
            response["error"] = f"unknown hook {hook!r}"
        try:
            response["state"] = json.loads(json.dumps(state))
        except (TypeError, ValueError) as unserialisable:
            response["state"] = None
            response["error"] = _error("state: ", unserialisable)
    return json.dumps(response, sort_keys=True).encode()


# --- Plugins (design notes 051 and 052) -----------------------------------------------------


def _sibling(module: str, installed: str) -> Any:
    """`installed` when it imports (tests); else the file of that name mounted beside this
    one (the container, where the worker runs as a script under `python -I`)."""
    try:
        return importlib.import_module(installed)
    except ImportError:
        pass
    path = Path(__file__).with_name(f"{module}.py")
    spec = importlib.util.spec_from_file_location(f"habitat_sandbox_{module}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{module} is neither installed nor beside the worker")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def plugin(payload: bytes) -> bytes:
    """A plugin's hook calls, its suite, or the suite's child batch (see `plugin_host`)."""
    host = _sibling("plugin_host", "habitat_sandbox.plugin_host")
    answer: object = host.serve(payload, Path(__file__))
    return answer if isinstance(answer, bytes) else b"{}"


def adapter(payload: bytes) -> bytes:
    """An adapter on a batch of groups (see `adapter_host`)."""
    host = _sibling("adapter_host", "habitat_sandbox.adapter_host")
    answer: object = host.serve(payload)
    return answer if isinstance(answer, bytes) else b"{}"


BUILTINS: dict[str, EntryPoint] = {
    "echo": echo,
    "sha256": sha256,
    "rules": rules,
    "plugin": plugin,
    "adapter": adapter,
}


def parse_request(raw: bytes) -> tuple[str, bytes] | None:
    head, newline, payload = raw.partition(b"\n")
    if not newline or not head or len(head) > MAX_NAME or not head.isascii():
        return None
    return head.decode("ascii"), payload


def resolve(name: str) -> EntryPoint | None:
    if name in BUILTINS:
        return BUILTINS[name]
    module_name, colon, attribute = name.partition(":")
    if not colon or not module_name or not attribute:
        return None
    try:
        target: object = getattr(importlib.import_module(module_name), attribute)
    except (ImportError, AttributeError):
        return None
    return cast("EntryPoint", target) if callable(target) else None


def main(
    stdin: BinaryIO | None = None, stdout: BinaryIO | None = None, stderr: TextIO | None = None
) -> int:
    source = stdin if stdin is not None else sys.stdin.buffer
    sink = stdout if stdout is not None else sys.stdout.buffer
    errors = stderr if stderr is not None else sys.stderr

    request = parse_request(source.read())
    if request is None:
        print("malformed request", file=errors)
        return EX_USAGE
    name, payload = request
    entry_point = resolve(name)
    if entry_point is None:
        print("unknown entry point", file=errors)
        return EX_USAGE
    try:
        response = entry_point(payload)
    except Exception as error:  # the candidate's failure is data, not a worker crash
        print(f"entry point raised {type(error).__name__}", file=errors)
        return EX_RAISED
    if not isinstance(response, bytes):
        print(f"entry point returned {type(response).__name__}, not bytes", file=errors)
        return EX_RAISED
    sink.write(response)
    sink.flush()
    return EX_OK


if __name__ == "__main__":
    sys.exit(main())
