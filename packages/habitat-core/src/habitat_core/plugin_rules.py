"""The plugin protocol's rules, standard library only (design notes 051 and 052).

One rule set in two places: control, the learner and the rollout import this module, and the
sandbox runner mounts this same file read-only beside its worker, which loads it by path and
checks every plugin again before executing any of it. So this module imports nothing but the
standard library, and nothing else from Habitat.

- `source_problems`: the AST check a plugin's source passes before any of it runs.
- `call_decision` and `result_decision`: what a hook's answer means, or why it is refused.
- `suite_digest`: the version of a plugin's suite, from its files.
- Protocol version 2 (design note 108): `KIND_HOOKS`, `source_problems_v2`, `declared_hooks_v2`
  and `answer_v2`, what a version 2 hook's answer means, its state included.

Problems are plain dicts (`rule`, `message`, `line`), so the worker can use them as they are.
"""

import ast
import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import cast

PROTOCOL = "habitat.plugin/1"
ENTRYPOINT = "plugin"
HOOKS: tuple[str, ...] = ("on_call", "on_result")
SOURCE_LIMIT = 20_000
TEXT_LIMIT = 500
DECISION_LIMIT = 65_536

# Design note 108: protocol version 2's hooks, their positional parameters, and the hooks each
# kind of the closed grammar may define. `run` takes the broker as its third parameter.
PROTOCOL_V2 = "habitat.plugin/2"
HOOKS_V2: tuple[str, ...] = ("on_call", "on_result", "on_reply", "before_model", "tools", "run")
PARAMETERS_V2: dict[str, int] = {
    "on_call": 2,
    "on_result": 2,
    "on_reply": 2,
    "before_model": 2,
    "tools": 0,
    "run": 3,
}
KIND_HOOKS: dict[str, tuple[str, ...]] = {
    "argument_repair": ("on_call",),
    "error_blocking": ("on_call",),
    "prerequisite_guard": ("on_call",),
    "result_shaping": ("on_result",),
    "composite_tool": ("tools", "run"),
    "compaction": ("before_model",),
    "notes_memory": ("tools", "run"),
    "plan_recitation": ("before_model",),
    "reply_check": ("on_reply",),
    "write_verifier": ("on_call",),
    "retrieval": ("before_model", "tools", "run"),
    "sub_agent": ("tools", "run"),
}
BROKER = "broker"

# Every module a plugin may import, with the names it may import from it or read on it. The
# sandbox gives a plugin views of these modules that hold these names only, so a module's own
# imports (`json.codecs`, `typing.sys`) are out of reach even through an attribute.
# fmt: off
ALLOWED: dict[str, frozenset[str]] = {
    "__future__": frozenset({"annotations"}),
    "bisect": frozenset(
        {"bisect", "bisect_left", "bisect_right", "insort", "insort_left", "insort_right"}
    ),
    "collections": frozenset(
        {"ChainMap", "Counter", "OrderedDict", "abc", "defaultdict", "deque", "namedtuple"}
    ),
    "collections.abc": frozenset(
        {
            "Callable",
            "Collection",
            "Container",
            "Hashable",
            "Iterable",
            "Iterator",
            "Mapping",
            "MutableMapping",
            "MutableSequence",
            "MutableSet",
            "Sequence",
            "Set",
            "Sized",
        }
    ),
    "copy": frozenset({"copy", "deepcopy"}),
    "dataclasses": frozenset(
        {"asdict", "astuple", "dataclass", "field", "fields", "is_dataclass", "replace"}
    ),
    "decimal": frozenset(
        {"Decimal", "InvalidOperation", "ROUND_DOWN", "ROUND_HALF_EVEN", "ROUND_HALF_UP"}
    ),
    "difflib": frozenset({"SequenceMatcher", "get_close_matches", "ndiff", "unified_diff"}),
    "enum": frozenset({"Enum", "Flag", "IntEnum", "IntFlag", "StrEnum", "auto", "unique"}),
    "fractions": frozenset({"Fraction"}),
    "functools": frozenset({"cache", "cmp_to_key", "lru_cache", "partial", "reduce"}),
    "heapq": frozenset(
        {"heapify", "heappop", "heappush", "heapreplace", "merge", "nlargest", "nsmallest"}
    ),
    "itertools": frozenset(
        {
            "accumulate",
            "batched",
            "chain",
            "combinations",
            "combinations_with_replacement",
            "compress",
            "count",
            "cycle",
            "dropwhile",
            "filterfalse",
            "groupby",
            "islice",
            "pairwise",
            "permutations",
            "product",
            "repeat",
            "starmap",
            "takewhile",
            "tee",
            "zip_longest",
        }
    ),
    "json": frozenset({"JSONDecodeError", "dumps", "loads"}),
    "math": frozenset(
        {
            "ceil",
            "comb",
            "copysign",
            "e",
            "exp",
            "fabs",
            "factorial",
            "floor",
            "fmod",
            "fsum",
            "gcd",
            "inf",
            "isclose",
            "isfinite",
            "isinf",
            "isnan",
            "isqrt",
            "lcm",
            "log",
            "log10",
            "log2",
            "modf",
            "nan",
            "perm",
            "pi",
            "pow",
            "prod",
            "sqrt",
            "tau",
            "trunc",
        }
    ),
    "re": frozenset(
        {
            "A",
            "ASCII",
            "DOTALL",
            "I",
            "IGNORECASE",
            "M",
            "MULTILINE",
            "Match",
            "Pattern",
            "S",
            "UNICODE",
            "VERBOSE",
            "X",
            "compile",
            "error",
            "escape",
            "findall",
            "finditer",
            "fullmatch",
            "match",
            "search",
            "split",
            "sub",
            "subn",
        }
    ),
    "statistics": frozenset(
        {"fmean", "mean", "median", "mode", "multimode", "pstdev", "quantiles", "stdev"}
    ),
    "textwrap": frozenset({"dedent", "fill", "indent", "shorten", "wrap"}),
    "typing": frozenset(
        {
            "TYPE_CHECKING",
            "Annotated",
            "Any",
            "Callable",
            "ClassVar",
            "Final",
            "Generic",
            "Iterable",
            "Iterator",
            "Literal",
            "Mapping",
            "NamedTuple",
            "Never",
            "NoReturn",
            "NotRequired",
            "Optional",
            "Protocol",
            "Required",
            "Self",
            "Sequence",
            "TypeAlias",
            "TypeVar",
            "TypedDict",
            "Union",
            "cast",
            "overload",
        }
    ),
    "unicodedata": frozenset(
        {
            "category",
            "combining",
            "decimal",
            "digit",
            "east_asian_width",
            "lookup",
            "name",
            "normalize",
            "numeric",
        }
    ),
}
# fmt: on

