"""The key canary's uses, and the alarm requests they raise (design note 078).

The gateway refuses the planted key and marks its use in the access log, which the
collector writes as OTLP JSON. `canary_uses` reads those uses; `alarm_requests` turns the
ones a log has not raised yet into on-the-loop requests on the alarms route (note 060);
`open_alarms` folds which of them no answer has closed. Pure.
"""

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from pydantic import AwareDatetime, BaseModel, ConfigDict

from .events import (
    EpisodeReviewed,
    Log,
    PersonKind,
    PersonRequested,
    RequestAcknowledged,
    RequestSubject,
    RequestWithdrawn,
)
from .otlp import attributes, records

CANARY_KEY = "habitat.canary"
# Security alarms are answered by real people only (note 078, decision 2).
ALARM_ANSWERERS: tuple[PersonKind, ...] = ("human",)
LISTENERS = {"llm": "models", "mcp": "tools"}


class CanaryUse(BaseModel):
    """One request that presented the key canary: when, where, and from which address. Never
    the key, a payload or anything sealed."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    trace_id: str
    at: str
    listener: str
    path: str
    status: int
    source: str


class OpenAlarm(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    seq: int
    subject: str
    note: str
    at: AwareDatetime


def _time(nanos: object) -> str:
    seconds = int(str(nanos or "0")) / 1e9
    return datetime.fromtimestamp(seconds, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def canary_uses(lines: Iterable[str]) -> tuple[CanaryUse, ...]:
    """Every access-log record that marks the canary, in the order the lines hold them."""
    uses: list[CanaryUse] = []
    for line in lines:
        for record in records(line, "resourceLogs", "scopeLogs", "logRecords"):
            found = attributes(record.get("attributes"))
            if found.get(CANARY_KEY) != "true":
                continue
            uses.append(
                CanaryUse(
                    id=str(record.get("spanId") or found.get("span.id", "")),
                    trace_id=str(record.get("traceId") or found.get("trace.id", "")),
                    at=_time(record.get("timeUnixNano") or record.get("observedTimeUnixNano")),
                    listener=str(found.get("listener", "")),
                    path=str(found.get("http.path", "")),
                    status=int(str(found.get("http.status", "0"))),
                    source=str(found.get("src.addr", "")),
                )
            )
    return tuple(uses)


def canary_line(use: CanaryUse) -> str:
    """One use as the collector writes the access log: the inverse of `canary_uses`, for
    fixtures."""
    at = datetime.fromisoformat(use.at.replace("Z", "+00:00"))
    nanos = str(int(at.timestamp()) * 1_000_000_000)

    def text(key: str, value: str) -> dict[str, object]:
        return {"key": key, "value": {"stringValue": value}}

    attributes = [
        text("listener", use.listener),
        text("src.addr", use.source),
        text("http.method", "POST"),
        text("http.path", use.path),
        {"key": "http.status", "value": {"intValue": str(use.status)}},
        text("trace.id", use.trace_id),
        text("span.id", use.id),
        text("protocol", "http"),
        text("error", "authorization failed"),
        text("reason", "Authorization"),
        text("habitat.role", "canary"),
        text(CANARY_KEY, "true"),
    ]
    record: dict[str, object] = {
        "observedTimeUnixNano": nanos,
        "severityText": "INFO",
        "body": {},
        "attributes": attributes,
        "traceId": use.trace_id,
        "spanId": use.id,
    }
    scope: dict[str, object] = {"scope": {"name": "request"}, "logRecords": [record]}
    return json.dumps({"resourceLogs": [{"resource": {}, "scopeLogs": [scope]}]})


def alarm_subject(use: CanaryUse) -> str:
    return f"canary-{use.id}"


def alarm_note(use: CanaryUse) -> str:
    listener = LISTENERS.get(use.listener, use.listener or "unknown")
    source = use.source.rsplit(":", 1)[0] if use.source else "an unknown address"
    return (
        f"key canary used on the {listener} gateway ({use.path}) from {source}; "
        f"refused {use.status} at {use.at}"
    )


def _raised(log: Log) -> frozenset[str]:
    return frozenset(
        e.payload.subject.id
        for e in log
        if isinstance(e.payload, PersonRequested) and e.payload.subject.kind == "alarm"
    )


def alarm_requests(log: Log, uses: Sequence[CanaryUse]) -> tuple[PersonRequested, ...]:
    """One request per use the log has not raised yet, in the order of the uses."""
    raised = set(_raised(log))
    requests: list[PersonRequested] = []
    for use in uses:
        subject = alarm_subject(use)
        if subject in raised:
            continue
        raised.add(subject)
        requests.append(
            PersonRequested(
                route="alarms",
                loop="on",
                purpose="intervention",
                reason="alarm",
                subject=RequestSubject(kind="alarm", id=subject),
                answerers=ALARM_ANSWERERS,
                note=alarm_note(use),
            )
        )
    return tuple(requests)


def _answered(log: Log) -> frozenset[int]:
    found: set[int] = set()
    for envelope in log:
        match envelope.payload:
            case RequestAcknowledged(request=request) | RequestWithdrawn(request=request):
                found.add(request)
            case EpisodeReviewed(request=int() as request):
                found.add(request)
            case _:
                pass
    return frozenset(found)


def open_alarms(log: Log) -> tuple[OpenAlarm, ...]:
    """Requests on the alarms route that no answer names yet, oldest first."""
    answered = _answered(log)
    return tuple(
        OpenAlarm(
            seq=e.seq,
            subject=e.payload.subject.id,
            note=e.payload.note,
            at=e.at,
        )
        for e in log
        if isinstance(e.payload, PersonRequested)
        and e.payload.route == "alarms"
        and e.seq not in answered
    )
