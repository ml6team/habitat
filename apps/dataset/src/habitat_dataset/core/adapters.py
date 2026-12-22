"""An adapter's manifest, its streams and the groups they make (design note 163 §3). Pure.

An adapter is a directory: `adapter.yaml` (the manifest), `adapter.py` (`adapt(group)`) and
`fixture/` (source files in the source's shape, synthetic, and `expected.jsonl`). A **stream** is
one kind of record, read by one reader from the files its patterns match. A **key** is a dotted
path into a record, or `@ordinal`; records of every stream that share a key's value arrive
together as one **group**, and a stream without a key gives a group per record. A stream of
JSON documents may name a list inside each (`records:`), whose elements are its records.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from habitat_dataset.core.readers import FORMATS
from habitat_dataset.core.report import Group

NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
ORDINAL = "@ordinal"
INTERCHANGE = 1


@dataclass(frozen=True)
class Stream:
    name: str
    files: tuple[str, ...]
    format: str
    key: str | None = None
    records: str | None = None


@dataclass(frozen=True)
class Manifest:
    adapter: str
    version: int
    interchange: int
    describes: str
    documentation: tuple[str, ...]
    streams: tuple[Stream, ...]

    @property
    def id(self) -> str:
        return f"{self.adapter}@{self.version}"


class ManifestRefused(ValueError):  # noqa: N818
    pass


def manifest_of(data: object) -> Manifest:
    """A manifest from its parsed YAML, or refused with every reason."""
    if not isinstance(data, Mapping):
        raise ManifestRefused("adapter.yaml holds a mapping")
    held = cast(Mapping[str, Any], data)
    problems: list[str] = []
    name = held.get("adapter")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        problems.append("adapter: a name in lower case, letters, digits and '-'")
    version = held.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        problems.append("version: a whole number from 1")
    if held.get("interchange") != INTERCHANGE:
        problems.append(f"interchange: {INTERCHANGE}")
    streams: list[Stream] = []
    raw = held.get("streams")
    if not isinstance(raw, Mapping) or not raw:
        problems.append("streams: one or more, each with files and a format")
        raw = {}
    for stream, spec in cast(Mapping[str, Any], raw).items():
        if not isinstance(spec, Mapping):
            problems.append(f"streams.{stream}: a mapping of files, format and key")
            continue
        found = cast(Mapping[str, Any], spec)
        files = found.get("files")
        patterns = [files] if isinstance(files, str) else files
        if (
            not isinstance(patterns, list)
            or not patterns
            or not all(isinstance(p, str) for p in cast(list[object], patterns))
        ):
            problems.append(f"streams.{stream}.files: a pattern or a list of them")
            patterns = []
        format_ = found.get("format")
        if format_ not in FORMATS:
            problems.append(f"streams.{stream}.format: one of {', '.join(FORMATS)}")
        key = found.get("key")
        if key is not None and not (isinstance(key, str) and key):
            problems.append(f"streams.{stream}.key: a dotted path or {ORDINAL}")
        records = found.get("records")
        if records is not None and (format_ != "json" or not isinstance(records, str)):
            problems.append(f"streams.{stream}.records: a dotted path, for the json format only")
        streams.append(
            Stream(
                str(stream),
                tuple(cast(list[str], patterns)),
                str(format_),
                None if key is None else str(key),
                None if records is None else str(records),
            )
        )
    documentation: object = held.get("documentation") or []
    if isinstance(documentation, str):
        documentation = [documentation]
    if problems:
        raise ManifestRefused("; ".join(problems))
    return Manifest(
        str(name),
        cast(int, version),
        INTERCHANGE,
        str(held.get("describes") or "").strip(),
        tuple(str(d) for d in cast(list[object], documentation)),
        tuple(streams),
    )


def files_digest(files: Mapping[str, bytes]) -> str:
    """A directory's version: SHA-256 over its sorted file names and their contents' digests."""
    digest = hashlib.sha256()
    for name in sorted(files):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(files[name]).hexdigest().encode("ascii") + b"\n")
    return "sha256:" + digest.hexdigest()


def _pattern(glob: str) -> re.Pattern[str]:
    out = ""
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            out += "(?:.*/)?"
            index += 3
        elif glob.startswith("**", index):
            out += ".*"
            index += 2
        elif glob[index] == "*":
            out += "[^/]*"
            index += 1
        elif glob[index] == "?":
            out += "[^/]"
            index += 1
        else:
            out += re.escape(glob[index])
            index += 1
    return re.compile(out)


def matches(stream: Stream, file: str) -> bool:
    """Whether a file (its path within the source) is one of the stream's."""
    return any(_pattern(p).fullmatch(file) for p in stream.files)


def at_path(record: Mapping[str, Any], path: str) -> object:
    found: Any = record
    for part in path.split("."):
        if not isinstance(found, Mapping):
            return None
        found = cast(Mapping[str, Any], found).get(part)
    return found


def key_text(value: object) -> str | None:
    """A key's value as text, as Postgres's `#>>` gives it."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return json.dumps(value)
    return json.dumps(value, sort_keys=True, separators=(", ", ": "))


def records_of(
    stream: Stream, file: str, ordinal: int, record: Mapping[str, Any]
) -> list[tuple[str, int, Mapping[str, Any]]]:
    """A stored record as the stream's records: itself, or the elements of the list at the
    stream's `records:` path. Each with its pointer and its ordinal in the file."""
    pointer = f"{file}#{ordinal}"
    if stream.records is None:
        return [(pointer, ordinal, record)]
    found = at_path(record, stream.records)
    if not isinstance(found, list):
        return []
    return [
        (
            f"{pointer}/{stream.records}[{n}]",
            n,
            cast(Mapping[str, Any], v) if isinstance(v, Mapping) else {"value": v},
        )
        for n, v in enumerate(cast(list[object], found))
    ]


def group_key(stream: Stream, pointer: str, ordinal: int, record: Mapping[str, Any]) -> str:
    if stream.key is None:
        return f"@{pointer}"
    if stream.key == ORDINAL:
        return str(ordinal)
    found = key_text(at_path(record, stream.key))
    return f"@{pointer}" if found is None else found


def groups(manifest: Manifest, files: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[Group]:
    """The groups of in-memory files (a fixture, a test), in order of key: `files` maps each
    file's path within the source to its records."""
    held: dict[str, dict[str, list[tuple[str, Mapping[str, Any]]]]] = {}
    for stream in manifest.streams:
        for file in sorted(f for f in files if matches(stream, f)):
            for ordinal, record in enumerate(files[file]):
                for pointer, place, value in records_of(stream, file, ordinal, record):
                    key = group_key(stream, pointer, place, value)
                    held.setdefault(key, {}).setdefault(stream.name, []).append((pointer, value))
    return [Group(key, held[key]) for key in sorted(held)]


def kit_groups(groups_: Sequence[Group]) -> list[tuple[str, dict[str, list[dict[str, Any]]]]]:
    """Groups as `adapter_kit.run` and the sandbox take them."""
    return [
        (
            g.key,
            {
                s: [{"pointer": p, "record": dict(r)} for p, r in found]
                for s, found in g.records.items()
            },
        )
        for g in groups_
    ]
