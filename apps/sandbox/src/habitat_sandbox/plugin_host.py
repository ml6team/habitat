"""A plugin's hooks inside the sandbox (design note 051). Standard library only.

The worker's `plugin` entry point loads this module: in the container from the file mounted
beside the worker, in tests as `habitat_sandbox.plugin_host`. Every operation first checks
the plugin's source with `plugin_rules` (the shared rule set, mounted beside it), then runs it
with restricted builtins and views of the allow-listed modules that hold only their allowed
names, then calls hooks on copies of their inputs. Answers go back as JSON values; what they
mean is decided outside, by the rollout or the suite runner, with the same rules.

Operations: `load` (problems and hooks), `call` (one hook), `batch` (many hook calls in one
process: the suite runner's child, note 052), `test` (the suite runner, `plugin_suite`; version
2 suites too, note 108 §8), `sealed` and `replay` (the testing ladder's rungs 3 and 4 in the
sandbox, `plugin_ladder`, note 109 §6).

Version 2 (note 108): `prepare` checks a plugin once (the rules' version 2 check and the hooks
its manifest's kind allows) and compiles it; `instantiate` runs the module in a fresh namespace
for every hook call, so no module-level value crosses calls; `call_v2` calls a hook with
`(event, state)`, `run` with `(event, state, broker)`, `tools` with nothing.
"""

import builtins
import importlib
import importlib.util
import json
import types
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import CodeType
from typing import Any, cast

MAX_ERROR = 300
# Builtins a plugin may use: values, iteration, types and exceptions; no I/O, no code, no
# reflection on names. `__build_class__` makes `class` work; `__import__` is guarded below.
SAFE_BUILTINS = (
    "abs", "all", "any", "ascii", "bin", "bool", "bytes", "callable", "chr", "classmethod",
    "complex", "dict", "dir", "divmod", "enumerate", "filter", "float", "format", "frozenset",
    "hasattr", "hash", "hex", "id", "int", "isinstance", "issubclass", "iter", "len", "list",
    "map", "max", "min", "next", "object", "oct", "ord", "pow", "property", "range", "repr",
    "reversed", "round", "set", "slice", "sorted", "staticmethod", "str", "sum", "super",
    "tuple", "type", "zip", "ArithmeticError", "AssertionError", "AttributeError", "Ellipsis",
    "Exception", "IndexError", "KeyError", "LookupError", "NotImplemented",
    "NotImplementedError", "OverflowError", "RecursionError", "RuntimeError", "StopIteration",
    "TypeError", "UnicodeError", "ValueError", "ZeroDivisionError", "__build_class__",
)  # fmt: skip


def _sibling(module: str, installed: str) -> Any:
    """`installed` when it imports (tests, the runner's own environment); else the file of
    that name beside this one (the container, where only the mounted files exist)."""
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


rules: Any = _sibling("plugin_rules", "habitat_core.plugin_rules")


def _error(prefix: str, error: BaseException) -> str:
    return f"{prefix}{type(error).__name__}: {error}"[:MAX_ERROR]


def module_view(name: str) -> types.SimpleNamespace:
    """A module as a plugin sees it: only the names the rules allow, so the module's own
    imports (`json.codecs`, `typing.sys`) are not reachable through it."""
    module = importlib.import_module(name)
    allowed: frozenset[str] = rules.ALLOWED[name]
    found: dict[str, object] = {}
    for attribute in sorted(allowed):
        if f"{name}.{attribute}" in rules.ALLOWED:
            found[attribute] = module_view(f"{name}.{attribute}")
        elif hasattr(module, attribute):
            found[attribute] = getattr(module, attribute)
    return types.SimpleNamespace(**found)


def guarded_import(
    name: str,
    globals_: Mapping[str, object] | None = None,  # noqa: ARG001
    locals_: Mapping[str, object] | None = None,  # noqa: ARG001
    fromlist: Sequence[str] | None = (),
    level: int = 0,
) -> types.SimpleNamespace:
    """`__import__` for plugin code: allow-listed modules only, as views. The signature is
    `__import__`'s, so the unused arguments stay."""
    if level or name not in rules.ALLOWED:
        raise ImportError(f"a plugin may not import {name}")
    if fromlist:
        refused = [item for item in fromlist if item not in rules.ALLOWED[name]]
        if refused:
            raise ImportError(f"a plugin may not import {', '.join(refused)} from {name}")
        return module_view(name)
    # `import collections.abc` binds `collections`, whose view holds `abc`.
    top = name.split(".", 1)[0]
    if top not in rules.ALLOWED:
        raise ImportError(f"a plugin may not import {top}")
    return module_view(top)


