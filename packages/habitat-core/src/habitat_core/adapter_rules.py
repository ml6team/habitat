"""An adapter's rules, standard library only (design note 163 §3 and §6).

One rule set in two places, as `plugin_rules`: the loader imports this module, and the sandbox
mounts this same file read-only beside its worker, which loads it by path and checks every
adapter again before executing any of it. So this module imports nothing but the standard
library, and nothing else from Habitat.

- `source_check`: the report's source check, made by the loader before anything runs: the
  source parses, is within the size limit and imports only listed modules (B163.1).
- `source_problems`: every rule, checked again by the sandbox's worker; a problem there ends
  the call as a violation (B163.2).
- `reserved`: the attributes an adapter may not set (B163.3); the loader sets the ones it needs.
- The limits of one group (B163.13), and the screen of a fixture and an adapter's literals
  against a staged source (B163.7) as constants.

Problems are plain dicts (`rule`, `message`, `line`), so the worker can use them as they are.
"""

import ast
from collections.abc import Sequence

INTERCHANGE = 1
ENTRYPOINT = "adapt"
KIT = "adapter_kit"
SOURCE_LIMIT = 60_000

# The limits of one group in the sandbox (§6).
CPU_SECONDS = 10.0
MEMORY_BYTES = 256 * 1024 * 1024
RECORDS = 50_000
ITEMS_BYTES = 64 * 1024 * 1024
LIMITS = ("cpu", "memory", "records", "items")

# A fixture or an adapter's literal may hold no value of the staged source this long or
# longer, unless the value is in more than this share of the source's records (§9).
LITERAL_CHARACTERS = 12
COMMON_SHARE = 0.01

# Every module an adapter may import, with the names it may import from it or read on it. The
# sandbox gives an adapter views of these modules that hold these names only. No clock, no
# randomness and no I/O is among them: `uuid` offers the name-based versions alone.
# fmt: off
ALLOWED: dict[str, frozenset[str]] = {
    "__future__": frozenset({"annotations"}),
    KIT: frozenset({"kit"}),
    "collections": frozenset(
        {"ChainMap", "Counter", "OrderedDict", "abc", "defaultdict", "deque", "namedtuple"}
    ),
    "collections.abc": frozenset(
        {"Callable", "Iterable", "Iterator", "Mapping", "MutableMapping", "Sequence", "Set"}
    ),
    "dataclasses": frozenset(
        {"asdict", "astuple", "dataclass", "field", "fields", "is_dataclass", "replace"}
    ),
    "datetime": frozenset(
        {"MAXYEAR", "MINYEAR", "UTC", "date", "datetime", "time", "timedelta", "timezone"}
    ),
    "decimal": frozenset(
        {"Decimal", "InvalidOperation", "ROUND_DOWN", "ROUND_HALF_EVEN", "ROUND_HALF_UP"}
    ),
    "hashlib": frozenset({"blake2b", "md5", "sha1", "sha256", "sha512"}),
    "itertools": frozenset(
        {
            "accumulate", "batched", "chain", "combinations", "compress", "count", "dropwhile",
            "filterfalse", "groupby", "islice", "pairwise", "product", "repeat", "starmap",
            "takewhile", "zip_longest",
        }
    ),
    "json": frozenset({"JSONDecodeError", "dumps", "loads"}),
    "math": frozenset(
        {
            "ceil", "copysign", "e", "exp", "fabs", "floor", "fmod", "fsum", "gcd", "inf",
            "isclose", "isfinite", "isinf", "isnan", "isqrt", "log", "log10", "log2", "nan",
            "pi", "pow", "prod", "sqrt", "trunc",
        }
    ),
    "re": frozenset(
        {
            "A", "ASCII", "DOTALL", "I", "IGNORECASE", "M", "MULTILINE", "Match", "Pattern", "S",
            "VERBOSE", "X", "compile", "error", "escape", "findall", "finditer", "fullmatch",
            "match", "search", "split", "sub", "subn",
        }
    ),
    "typing": frozenset(
        {
            "Any", "Callable", "Final", "Iterable", "Iterator", "Literal", "Mapping",
            "NamedTuple", "Optional", "Sequence", "TypedDict", "Union", "cast",
        }
    ),
    "uuid": frozenset(
        {"NAMESPACE_DNS", "NAMESPACE_OID", "NAMESPACE_URL", "NAMESPACE_X500", "UUID", "uuid3",
         "uuid5"}
    ),
}
# fmt: on

# Builtins that reach code, the environment, frames, I/O, or a value that differs between runs.
DENIED_NAMES = frozenset(
    {
        "__import__", "breakpoint", "compile", "copyright", "credits", "delattr", "dir", "eval",
        "exec", "exit", "getattr", "globals", "hash", "help", "id", "input", "license", "locals",
        "memoryview", "open", "print", "quit", "setattr", "vars",
    }
)  # fmt: skip
# Attributes that reach frames, code, a module's own imports or a clock. Every attribute
# starting with `_` is refused too.
DENIED_ATTRIBUTES = frozenset(
    {
        "ag_frame", "builtins", "cr_frame", "environ", "f_back", "f_builtins", "f_code",
        "f_globals", "f_locals", "format_map", "gi_code", "gi_frame", "importlib", "inspect",
        "modules", "mro", "now", "os", "subprocess", "sys", "tb_frame", "tb_next", "today",
        "utcnow",
    }
)  # fmt: skip
TOP_LEVEL = (ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Assign, ast.AnnAssign)
ASYNC = (ast.AsyncFunctionDef, ast.AsyncFor, ast.AsyncWith, ast.Await)

