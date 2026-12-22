"""The kit an adapter builds its items with, and the loop that runs an adapter (design note
163 §2, §3 and §6). Standard library only.

One file in three places: the loader imports it as `habitat_core.adapter_kit`; the sandbox
mounts it read-only beside its worker; and an agent may copy it beside its adapter and import
it as `adapter_kit`, to test on its own machine with the same code. An adapter sees only `kit`.

- `kit`: the builders `span`, `evaluation`, `skip`, `event`, `message`, `messages` and
  `tool_call`, which check their fields as they build and raise `KitError` naming the records;
  the readers of what sources do to values, `nanos`, `typed`, `json_object` and `text`;
  `otlp_value` and `otlp_attributes`, for OTLP JSON's values; and `key`, for keys made of
  several fields.
- `Record`: a read-only record that notes which of its fields were read. Reading a field
  notes it; iterating a record, or turning it into JSON, notes every field under it.
- `instantiate`: an adapter's source as its `adapt` function, run with restricted builtins and
  views of the listed modules. `run`: that function over groups, twice, with each group's
  items, the fields read and whether the two passes agree. The sandbox's worker adds its
  limits around each call.
"""

import builtins
import hashlib
import importlib
import json
import math
import re
import types
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from habitat_core import adapter_rules as rules
else:
    try:  # the loader and the tests: the package's module
        from habitat_core import adapter_rules as rules
    except ImportError:  # the sandbox, and an agent's copy: the file beside this one
        import adapter_rules as rules

STATUSES = ("ok", "error", "unset")
GIVERS = ("judge", "person", "signal", "verifier")
TOKEN_ATTRIBUTE = re.compile(r"gen_ai\.usage\.[a-z_.]*tokens")
MAX_ERROR = 300


class KitError(ValueError):
    """An item the kit refused to build, with the records it was built from."""

    def __init__(self, message: str, records: Sequence[str] = ()) -> None:
        super().__init__(message)
        self.records = tuple(records)


# --- Records that note what is read ----------------------------------------------------------


class Record(dict[str, Any]):
    """A record as an adapter sees it: a mapping that cannot be changed and notes the paths
    read. `pointer` says where it came from (`<file>#<ordinal>`)."""

    __slots__ = ("_path", "_reads", "pointer")

    def __init__(
        self, data: Mapping[str, Any], pointer: str, reads: set[str] | None = None, path: str = ""
    ) -> None:
        super().__init__(data)
        self.pointer = pointer
        self._reads: set[str] = set() if reads is None else reads
        self._path = path

    @property
    def reads(self) -> frozenset[str]:
        return frozenset(self._reads)

    def _at(self, key: object) -> str:
        return f"{self._path}{key}"

    def _wrapped(self, key: object, value: object, note: bool) -> Any:
        path = self._at(key)
        if isinstance(value, dict):
            if note:
                self._reads.add(path)
            return Record(cast(dict[str, Any], value), self.pointer, self._reads, f"{path}.")
        if isinstance(value, list):
            if note:
                self._reads.add(path)
            return RecordList(cast(list[Any], value), self.pointer, self._reads, f"{path}[]")
        self._reads.add(path)
        return value

    def __getitem__(self, key: str) -> Any:
        return self._wrapped(key, super().__getitem__(key), note=False)

    def get(self, key: str, default: Any = None) -> Any:  # type: ignore[override]
        if super().__contains__(key):
            return self[key]
        return default

    def __iter__(self) -> Iterator[str]:
        keys = list(super().keys())
        self._reads.update(self._at(k) for k in keys)
        return iter(keys)

    def keys(self) -> Any:  # type: ignore[override]
        return list(iter(self))

    def values(self) -> Any:  # type: ignore[override]
        return [self._wrapped(k, v, note=True) for k, v in super().items()]

    def items(self) -> Any:  # type: ignore[override]
        return [(k, self._wrapped(k, v, note=True)) for k, v in super().items()]

    def _refused(self, *_: object, **__: object) -> Any:
        raise TypeError("a record cannot be changed")

    __setitem__ = __delitem__ = update = pop = popitem = clear = setdefault = _refused  # type: ignore[assignment]