# Builtins that reach code, the environment, frames or I/O. `print` is here too: a plugin has
# no output but its decision.
DENIED_NAMES = frozenset(
    {
        "__import__", "breakpoint", "compile", "copyright", "credits", "delattr", "eval",
        "exec", "exit", "get_type_hints", "getattr", "globals", "help", "input", "license",
        "locals", "memoryview", "open", "print", "quit", "setattr", "vars",
    }
)  # fmt: skip
# Attributes that reach frames and code objects, modules a stdlib module imported, or other
# objects' attributes through a format string. Every attribute starting with `_` is refused too.
DENIED_ATTRIBUTES = frozenset(
    {
        "ag_await", "ag_code", "ag_frame", "bltns", "builtins", "co_code", "co_consts",
        "co_names", "codecs", "cr_await", "cr_code", "cr_frame", "cr_origin", "ctypes",
        "environ", "f_back", "f_builtins", "f_code", "f_globals", "f_locals", "f_trace",
        "format", "format_map", "gc", "gi_code", "gi_frame", "gi_yieldfrom", "importlib",
        "inspect", "io", "marshal", "modules", "mro", "multiprocessing", "nt", "os",
        "pathlib", "pickle", "posix", "shutil", "signal", "socket", "subprocess", "sys",
        "tb_frame", "tb_next", "tempfile", "threading", "types", "weakref",
    }
)  # fmt: skip
TOP_LEVEL = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign)
ASYNC = (ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.Await)

Problem = dict[str, str | int]


def _problem(rule: str, message: str, line: int) -> Problem:
    return {"rule": rule, "message": message, "line": line}


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _denied_attribute(name: str) -> bool:
    return name.startswith("_") or name in DENIED_ATTRIBUTES


def _import_problems(node: ast.Import | ast.ImportFrom) -> list[Problem]:
    line = node.lineno
    if isinstance(node, ast.Import):
        return [
            _problem("import", f"a plugin may not import {alias.name}", line)
            for alias in node.names
            if alias.name not in ALLOWED
        ]
    module = node.module or ""
    if node.level or module not in ALLOWED:
        return [
            _problem("import", f"a plugin may not import from {'.' * node.level}{module}", line)
        ]
    return [
        _problem("import", f"a plugin may not import {alias.name} from {module}", line)
        for alias in node.names
        if alias.name not in ALLOWED[module]
    ]


