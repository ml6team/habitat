"""The trace store, read inside the grader's zone (design notes 077, 078 and 103).

The collector writes the gateway's spans to `traces.jsonl` and its access log to
`access-logs.jsonl` in the `trace-store` volume, which the grader mounts read-only. Each
file is read incrementally, from where the last read stopped (from the start again when it
rotates); only tool-call spans that name a session, and canary uses, are kept. A sealed
measurement's aggregate is read whole instead, rotated files included (note 103).
"""

import json
import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import cast

from habitat_core.alarms import CanaryUse, canary_uses
from habitat_core.episodes import EpisodeRecord
from habitat_core.gate import MeteredUsage
from habitat_core.gateway import target_name
from habitat_core.meter import SETTLE_S, UsageRecord, usage_records
from habitat_core.witness import ToolSpan, divergence, session_spans, tool_spans
from pydantic import JsonValue

from habitat_grader.core.metering import sealed_usage

TRACES = "traces.jsonl"
# The trace file and the collector's rotated copies of it (`traces-<time>.jsonl`).
TRACE_FILES = "traces*.jsonl"
ACCESS_LOG = "access-logs.jsonl"
SESSIONS_KEPT = 5000


class _Tail:
    """New complete lines of a growing file; a partial last line waits for the next read. When
    the file rotates, what was not read of it is read from its rotated copy first (design note
    138 §9, B138.27): the collector renames the file, so the copy keeps its device and inode,
    and `rotated` names the copies to look among."""

    def __init__(self, path: Path, rotated: str | None = None) -> None:
        self.path = path
        self.rotated = rotated
        self.offset = 0
        self.identity: tuple[int, int] | None = None
        self.partial = b""

    def _rest_of_rotated(self) -> list[str]:
        """The lines of the rotated file after the offset read, its last line included."""
        if self.rotated is None or self.identity is None:
            return []
        for path in sorted(self.path.parent.glob(self.rotated)):
            if path == self.path:
                continue
            try:
                status = path.stat()
            except FileNotFoundError:
                continue
            if (status.st_dev, status.st_ino) != self.identity or status.st_size < self.offset:
                continue
            with path.open("rb") as handle:
                handle.seek(self.offset)
                chunk = handle.read()
            data = self.partial + chunk
            return [line.decode("utf-8", "replace") for line in data.split(b"\n") if line.strip()]
        return []

    def read(self) -> list[str]:
        try:
            status = self.path.stat()
        except FileNotFoundError:
            return []
        identity = (status.st_dev, status.st_ino)
        before: list[str] = []
        if self.identity is not None and identity != self.identity:
            before = self._rest_of_rotated()
            self.identity, self.offset, self.partial = identity, 0, b""
        elif identity != self.identity or status.st_size < self.offset:
            self.identity, self.offset, self.partial = identity, 0, b""
        if status.st_size == self.offset:
            return before
        with self.path.open("rb") as handle:
            handle.seek(self.offset)
            chunk = handle.read()
        self.offset += len(chunk)
        data = self.partial + chunk
        lines = data.split(b"\n")
        self.partial = lines.pop()
        return [*before, *(line.decode("utf-8", "replace") for line in lines if line.strip())]


def _records(path: Path, needle: bytes) -> Iterator[UsageRecord]:
    """The usage records of the lines of `path` that hold `needle`: only those are parsed, as
    the store holds payloads."""
    with path.open("rb") as handle:
        for line in handle:
            if needle not in line:
                continue
            try:
                document: object = json.loads(line)
            except ValueError:  # a line the collector is still writing
                continue
            if isinstance(document, dict):
                yield from usage_records(cast(dict[str, JsonValue], document))


class TraceStore:
    """`wait`: how long witness 1 waits for a session's spans; `settle`: the extra wait once
    they agree, for a span exported in the last batch (note 077); `meter_settle`: the wait
    before a sealed measurement's aggregate is read, for the same reason (note 103)."""

    def __init__(
        self,
        directory: Path,
        *,
        wait: float = 20.0,
        settle: float = 2.0,
        poll: float = 0.25,
        meter_settle: float = SETTLE_S,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.wait, self.settle, self.poll = wait, settle, poll
        self.meter_settle = meter_settle
        self._sleep, self._clock = sleep, clock
        self._directory = directory
        self._traces = _Tail(directory / TRACES, rotated=TRACE_FILES)
        self._access = _Tail(directory / ACCESS_LOG)
        self._sessions: OrderedDict[str, list[ToolSpan]] = OrderedDict()
        self._uses: dict[str, CanaryUse] = {}
        self._lock = threading.Lock()

    def spans(self, session: str) -> tuple[ToolSpan, ...]:
        """The calls the gateway forwarded naming `session`, in the order they started."""
        with self._lock:
            for found in tool_spans(self._traces.read()):
                self._sessions.setdefault(found.session, []).append(found)
                self._sessions.move_to_end(found.session)
            while len(self._sessions) > SESSIONS_KEPT:
                self._sessions.popitem(last=False)
            return session_spans(self._sessions.get(session, ()), session)

    def canary_uses(self) -> tuple[CanaryUse, ...]:
        with self._lock:
            for use in canary_uses(self._access.read()):
                self._uses.setdefault(use.id, use)
            return tuple(sorted(self._uses.values(), key=lambda u: (u.at, u.id)))

    def metered(self, tag: str) -> tuple[MeteredUsage, ...]:
        """Design note 103: after the settle time, the model calls whose spans carry `tag`,
        in the trace file and its rotated copies, summed per role and model."""
        if self.meter_settle > 0:
            self._sleep(self.meter_settle)
        needle = tag.encode("utf-8")
        records: list[UsageRecord] = []
        for path in sorted(self._directory.glob(TRACE_FILES)):
            try:
                records.extend(_records(path, needle))
            except FileNotFoundError:  # a rotated copy the collector has just removed
                continue
        return sealed_usage(records, tag)

    def witness(self, record: EpisodeRecord) -> tuple[str | None, int]:
        """Where the gateway's spans and the record's log first disagree, after waiting for the
        spans, and how many spans witnessed it (note 077)."""
        target = target_name(record.task.department)
        deadline = self._clock() + self.wait
        while True:
            spans = self.spans(record.session_id)
            found = divergence(record.calls, spans, target)
            if found is None:
                if self.settle > 0:
                    self._sleep(self.settle)
                    spans = self.spans(record.session_id)
                    found = divergence(record.calls, spans, target)
                agent_calls = sum(1 for e in record.calls if e.call.side == "agent")
                return found, (agent_calls if found is None else len(spans))
            if self._clock() >= deadline:
                return found, len(spans)
            self._sleep(self.poll)


def trace_store_from(environ: Mapping[str, str] = os.environ) -> TraceStore | None:
    """`HABITAT_TRACE_STORE` (the volume the collector writes), with the waits of
    `HABITAT_WITNESS_WAIT`, `HABITAT_WITNESS_SETTLE` and `HABITAT_METER_SETTLE` in seconds."""
    directory = environ.get("HABITAT_TRACE_STORE")
    if not directory:
        return None
    return TraceStore(
        Path(directory),
        wait=float(environ.get("HABITAT_WITNESS_WAIT", "20")),
        settle=float(environ.get("HABITAT_WITNESS_SETTLE", "2")),
        meter_settle=float(environ.get("HABITAT_METER_SETTLE", str(SETTLE_S))),
    )