class RecordList(list[Any]):
    """A list inside a record: its elements are wrapped as they are read."""

    __slots__ = ("_path", "_reads", "pointer")

    def __init__(self, data: Iterable[Any], pointer: str, reads: set[str], path: str) -> None:
        super().__init__(data)
        self.pointer = pointer
        self._reads = reads
        self._path = path

    def _wrapped(self, value: object) -> Any:
        if isinstance(value, dict):
            return Record(cast(dict[str, Any], value), self.pointer, self._reads, f"{self._path}.")
        if isinstance(value, list):
            return RecordList(cast(list[Any], value), self.pointer, self._reads, f"{self._path}[]")
        self._reads.add(self._path)
        return value

    def __getitem__(self, index: Any) -> Any:  # type: ignore[override]
        found = super().__getitem__(index)
        if isinstance(index, slice):
            return [self._wrapped(v) for v in cast(list[Any], found)]
        return self._wrapped(found)

    def __iter__(self) -> Iterator[Any]:
        return iter([self._wrapped(v) for v in super().__iter__()])

    def _refused(self, *_: object, **__: object) -> Any:
        raise TypeError("a record cannot be changed")

    __setitem__ = __delitem__ = append = extend = insert = pop = remove = clear = _refused  # type: ignore[assignment]
    sort = reverse = __iadd__ = __imul__ = _refused  # type: ignore[assignment]


def plain(value: object) -> Any:
    """A value as plain JSON data: records and their lists unwrapped, every field under them
    noted as read; tuples as lists. Anything that is not JSON data is refused."""
    if isinstance(value, Record):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, RecordList):
        return [plain(v) for v in value]
    if isinstance(value, Mapping):
        found = cast(Mapping[object, object], value)
        if not all(isinstance(k, str) for k in found):
            raise KitError("a mapping's keys are text")
        return {str(k): plain(v) for k, v in found.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in cast(Sequence[object], value)]
    if isinstance(value, float) and not math.isfinite(value):
        raise KitError("a number is finite")
    if value is None or isinstance(value, str | int | float | bool):
        return value
    raise KitError(f"a value of type {type(value).__name__} is not JSON data")


def pointers(records: Iterable[object]) -> list[str]:
    """The pointers of the records an item is built from, in order, once each."""
    found: list[str] = []
    for record in records:
        pointer = getattr(record, "pointer", None)
        if not isinstance(pointer, str):
            raise KitError("an item is built from records of the group")
        if pointer not in found:
            found.append(pointer)
    return found


# --- Readers of what sources do to values ----------------------------------------------------

_FRACTION = re.compile(r"(\.\d+)")


def nanos(value: object) -> int:
    """A time as Unix nanoseconds: ISO 8601 in any form (`Z`, an offset, up to nine digits of
    a second; without a zone it is UTC), or a Unix time in seconds, milliseconds, microseconds
    or nanoseconds, told apart by its size."""
    if isinstance(value, bool) or value is None:
        raise KitError(f"not a time: {value!r}")
    if isinstance(value, int | float):
        number = float(value)
        if abs(number) < 1e11:
            return round(number * 1e9)
        if abs(number) < 1e14:
            return round(number * 1e6)
        if abs(number) < 1e17:
            return round(number * 1e3)
        return int(value)
    text_ = str(value).strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text_):
        return nanos(float(text_) if "." in text_ else int(text_))
    fraction = _FRACTION.search(text_.split("T", 1)[-1]) if "T" in text_ or " " in text_ else None
    digits = fraction.group(1)[1:] if fraction else ""
    shortened = text_.replace(fraction.group(1), "", 1) if fraction else text_
    try:
        at = datetime.fromisoformat(shortened.replace("Z", "+00:00"))
    except ValueError as error:
        raise KitError(f"not a time: {text_[:40]!r}") from error
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    whole = int(at.timestamp())
    return whole * 1_000_000_000 + int((digits + "000000000")[:9])