def safe_builtins() -> dict[str, object]:
    found: dict[str, object] = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    found["__import__"] = guarded_import
    return found


Loaded = tuple[dict[str, object] | None, list[dict[str, object]], str | None]
Prepared = tuple[CodeType | None, list[dict[str, object]], str | None]


def kind_problems(protocol: str, manifest: object, hooks: Sequence[str]) -> list[dict[str, object]]:
    """Version 2 only: the manifest's kind is one of the grammar's, and every declared hook is
    one that kind may define (`plugin_rules.KIND_HOOKS`, note 108 §1)."""
    if protocol != rules.PROTOCOL_V2:
        return []
    kind = (
        cast("Mapping[str, object]", manifest).get("kind")
        if isinstance(manifest, Mapping)
        else None
    )
    if not isinstance(kind, str) or kind not in rules.KIND_HOOKS:
        return [
            {"rule": "kind", "message": "a version 2 plugin's manifest names its kind", "line": 1}
        ]
    allowed: tuple[str, ...] = rules.KIND_HOOKS[kind]
    return [
        {"rule": "kind", "message": f"the kind {kind} may not define {hook}", "line": 1}
        for hook in hooks
        if hook not in allowed
    ]


def source_check(
    source: str, hooks: Sequence[str], protocol: str = rules.PROTOCOL, manifest: object = None
) -> list[dict[str, object]]:
    """The rules' check for the plugin's protocol, then its kind's hooks (version 2)."""
    if protocol == rules.PROTOCOL_V2:
        found: list[dict[str, object]] = rules.source_problems_v2(source, hooks)
        return [*found, *kind_problems(protocol, manifest, hooks)]
    return rules.source_problems(source, hooks)


def prepare(
    source: str,
    hooks: Sequence[str],
    name: str = "plugin",
    *,
    protocol: str = rules.PROTOCOL,
    manifest: object = None,
    check: bool = True,
) -> Prepared:
    """(code, problems, error): the rules' problems first, and nothing is compiled if there are
    any; then the module compiled, not yet run."""
    if check:
        problems = source_check(source, hooks, protocol, manifest)
        if problems:
            return None, problems, None
    try:
        return compile(source, f"<plugin {name}>", "exec", dont_inherit=True), [], None
    except BaseException as error:
        return None, [], _error("load: ", error)


def instantiate(
    code: CodeType, name: str = "plugin"
) -> tuple[dict[str, object] | None, str | None]:
    """The compiled module run in a fresh namespace with restricted builtins."""
    namespace: dict[str, object] = {
        "__builtins__": safe_builtins(),
        "__name__": f"habitat_plugin_{name}",
    }
    try:
        exec(code, namespace)  # inside the sandbox only, after the rules' check
    except BaseException as error:
        return None, _error("load: ", error)
    return namespace, None


def load(source: str, hooks: Sequence[str], name: str = "plugin", *, check: bool = True) -> Loaded:
    """(namespace, problems, error): the rules' problems first, and nothing runs if there are
    any; then the module executed with restricted builtins. `check=False` exists for the
    suite runner's own tests (note 052) and is not reachable from any payload."""
    code, problems, error = prepare(source, hooks, name, check=check)
    if code is None:
        return None, problems, error
    namespace, error = instantiate(code, name)
    return namespace, [], error


def call_hook(
    namespace: Mapping[str, object], hook: str, inputs: Sequence[object]
) -> tuple[object, str | None]:
    """(answer, error): one hook on JSON copies of its inputs; the answer as JSON values."""
    function = namespace.get(hook)
    if hook not in rules.HOOKS or not callable(function):
        return None, f"the plugin defines no {hook}"
    copies: list[object] = json.loads(json.dumps(list(inputs)))
    try:
        answer = function(*copies)
    except BaseException as error:
        return None, _error("raised ", error)
    try:
        return json.loads(json.dumps(answer, allow_nan=False)), None
    except (TypeError, ValueError, RecursionError) as error:
        return None, _error("not JSON: ", error)


def _inputs(item: Mapping[str, object]) -> tuple[str, list[object]]:
    hook = str(item.get("hook", ""))
    second = item.get("tool") if hook == "on_call" else item.get("result")
    return hook, [item.get("call"), second]


def _json_answer(answer: object) -> tuple[object, str | None]:
    try:
        return json.loads(json.dumps(answer, allow_nan=False)), None
    except (TypeError, ValueError, RecursionError) as error:
        return None, _error("not JSON: ", error)