def _node_problems(node: ast.AST) -> list[Problem]:
    line = getattr(node, "lineno", 0)
    if isinstance(node, ast.Import | ast.ImportFrom):
        return _import_problems(node)
    if isinstance(node, ast.Name) and (node.id in DENIED_NAMES or _is_dunder(node.id)):
        return [_problem("name", f"a plugin may not use {node.id}", line)]
    if isinstance(node, ast.Attribute) and _denied_attribute(node.attr):
        return [_problem("attribute", f"a plugin may not reach the attribute {node.attr}", line)]
    if isinstance(node, ast.MatchClass):
        # `case object(__class__=found)` reads an attribute without an `ast.Attribute` node.
        return [
            _problem("attribute", f"a plugin may not reach the attribute {name}", line)
            for name in node.kwd_attrs
            if _denied_attribute(name)
        ]
    if isinstance(node, ASYNC):
        return [_problem("statement", "a plugin's hooks are plain functions, never async", line)]
    return []


def _statement_problems(tree: ast.Module) -> list[Problem]:
    found: list[Problem] = []
    for index, node in enumerate(tree.body):
        docstring = (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        )
        if not docstring and not isinstance(node, TOP_LEVEL):
            found.append(
                _problem(
                    "statement",
                    "a plugin's top level holds only imports, definitions and assignments",
                    node.lineno,
                )
            )
    return found


def _hook_defs(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in HOOKS
    }


def _hook_problems(tree: ast.Module, hooks: Sequence[str]) -> list[Problem]:
    found: list[Problem] = []
    defined = _hook_defs(tree)
    for hook in hooks:
        if hook not in HOOKS:
            found.append(_problem("hooks", f"{hook} is not a hook of {PROTOCOL}", 1))
            continue
        node = defined.get(hook)
        if node is None:
            found.append(_problem("hooks", f"the plugin declares {hook} but does not define it", 1))
            continue
        arguments = node.args
        positional = len(arguments.posonlyargs) + len(arguments.args)
        if (
            positional != 2
            or arguments.vararg
            or arguments.kwarg
            or arguments.kwonlyargs
            or arguments.defaults
        ):
            found.append(
                _problem("hooks", f"{hook} takes exactly two positional parameters", node.lineno)
            )
    found.extend(
        _problem("hooks", f"{name} is defined but the plugin does not declare it", node.lineno)
        for name, node in defined.items()
        if name not in hooks
    )
    return found


def source_problems(source: str, hooks: Sequence[str]) -> list[Problem]:
    """Every reason this source may not run as a plugin with these hooks; empty when it may.
    Nothing in the source is executed: it is parsed and walked."""
    if len(source) > SOURCE_LIMIT:
        return [_problem("size", f"a plugin's source is at most {SOURCE_LIMIT} characters", 1)]
    try:
        tree = ast.parse(source, filename="<plugin>", mode="exec")
    except SyntaxError as error:
        return [_problem("syntax", f"not Python: {error.msg}", error.lineno or 1)]
    found = _statement_problems(tree)
    for node in ast.walk(tree):
        found.extend(_node_problems(node))
    found.extend(_hook_problems(tree, hooks))
    return sorted(found, key=lambda p: (int(p["line"]), str(p["rule"]), str(p["message"])))


def declared_hooks(source: str) -> list[str]:
    """The hooks a module defines at its top level, in protocol order; none if it is not
    Python. Used to build a plugin artefact from a file; the check still decides."""
    try:
        tree = ast.parse(source, filename="<plugin>", mode="exec")
    except SyntaxError:
        return []
    defined = _hook_defs(tree)
    return [hook for hook in HOOKS if hook in defined]


def _v2_hook_defs(tree: ast.Module) -> dict[str, ast.FunctionDef]:
    return {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in HOOKS_V2
    }


def _v2_hook_problems(tree: ast.Module, hooks: Sequence[str]) -> list[Problem]:
    found: list[Problem] = []
    defined = _v2_hook_defs(tree)
    for hook in hooks:
        if hook not in HOOKS_V2:
            found.append(_problem("hooks", f"{hook} is not a hook of {PROTOCOL_V2}", 1))
            continue
        node = defined.get(hook)
        if node is None:
            found.append(_problem("hooks", f"the plugin declares {hook} but does not define it", 1))
            continue
        arguments = node.args
        names = [a.arg for a in (*arguments.posonlyargs, *arguments.args)]
        wanted = PARAMETERS_V2[hook]
        if (
            len(names) != wanted
            or arguments.vararg
            or arguments.kwarg
            or arguments.kwonlyargs
            or arguments.defaults
        ):
            found.append(
                _problem(
                    "hooks", f"{hook} takes exactly {wanted} positional parameters", node.lineno
                )
            )
        elif hook == "run" and names[2] != BROKER:
            found.append(_problem("hooks", f"run's third parameter is named {BROKER}", node.lineno))
    found.extend(
        _problem("hooks", f"{name} is defined but the plugin does not declare it", node.lineno)
        for name, node in defined.items()
        if name not in hooks
    )
    return found