def typed(value: object) -> Any:
    """Values back from text: "412" to 412, "0.5" to 0.5, "true" to true, "null" to none, JSON
    text of an object or a list to the mapping or list; through mappings and lists."""
    if isinstance(value, Mapping | list | tuple):
        found: Any = plain(cast(object, value))
        if isinstance(found, dict):
            return {str(k): typed(v) for k, v in cast(dict[str, Any], found).items()}
        return [typed(v) for v in cast(list[Any], found)]
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if stripped in ("true", "True"):
        return True
    if stripped in ("false", "False"):
        return False
    if stripped in ("null", "None"):
        return None
    if re.fullmatch(r"-?(0|[1-9]\d*)", stripped):
        return int(stripped)
    if re.fullmatch(r"-?\d+\.\d+([eE][-+]?\d+)?", stripped):
        return float(stripped)
    if stripped[:1] in ("{", "["):
        try:
            return typed(json.loads(stripped))
        except ValueError:
            return value
    return value


def json_object(value: object) -> dict[str, Any]:
    """A mapping from a mapping or its JSON text; empty for none or empty text."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return {}
    if isinstance(value, Mapping):
        return cast(dict[str, Any], plain(cast(object, value)))
    if isinstance(value, str):
        try:
            found = json.loads(value)
        except ValueError as error:
            raise KitError(f"not a JSON object: {value[:40]!r}") from error
        if isinstance(found, dict):
            return cast(dict[str, Any], found)
    raise KitError(f"not a JSON object: {str(value)[:40]!r}")


def text(value: object) -> str | None:
    """Text as it is; anything else as JSON with sorted keys; none stays none."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(plain(value), ensure_ascii=False, sort_keys=True)


def key(*parts: object) -> str:
    """One key made of several fields."""
    return "|".join("" if p is None else str(p) for p in parts)


def otlp_value(value: object) -> Any:
    """An OTLP JSON `AnyValue` as plain data: `{"stringValue": "a"}` to "a", `intValue` (text
    in OTLP JSON) to a whole number, `kvlistValue` to a mapping, `arrayValue` to a list."""
    held: Any = plain(value)
    if not isinstance(held, dict):
        return held
    found = cast(dict[str, Any], held)
    if not found:
        return None
    if "stringValue" in found:
        return found["stringValue"]
    if "boolValue" in found:
        return bool(found["boolValue"])
    if "intValue" in found:
        return int(found["intValue"])
    if "doubleValue" in found:
        return float(found["doubleValue"])
    if "kvlistValue" in found:
        return otlp_attributes(cast(dict[str, Any], found["kvlistValue"] or {}).get("values"))
    if "arrayValue" in found:
        values: list[Any] = cast(dict[str, Any], found["arrayValue"] or {}).get("values") or []
        return [otlp_value(v) for v in values]
    if "bytesValue" in found:
        return found["bytesValue"]
    return None


def otlp_attributes(key_values: object) -> dict[str, Any]:
    """An OTLP JSON list of `{key, value}` as a mapping of plain values."""
    held: Any = plain(key_values)
    if not isinstance(held, list):
        return {}
    found: dict[str, Any] = {}
    for pair in cast(list[Any], held):
        if not isinstance(pair, dict):
            continue
        entry = cast(dict[str, Any], pair)
        if isinstance(entry.get("key"), str):
            found[entry["key"]] = otlp_value(entry.get("value"))
    return found


# --- Builders --------------------------------------------------------------------------------


def _key_text(value: object, what: str, records: Sequence[str], required: bool = True) -> Any:
    if value is None or value == "":
        if required:
            raise KitError(f"a {what} key is required", records)
        return None
    if isinstance(value, str | int) and not isinstance(value, bool):
        return str(value)
    raise KitError(f"a {what} key is text or a whole number", records)