# Attributes the loader sets and an adapter may not (§2): what a run, a load and the sealed
# zone are, and where a span came from.
RESERVED = frozenset(
    {
        "habitat.run", "habitat.episode", "habitat.sealed", "habitat.meter", "habitat.load",
        "habitat.adapter", "habitat.environment",
    }
)  # fmt: skip
RESERVED_PREFIXES = ("habitat.source.", "habitat.partition", "habitat.load.", "habitat.adapter.")

Problem = dict[str, str | int]


def reserved(name: str) -> bool:
    """Whether an adapter may not set this attribute: the loader's, or one naming a partition."""
    return (
        name in RESERVED
        or name.startswith(RESERVED_PREFIXES)
        or (name.startswith("habitat.") and "partition" in name)
    )


def _problem(rule: str, message: str, line: int) -> Problem:
    return {"rule": rule, "message": message, "line": line}


def _denied_attribute(name: str) -> bool:
    return name.startswith("_") or name in DENIED_ATTRIBUTES


def _import_problems(node: ast.Import | ast.ImportFrom) -> list[Problem]:
    line = node.lineno
    if isinstance(node, ast.Import):
        return [
            _problem("import", f"an adapter may not import {alias.name}", line)
            for alias in node.names
            if alias.name not in ALLOWED
        ]
    module = node.module or ""
    if node.level or module not in ALLOWED:
        return [
            _problem("import", f"an adapter may not import from {'.' * node.level}{module}", line)
        ]
    return [
        _problem("import", f"an adapter may not import {alias.name} from {module}", line)
        for alias in node.names
        if alias.name not in ALLOWED[module]
    ]


def _node_problems(node: ast.AST) -> list[Problem]:
    line = getattr(node, "lineno", 0)
    if isinstance(node, ast.Name) and (
        node.id in DENIED_NAMES or (node.id.startswith("__") and node.id.endswith("__"))
    ):
        return [_problem("name", f"an adapter may not use {node.id}", line)]
    if isinstance(node, ast.Attribute) and _denied_attribute(node.attr):
        return [_problem("attribute", f"an adapter may not reach the attribute {node.attr}", line)]
    if isinstance(node, ast.MatchClass):
        return [
            _problem("attribute", f"an adapter may not reach the attribute {name}", line)
            for name in node.kwd_attrs
            if _denied_attribute(name)
        ]
    if isinstance(node, ASYNC):
        return [_problem("statement", "an adapter is plain functions, never async", line)]
    if isinstance(node, ast.Global | ast.Nonlocal):
        return [_problem("statement", "an adapter keeps no state between groups", line)]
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
                    "an adapter's top level holds only imports, definitions and assignments",
                    node.lineno,
                )
            )
    return found


def _entrypoint_problems(tree: ast.Module) -> list[Problem]:
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == ENTRYPOINT]
    if not found:
        return [_problem("entrypoint", f"an adapter defines {ENTRYPOINT}(group)", 1)]
    node = found[-1]
    arguments = node.args
    positional = len(arguments.posonlyargs) + len(arguments.args)
    if (
        positional != 1
        or arguments.vararg
        or arguments.kwarg
        or arguments.kwonlyargs
        or arguments.defaults
    ):
        return [_problem("entrypoint", f"{ENTRYPOINT} takes exactly one parameter, the group", 1)]
    return []


def _parsed(source: str) -> ast.Module | Problem:
    if len(source) > SOURCE_LIMIT:
        return _problem("size", f"an adapter's source is at most {SOURCE_LIMIT} characters", 1)
    try:
        return ast.parse(source, filename="<adapter>", mode="exec")
    except SyntaxError as error:
        return _problem("syntax", f"not Python: {error.msg}", error.lineno or 1)


def _sorted(found: list[Problem]) -> list[Problem]:
    return sorted(found, key=lambda p: (int(p["line"]), str(p["rule"]), str(p["message"])))


def source_check(source: str) -> list[Problem]:
    """The report's source check (§6), made before any of the source runs: it parses, it is
    within the size limit and it imports only listed modules. Every other rule is the
    sandbox's (`source_problems`). Nothing in the source is executed."""
    tree = _parsed(source)
    if not isinstance(tree, ast.Module):
        return [tree]
    return _sorted(
        [p for n in ast.walk(tree) if isinstance(n, ast.Import | ast.ImportFrom)
         for p in _import_problems(n)]
    )  # fmt: skip


def source_problems(source: str) -> list[Problem]:
    """Every reason this source may not run as an adapter; empty when it may. The sandbox's
    worker checks it again before any of it runs. Nothing in the source is executed."""
    tree = _parsed(source)
    if not isinstance(tree, ast.Module):
        return [tree]
    found = _statement_problems(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            found.extend(_import_problems(node))
        else:
            found.extend(_node_problems(node))
    found.extend(_entrypoint_problems(tree))
    return _sorted(found)


def render(problem: Problem) -> str:
    return f"line {problem['line']}: {problem['rule']}: {problem['message']}"


def literals(source: str) -> list[tuple[int, str]]:
    """The string literals of a source with their lines, for the screen of §9 (B163.7)."""
    try:
        tree = ast.parse(source, filename="<adapter>", mode="exec")
    except SyntaxError:
        return []
    return sorted(
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def screened(values: Sequence[str]) -> list[str]:
    """The values long enough to be case data (§9)."""
    return [v for v in values if len(v) >= LITERAL_CHARACTERS]
