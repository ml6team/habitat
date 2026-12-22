"""The readers (design note 163 §4): a closed set, Habitat's. A file's bytes as records; a
format outside the set is a reader for Habitat to add, never an adapter's job. Parquet is read
by the shell (`shell.stage`), which needs its library; the rest is pure.

- `jsonl`: one record per line; gzip by extension (the shell opens it).
- `json`: one record, or one per element of a top-level list; a stream's `records:` path
  takes a list inside a record.
- `csv`: one record per row, with a header; tab-separated when the file is `.tsv`; values
  stay text.
- `parquet`: one record per row, with Parquet's types.
- `otlp-json`: OTLP/JSON `TracesData` and `LogsData` lines, as a collector's file exporter
  writes them: a record per span or log record, with its resource and scope.
"""

import base64
import csv
import json
import math
from collections.abc import Iterator, Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, cast

FORMATS = ("jsonl", "json", "csv", "parquet", "otlp-json")
EXTENSIONS: Mapping[str, str] = {
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".jsonl.gz": "jsonl",
    ".ndjson.gz": "jsonl",
    ".json": "json",
    ".csv": "csv",
    ".tsv": "csv",
    ".parquet": "parquet",
}
OTLP_KEYS = ('"resourceSpans"', '"resourceLogs"')


class FormatRefused(ValueError):  # noqa: N818
    """A file in no format of the five."""


def guess(name: str, head: bytes) -> str:
    """A file's format from its name, and for JSON lines its first bytes: OTLP/JSON lines are
    `otlp-json`. Refused, naming the format, when it is none of the five (B163.15)."""
    lowered = name.lower()
    for extension in sorted(EXTENSIONS, key=len, reverse=True):
        if lowered.endswith(extension):
            found = EXTENSIONS[extension]
            text = head[:4096].decode("utf-8", errors="replace").lstrip()
            if (
                found in ("jsonl", "json")
                and text.startswith("{")
                and any(k in text[:400] for k in OTLP_KEYS)
            ):
                return "otlp-json"
            return found
    suffix = name.rsplit(".", 1)[-1] if "." in name else "(no extension)"
    raise FormatRefused(
        f"{name}: the format {suffix!r} is not one of {', '.join(FORMATS)}; "
        "a reader for it is Habitat's to add"
    )


def _lines(data: bytes) -> Iterator[tuple[int, str]]:
    for number, line in enumerate(data.decode("utf-8").splitlines()):
        if line.strip():
            yield number, line


def read_jsonl(data: bytes) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for number, line in _lines(data):
        value = json.loads(line)
        if not isinstance(value, dict):
            raise ValueError(f"line {number + 1} is not a JSON object")
        found.append(cast(dict[str, Any], value))
    return found


def read_json(data: bytes) -> list[dict[str, Any]]:
    """One JSON document's records. A `.json` file of one value per line, as Azure Monitor's
    data export writes them (`PT05M.json`, note 163 step 5), is JSON lines."""
    try:
        value = json.loads(data.decode("utf-8"))
    except json.JSONDecodeError as error:
        if error.msg != "Extra data":
            raise
        return read_jsonl(data)
    if isinstance(value, list):
        return [
            cast(dict[str, Any], v) if isinstance(v, dict) else {"value": v}
            for v in cast(list[object], value)
        ]
    if isinstance(value, dict):
        return [cast(dict[str, Any], value)]
    return [{"value": value}]


def read_csv(data: bytes, delimiter: str = ",") -> list[dict[str, Any]]:
    text = data.decode("utf-8-sig")
    return [dict(row) for row in csv.DictReader(text.splitlines(), delimiter=delimiter)]


def jsonable(value: object) -> Any:
    """A value as JSON that Postgres's `jsonb` keeps: datetimes and dates as ISO text, decimals
    and non-finite numbers as text, bytes as base64, and the NUL character, which `jsonb`
    refuses, as U+FFFD. Everything else as it is."""
    if isinstance(value, Mapping):
        held = cast(Mapping[object, object], value)
        return {str(k).replace("\x00", "\ufffd"): jsonable(v) for k, v in held.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in cast(list[object], value)]
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes | bytearray):
        return base64.b64encode(bytes(value)).decode("ascii")
    if value is None or isinstance(value, bool | int | float):
        return value
    return str(value)


def read_otlp(data: bytes) -> list[dict[str, Any]]:
    """A record per span (`kind: span`) or log record (`kind: log`), each with its resource
    and scope, from OTLP/JSON lines. `traceId` is copied to the top of each, so a stream can
    group a trace's spans and log records by one key."""
    found: list[dict[str, Any]] = []
    for _, line in _lines(data):
        value = cast(dict[str, Any], json.loads(line))
        for resource in cast(list[dict[str, Any]], value.get("resourceSpans") or []):
            for scope in cast(list[dict[str, Any]], resource.get("scopeSpans") or []):
                for span in cast(list[dict[str, Any]], scope.get("spans") or []):
                    found.append(
                        {
                            "kind": "span",
                            "traceId": span.get("traceId") or None,
                            "resource": resource.get("resource") or {},
                            "scope": scope.get("scope") or {},
                            "span": span,
                        }
                    )
        for resource in cast(list[dict[str, Any]], value.get("resourceLogs") or []):
            for scope in cast(list[dict[str, Any]], resource.get("scopeLogs") or []):
                for log in cast(list[dict[str, Any]], scope.get("logRecords") or []):
                    found.append(
                        {
                            "kind": "log",
                            "traceId": log.get("traceId") or None,
                            "resource": resource.get("resource") or {},
                            "scope": scope.get("scope") or {},
                            "log": log,
                        }
                    )
    return found


def read(data: bytes, format_: str, name: str = "") -> list[dict[str, Any]]:
    """A file's records, in order. Parquet is the shell's."""
    if format_ == "jsonl":
        return read_jsonl(data)
    if format_ == "json":
        return read_json(data)
    if format_ == "csv":
        return read_csv(data, "\t" if name.lower().endswith(".tsv") else ",")
    if format_ == "otlp-json":
        return read_otlp(data)
    raise FormatRefused(f"{name}: no pure reader for {format_}")