def _arguments_v1(hook: str, event: Mapping[str, object]) -> list[object] | None:
    if hook == "on_call":
        return [event.get("call"), event.get("tool")]
    if hook == "on_result":
        return [event.get("call"), event.get("result")]
    return None


def call_v2(
    namespace: Mapping[str, object],
    hook: str,
    event: object,
    state: object,
    broker: object,
    protocol: str = rules.PROTOCOL_V2,
) -> tuple[object, str | None]:
    """(answer, error): one hook on JSON copies of the event and state (note 108): `tools()`,
    `run(event, state, broker)`, any other hook `(event, state)`. A version 1 plugin's hooks
    get the call and the tool or result out of the same event, as they always did."""
    function = namespace.get(hook)
    known = rules.HOOKS_V2 if protocol == rules.PROTOCOL_V2 else rules.HOOKS
    if hook not in known or not callable(function):
        return None, f"the plugin defines no {hook}"
    empty: dict[str, object] = {}
    copied, failed = _json_answer([
        cast("dict[str, object]", event) if isinstance(event, dict) else empty,
        cast("dict[str, object]", state) if isinstance(state, dict) else empty,
    ])  # fmt: skip
    if failed is not None:
        return None, failed
    event_copy, state_copy = cast("list[dict[str, object]]", copied)
    if protocol != rules.PROTOCOL_V2:
        arguments = _arguments_v1(hook, event_copy)
    elif hook == "tools":
        arguments = []
    elif hook == "run":
        arguments = [event_copy, state_copy, broker]
    else:
        arguments = [event_copy, state_copy]
    if arguments is None:
        return None, f"a version 1 plugin has no {hook}"
    try:
        answer = function(*arguments)
    except BaseException as error:
        return None, _error("raised ", error)
    return _json_answer(answer)


def _request_plugin(request: Mapping[str, object]) -> tuple[str, list[str], str]:
    hooks = request.get("hooks")
    listed = [str(h) for h in cast("list[object]", hooks)] if isinstance(hooks, list) else []
    return str(request.get("source", "")), listed, str(request.get("plugin", "plugin"))


def batch(request: Mapping[str, object], *, check: bool = True) -> dict[str, object]:
    """Many hook calls in this one process, in order (the suite runner's child)."""
    source, hooks, name = _request_plugin(request)
    namespace, problems, error = load(source, hooks, name, check=check)
    found = request.get("inputs")
    items = cast("list[Mapping[str, object]]", found) if isinstance(found, list) else []
    if namespace is None:
        return {"answers": [], "problems": problems, "error": error or "refused"}
    answers: list[dict[str, object]] = []
    for item in items:
        hook, inputs = _inputs(item)
        answer, failed = call_hook(namespace, hook, inputs)
        answers.append({"answer": answer, "error": failed})
    return {"answers": answers, "problems": [], "error": None}


def serve(payload: bytes, worker: Path) -> bytes:
    """The `plugin` entry point. Failures of the plugin are data, never a crash."""
    request = cast("dict[str, object]", json.loads(payload))
    operation = request.get("op")
    if operation == "test":
        suite: Any = _sibling("plugin_suite", "habitat_sandbox.plugin_suite")
        return json.dumps(suite.run(request, worker), sort_keys=True).encode()
    if operation in ("sealed", "replay"):
        ladder: Any = _sibling("plugin_ladder", "habitat_sandbox.plugin_ladder")
        found = (
            ladder.sealed(request, worker)
            if operation == "sealed"
            else ladder.replay(request, worker)
        )
        return json.dumps(found, sort_keys=True).encode()
    if operation == "batch":
        return json.dumps(batch(request), sort_keys=True).encode()
    source, hooks, name = _request_plugin(request)
    if operation == "load":
        protocol = str(request.get("protocol") or rules.PROTOCOL)
        declared = (
            rules.declared_hooks_v2 if protocol == rules.PROTOCOL_V2 else rules.declared_hooks
        )
        problems = source_check(source, hooks, protocol, request.get("manifest"))
        return json.dumps(
            {"hooks": declared(source), "problems": problems, "error": None},
            sort_keys=True,
        ).encode()
    if operation != "call":
        return json.dumps({"error": f"unknown operation {operation!r}"}).encode()
    namespace, problems, error = load(source, hooks, name)
    response: dict[str, object] = {"answer": None, "problems": problems, "error": error}
    if namespace is not None:
        hook, inputs = _inputs(request)
        response["answer"], response["error"] = call_hook(namespace, hook, inputs)
    elif problems:
        response["error"] = "refused: " + "; ".join(rules.render(p) for p in problems)
    return json.dumps(response, sort_keys=True).encode()