def _broker_problems(tree: ast.Module) -> list[Problem]:
    """`broker` may only be called as `broker.call(...)`: never stored, returned, passed on or
    read for anything else (design note 108 §1)."""
    parents: dict[ast.AST, ast.AST] = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }
    found: list[Problem] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.arg == BROKER:
            function = parents.get(parents.get(node, node))
            if not (isinstance(function, ast.FunctionDef) and function.name == "run"):
                found.append(_problem("broker", "only run takes the broker", node.lineno))
        if not (isinstance(node, ast.Name) and node.id == BROKER):
            continue
        attribute = parents.get(node)
        call = parents.get(attribute) if attribute is not None else None
        called = (
            isinstance(attribute, ast.Attribute)
            and attribute.attr == "call"
            and isinstance(call, ast.Call)
            and call.func is attribute
        )
        if not called:
            found.append(
                _problem("broker", "the broker may only be called: broker.call(...)", node.lineno)
            )
    return found


def source_problems_v2(source: str, hooks: Sequence[str]) -> list[Problem]:
    """Every reason this source may not run as a version 2 plugin with these hooks; empty when
    it may. As `source_problems`, with version 2's hooks and the broker rule."""
    if len(source) > SOURCE_LIMIT:
        return [_problem("size", f"a plugin's source is at most {SOURCE_LIMIT} characters", 1)]
    try:
        tree = ast.parse(source, filename="<plugin>", mode="exec")
    except SyntaxError as error:
        return [_problem("syntax", f"not Python: {error.msg}", error.lineno or 1)]
    found = _statement_problems(tree)
    for node in ast.walk(tree):
        found.extend(_node_problems(node))
    found.extend(_v2_hook_problems(tree, hooks))
    found.extend(_broker_problems(tree))
    return sorted(found, key=lambda p: (int(p["line"]), str(p["rule"]), str(p["message"])))


def declared_hooks_v2(source: str) -> list[str]:
    """The version 2 hooks a module defines at its top level, in protocol order."""
    try:
        tree = ast.parse(source, filename="<plugin>", mode="exec")
    except SyntaxError:
        return []
    defined = _v2_hook_defs(tree)
    return [hook for hook in HOOKS_V2 if hook in defined]


def render(problem: Problem) -> str:
    return f"line {problem['line']}: {problem['rule']}: {problem['message']}"


# --- Decisions -------------------------------------------------------------------------------

Decision = tuple[str, object]


def _json_size(value: object) -> int | None:
    try:
        return len(json.dumps(value, sort_keys=True, allow_nan=False))
    except (TypeError, ValueError):
        return None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and 0 < len(value.strip()) <= TEXT_LIMIT else None


def _checked(decision: object, hook: str) -> dict[str, object] | str:
    if not isinstance(decision, dict):
        return f"the {hook} decision is not a JSON object"
    decision = cast("dict[object, object]", decision)
    size = _json_size(decision)
    if size is None:
        return f"the {hook} decision is not JSON"
    if size > DECISION_LIMIT:
        return f"the {hook} decision is larger than {DECISION_LIMIT} bytes"
    # JSON objects have text keys: `_json_size` refused anything else.
    return {str(key): value for key, value in decision.items()}


def call_decision(call: Mapping[str, object], decision: object) -> Decision:
    """What an `on_call` answer means: ("pass", None), ("call", arguments), ("refuse", reason),
    or ("error", why it is refused). A call keeps its tool's name."""
    if decision is None:
        return "pass", None
    checked = _checked(decision, "on_call")
    if isinstance(checked, str):
        return "error", checked
    if set(checked) == {"refusal"}:
        reason = _text(checked["refusal"])
        if reason is None:
            return "error", f"a refusal is text of 1 to {TEXT_LIMIT} characters"
        return "refuse", reason
    if set(checked) != {"name", "arguments"}:
        return "error", "an on_call decision is a call (name, arguments) or a refusal"
    if checked["name"] != call.get("name"):
        return "error", "the decision renames the tool; a plugin keeps the call's name"
    arguments = checked["arguments"]
    if not isinstance(arguments, dict):
        return "error", "the decision's arguments are not a JSON object"
    arguments = cast("dict[str, object]", arguments)
    if arguments == call.get("arguments"):
        return "pass", None
    return "call", arguments