def _attributes(given: Mapping[str, Any] | None, records: Sequence[str]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    held: dict[str, Any] = plain(cast(object, given or {}))
    for name, value in held.items():
        if rules.reserved(name):
            raise KitError(f"{name} is reserved: the loader sets it", records)
        if value is None:
            continue
        if TOKEN_ATTRIBUTE.fullmatch(name) and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise KitError(f"{name} is a whole number, not negative", records)
        found[name] = value
    return found


def event(name: str, at: object, attributes: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """A span event."""
    return {"name": str(name), "at": nanos(at), "attributes": _attributes(attributes, ())}


def span(
    *records: object,
    trace: object,
    span: object,
    name: object,
    start: object,
    end: object = None,
    duration_ms: object = None,
    duration_s: object = None,
    duration_ns: object = None,
    parent: object = None,
    status: str = "unset",
    status_message: object = None,
    attributes: Mapping[str, Any] | None = None,
    events: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """A span item (§2): the source's keys, a name, a start and an end (or a duration), a
    status and its attributes, from the records given."""
    sources = pointers(records)
    if not sources:
        raise KitError("an item names the records it came from")
    begin = nanos(start)
    durations = [d for d in (duration_ms, duration_s, duration_ns) if d is not None]
    if end is not None:
        finish = nanos(end)
    elif durations:
        scale = 1e6 if duration_ms is not None else 1e9 if duration_s is not None else 1
        try:
            finish = begin + round(float(cast(Any, durations[0])) * scale)
        except (TypeError, ValueError) as error:
            raise KitError("a duration is a number", sources) from error
    else:
        raise KitError("a span has an end, or a duration", sources)
    if finish < begin:
        raise KitError("a span's end is before its start", sources)
    if status not in STATUSES:
        raise KitError(f"a status is one of {', '.join(STATUSES)}", sources)
    return {
        "item": "span",
        "trace": _key_text(trace, "trace", sources),
        "span": _key_text(span, "span", sources),
        "parent": _key_text(parent, "parent", sources, required=False),
        "name": str(name) if name is not None and str(name) else "span",
        "start": begin,
        "end": finish,
        "status": status,
        "status_message": text(status_message),
        "attributes": _attributes(attributes, sources),
        "events": [
            {**plain(e), "attributes": _attributes(cast(Any, e).get("attributes"), sources)}
            for e in events
        ],
        "from": sources,
    }


def evaluation(
    *records: object,
    name: object,
    given_by: str,
    at: object,
    score: object = None,
    label: object = None,
    explanation: object = None,
    trace: object = None,
    span: object = None,
    response_id: object = None,
    case: object = None,
    attributes: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """An evaluation item (§2), written as `gen_ai.evaluation.result`. Its subject is a trace
    (and a span), a `gen_ai.response.id`, or a case key under the load's `case` setting."""
    sources = pointers(records)
    if not sources:
        raise KitError("an item names the records it came from")
    if given_by not in GIVERS:
        raise KitError(f"given_by is one of {', '.join(GIVERS)}", sources)
    value = score
    if isinstance(value, str):
        value = typed(value)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int | float)):
        raise KitError("a score is a number", sources)
    if value is None and label is None:
        raise KitError("an evaluation has a score or a label", sources)
    subjects = [
        s for s in (
            {"trace": _key_text(trace, "trace", sources), "span": _key_text(span, "span", sources)}
            if trace is not None and span is not None else None,
            {"trace": _key_text(trace, "trace", sources)}
            if trace is not None and span is None else None,
            {"response_id": str(response_id)} if response_id is not None else None,
            {"case": str(case)} if case is not None else None,
        ) if s is not None
    ]  # fmt: skip
    if len(subjects) != 1:
        raise KitError("an evaluation has one subject: a trace, a response id or a case", sources)
    return {
        "item": "evaluation",
        "name": str(name),
        "score": None if value is None else float(value),
        "label": None if label is None else str(plain(label)),
        "explanation": text(explanation),
        "subject": subjects[0],
        "given_by": given_by,
        "at": nanos(at),
        "attributes": _attributes(attributes, sources),
        "from": sources,
    }


def skip(*records: object, reason: str) -> dict[str, Any]:
    """Records the adapter accounts for and makes nothing of, with why (§6, accounting)."""
    sources = pointers(records)
    if not sources or not str(reason).strip():
        raise KitError("a skip names its records and a reason", sources)
    return {"item": "skip", "reason": str(reason), "from": sources}


def tool_call(id: object, name: object, arguments: object = None) -> dict[str, Any]:
    """A tool call part of a message (GenAI conventions v0.1.0)."""
    return {"type": "tool_call", "id": text(id), "name": str(name), "arguments": plain(arguments)}


def message(
    role: str,
    content: object = None,
    *,
    tool_calls: Sequence[Mapping[str, Any]] = (),
    tool_call_id: object = None,
    finish_reason: object = None,
) -> dict[str, Any]:
    """One message of `gen_ai.input.messages` or `gen_ai.output.messages`: a role and its
    parts (text, tool calls, a tool's response)."""
    parts: list[dict[str, Any]] = []
    if tool_call_id is not None:
        parts.append({"type": "tool_call_response", "id": text(tool_call_id),
                      "response": plain(content)})  # fmt: skip
    elif content is not None:
        parts.append({"type": "text", "content": text(content)})
    parts.extend(plain(c) for c in tool_calls)
    found: dict[str, Any] = {"role": str(role), "parts": parts}
    if finish_reason is not None:
        found["finish_reason"] = str(finish_reason)
    return found


def messages(*given: Mapping[str, Any] | tuple[str, object]) -> list[dict[str, Any]]:
    """Messages from `message(...)` values, or `(role, text)` pairs."""
    return [
        message(m[0], m[1]) if isinstance(m, tuple) else cast(dict[str, Any], plain(m))
        for m in given
    ]


kit = types.SimpleNamespace(
    span=span, evaluation=evaluation, skip=skip, event=event, message=message, messages=messages,
    tool_call=tool_call, nanos=nanos, typed=typed, json_object=json_object, text=text, key=key,
    otlp_value=otlp_value, otlp_attributes=otlp_attributes, KitError=KitError,
)  # fmt: skip


# --- Running an adapter ----------------------------------------------------------------------

# Builtins an adapter may use: values, iteration, types and exceptions; no I/O, no code, no
# reflection, no value that differs between runs (`id`, `hash`).
SAFE_BUILTINS = (
    "abs", "all", "any", "ascii", "bin", "bool", "bytes", "chr", "classmethod", "complex",
    "dict", "divmod", "enumerate", "filter", "float", "format", "frozenset", "hasattr", "hex",
    "int", "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min", "next",
    "object", "oct", "ord", "pow", "property", "range", "repr", "reversed", "round", "set",
    "slice", "sorted", "staticmethod", "str", "sum", "super", "tuple", "type", "zip",
    "ArithmeticError", "AssertionError", "AttributeError", "Exception", "IndexError",
    "KeyError", "LookupError", "NotImplementedError", "OverflowError", "RuntimeError",
    "StopIteration", "TypeError", "UnicodeError", "ValueError", "ZeroDivisionError",
    "__build_class__",
)  # fmt: skip


def _dumps(value: object, **options: Any) -> str:
    return json.dumps(plain(value), **options)


def module_view(name: str) -> types.SimpleNamespace:
    """A module as an adapter sees it: only the names the rules allow. `json.dumps` takes
    records, noting what it reads; `adapter_kit` is `kit`."""
    if name == rules.KIT:
        return types.SimpleNamespace(kit=kit)
    module = importlib.import_module(name)
    found: dict[str, object] = {}
    for attribute in sorted(rules.ALLOWED[name]):
        if f"{name}.{attribute}" in rules.ALLOWED:
            found[attribute] = module_view(f"{name}.{attribute}")
        elif hasattr(module, attribute):
            found[attribute] = getattr(module, attribute)
    if name == "json":
        found["dumps"] = _dumps
    return types.SimpleNamespace(**found)


def guarded_import(
    name: str,
    globals_: Mapping[str, object] | None = None,  # noqa: ARG001
    locals_: Mapping[str, object] | None = None,  # noqa: ARG001
    fromlist: Sequence[str] | None = (),
    level: int = 0,
) -> types.SimpleNamespace:
    """`__import__` for adapter code: listed modules only, as views."""
    if level or name not in rules.ALLOWED:
        raise ImportError(f"an adapter may not import {name}")
    if fromlist:
        refused = [item for item in fromlist if item not in rules.ALLOWED[name]]
        if refused:
            raise ImportError(f"an adapter may not import {', '.join(refused)} from {name}")
        return module_view(name)
    top = name.split(".", 1)[0]
    if top not in rules.ALLOWED:
        raise ImportError(f"an adapter may not import {top}")
    return module_view(top)


def warm() -> None:
    """Import every listed module and what it loads on first use, so nothing is read from disk
    once an adapter runs (the sandbox's audit hook counts that as a violation)."""
    for name in rules.ALLOWED:
        if name not in (rules.KIT, "__future__"):
            importlib.import_module(name)
    datetime.strptime("2026-01-01", "%Y-%m-%d")
    re.compile(r"\d+").findall("1")
    json.loads(json.dumps({"a": [1.5, "b", None, True]}))


def instantiate(source: str) -> Callable[[Any], Any]:
    """The adapter's `adapt`, from a source the rules let run: the module run once with
    restricted builtins and views of the listed modules."""
    code = builtins.compile(source, "<adapter>", "exec")
    safe: dict[str, object] = {name: getattr(builtins, name) for name in SAFE_BUILTINS}
    safe["__import__"] = guarded_import
    namespace: dict[str, object] = {"__builtins__": safe, "__name__": "adapter"}
    builtins.exec(code, namespace)
    adapt = namespace.get(rules.ENTRYPOINT)
    if not callable(adapt):
        raise KitError(f"the adapter defines no {rules.ENTRYPOINT}(group)")
    return cast(Callable[[Any], Any], adapt)


def group_of(key: str, records: Mapping[str, Sequence[Mapping[str, Any]]]) -> tuple[Any, ...]:
    """A group as `adapt` receives it, and the records' wrappers to read their reads from.
    `records` maps a stream to its records, each a mapping with `pointer` and `record`."""
    wrapped: dict[str, list[Record]] = {
        stream: [Record(r["record"], str(r["pointer"])) for r in found]
        for stream, found in records.items()
    }
    return {"key": key, "records": wrapped}, [r for rs in wrapped.values() for r in rs]


def items_of(answer: object) -> list[dict[str, Any]]:
    """What `adapt` returned, as plain items."""
    if not isinstance(answer, list | tuple):
        raise KitError(f"{rules.ENTRYPOINT} returns a list of items")
    found: list[Any] = plain(cast(object, answer))
    if not all(isinstance(i, dict) for i in found):
        raise KitError("every item is a mapping, built by the kit")
    return cast(list[dict[str, Any]], found)


def digest(items: object) -> str:
    return hashlib.sha256(
        json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _error(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:MAX_ERROR]


def _call(adapt: Callable[[Any], Any], group: Any) -> Any:
    return adapt(group)


def run(
    adapt: Callable[[Any], Any],
    groups: Sequence[tuple[str, Mapping[str, Sequence[Mapping[str, Any]]]]],
    call: Callable[[Callable[[Any], Any], Any], Any] | None = None,
) -> list[dict[str, Any]]:
    """Each group run twice, the second pass after the first has seen every group: per group
    its key, the first pass's items, the fields read of each record, whether the passes agree,
    and what stopped it (`refused` by the kit, `error`, or `limit` from the caller's `call`)."""
    invoke: Callable[[Callable[[Any], Any], Any], Any] = call or _call
    answers: list[dict[str, Any]] = []
    for passing in (1, 2):
        for index, (name, records) in enumerate(groups):
            group, wrappers = group_of(name, records)
            answer: dict[str, Any] = (
                {"key": name, "items": None, "reads": {}, "digests": [], "refused": None,
                 "error": None, "limit": None}
                if passing == 1 else answers[index]
            )  # fmt: skip
            if passing == 2 and (answer["error"] or answer["refused"] or answer["limit"]):
                continue
            try:
                items = items_of(invoke(adapt, group))
            except KitError as error:
                answer["refused"] = {
                    "message": str(error)[:MAX_ERROR],
                    "records": list(error.records),
                }
                items = None
            except LimitExceeded as error:
                answer["limit"] = error.limit
                items = None
            except Exception as error:
                answer["error"] = _error(error)
                items = None
            for record in wrappers:
                reads = answer["reads"].setdefault(record.pointer, [])
                answer["reads"][record.pointer] = sorted(set(reads) | record.reads)
            if items is None:
                answer["items"] = None
                answer["digests"] = []
            else:
                answer["digests"].append(digest(items))
                if passing == 1:
                    answer["items"] = items
            if passing == 1:
                answers.append(answer)
    for answer in answers:
        found = answer["digests"]
        answer["deterministic"] = None if len(found) < 2 else found[0] == found[1]
    return answers


class LimitExceeded(Exception):  # noqa: N818
    """A group stopped at one of the sandbox's limits."""

    def __init__(self, limit: str) -> None:
        super().__init__(limit)
        self.limit = limit