def result_decision(result: Mapping[str, object], decision: object) -> Decision:
    """What an `on_result` answer means: ("pass", None), ("result", content), ("note", text),
    or ("error", why it is refused). A result keeps its error flag."""
    if decision is None:
        return "pass", None
    checked = _checked(decision, "on_result")
    if isinstance(checked, str):
        return "error", checked
    if set(checked) == {"note"}:
        note = _text(checked["note"])
        if note is None:
            return "error", f"a note is text of 1 to {TEXT_LIMIT} characters"
        return "note", note
    if not set(checked) <= {"content", "error"} or "content" not in checked:
        return "error", "an on_result decision is a result (content, error) or a note"
    if "error" in checked and checked["error"] != result.get("error"):
        return "error", "the decision flips the result's error flag; a plugin keeps it"
    content = checked["content"]
    if not isinstance(content, str):
        return "error", "the decision's content is not text"
    if content == result.get("content"):
        return "pass", None
    return "result", content


# Design note 108 §2: a version 2 answer is a decision and, optionally, the plugin's next state.
Answer = tuple[str, object, "dict[str, object] | None"]
# The decision keys each hook may answer with; an empty object passes.
ANSWER_KEYS: dict[str, tuple[frozenset[str], ...]] = {
    "on_call": (frozenset({"arguments"}), frozenset({"refusal"})),
    "on_result": (frozenset({"content"}), frozenset({"note"})),
    "on_reply": (frozenset({"note"}),),
    "before_model": (frozenset({"edits"}),),
    "run": (frozenset({"content"}), frozenset({"content", "error"})),
}


def state_bytes(state: object) -> int | None:
    """A state's size as canonical JSON, or none when it is not a JSON object."""
    if not isinstance(state, dict):
        return None
    return _json_size(cast("dict[str, object]", state))


def answer_v2(hook: str, answer: object, state_cap: int) -> Answer:
    """What a version 2 hook's answer means: (kind, value, next state or none), where kind is
    `pass`, `call` (arguments), `refuse`, `result` (content, or for `run` content and error),
    `note`, `edits` or `tools`; or ("error", why, None)."""
    if hook == "tools":
        if not isinstance(answer, list):
            return "error", "tools() answers a list of tools", None
        return "tools", cast("list[object]", answer), None
    if answer is None:
        return "pass", None, None
    checked = _checked(answer, hook)
    if isinstance(checked, str):
        return "error", checked, None
    state: dict[str, object] | None = None
    if "state" in checked:
        size = state_bytes(checked["state"])
        if size is None:
            return "error", "the state is not a JSON object", None
        if size > state_cap:
            return "error", f"the state is {size} bytes, over its cap of {state_cap}", None
        state = cast("dict[str, object]", checked["state"])
    decision = {k: v for k, v in checked.items() if k != "state"}
    keys = frozenset(decision)
    if not keys:
        return "pass", None, state
    if keys not in ANSWER_KEYS.get(hook, ()):
        return "error", f"{hook} may answer {_answer_shapes(hook)}, not {sorted(keys)}", None
    if "refusal" in keys or "note" in keys:
        name = "refusal" if "refusal" in keys else "note"
        text = _text(decision[name])
        if text is None:
            return "error", f"a {name} is text of 1 to {TEXT_LIMIT} characters", None
        return ("refuse" if name == "refusal" else "note"), text, state
    if "arguments" in keys:
        arguments = decision["arguments"]
        if not isinstance(arguments, dict):
            return "error", "the arguments are not a JSON object", None
        return "call", cast("dict[str, object]", arguments), state
    if "edits" in keys:
        edits = decision["edits"]
        if not isinstance(edits, list):
            return "error", "the edits are a list", None
        return "edits", cast("list[object]", edits), state
    content = decision["content"]
    if not isinstance(content, str):
        return "error", "the content is not text", None
    error = decision.get("error", False)
    if not isinstance(error, bool):
        return "error", "the error flag is true or false", None
    return "result", {"content": content, "error": error} if hook == "run" else content, state


def _answer_shapes(hook: str) -> str:
    shapes = ANSWER_KEYS.get(hook, ())
    return " or ".join("{" + ", ".join(sorted(s)) + "}" for s in shapes) or "nothing"


# --- Suites ----------------------------------------------------------------------------------


def suite_digest(files: Mapping[str, bytes]) -> str:
    """A suite's version: SHA-256 over its sorted file names and their contents' digests."""
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[name]).hexdigest().encode("ascii") + b"\n")
    return "sha256:" + digest.hexdigest()
