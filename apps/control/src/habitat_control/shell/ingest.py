"""Control's ingest of the gateway's open spans (design note 150 §4 and §7).

The collector's `traces/record` pipeline delivers here: OTLP over HTTP as JSON, one way, with
no command in it and no app waiting on it. The route takes a bearer token from a secret file
only the collector and control mount, and does not exist without one. It answers 200 once the
rows are committed, with OTLP's partial-success body naming the spans it refused; 401 without
the token, before the body is read; 400 for a body it cannot parse; 503 while the record
cannot be reached, which the collector retries.

A span that carries the sealed mark is the second of four walls: the collector's filter is
the first, the table's constraint the third, the grader's own database the fourth. It is
refused, counted and named, and no row is written for it (B150.3).

A span that names another environment than the one this control serves is refused here too,
counted and named, before the record is asked (design note 159 §2a, B159.23). The environment
is `HABITAT_ENVIRONMENT`, which the record's own scope row was checked against when control
started (B159.22). A span that names no environment is not refused here: the collector's
record pipeline drops it, and control's own root spans never pass through the ingest.

    mount_ingest(app, stores.traces, os.environ)
"""

import gzip
import hmac
import json
import threading
import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from habitat_core.trace_record import Span, environment_of, is_sealed, spans_of

from habitat_control.ports import RecordUnavailable, TraceRecord

INGEST_PATH = "/ingest/v1/traces"
# The secret file with the collector's token; without the setting, the stack's own path.
TOKEN_FILE = "HABITAT_INGEST_TOKEN_FILE"
DEFAULT_TOKEN_FILE = "/run/secrets/ingest-token"
# How long the collector is told to wait before it tries again.
RETRY_AFTER_S = 5
# The largest body read, compressed or not: a batch of the collector's is far below it.
MAX_BODY = 64 * 1024 * 1024
# How many refused spans an answer names.
NAMED = 20
# The environment this control serves (design note 159 §2a), as the record's adapter reads it.
ENVIRONMENT = "HABITAT_ENVIRONMENT"


@dataclass
class IngestCounts:
    """What the ingest has seen since control started (`app.state.ingest`)."""

    batches: int = 0
    written: int = 0
    refused_sealed: int = 0
    refused_environment: int = 0
    refused_other: int = 0
    unauthorised: int = 0
    unavailable: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, **counts: int) -> None:
        with self._lock:
            for name, count in counts.items():
                setattr(self, name, getattr(self, name) + count)


def ingest_token(environ: Mapping[str, str]) -> str | None:
    """The collector's token, or None when no secret file holds one: then the route is not
    mounted at all (B150.4)."""
    path = Path(environ.get(TOKEN_FILE) or DEFAULT_TOKEN_FILE)
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8").splitlines()
    return (lines[0].strip() if lines else "") or None


def _authorised(request: Request, token: str) -> bool:
    sent = request.headers.get("authorization", "")
    scheme, _, value = sent.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(
        value.strip().encode(), token.encode()
    )


def _records(export: dict[str, object]) -> int:
    """How many span records the export holds, read or not."""
    count = 0
    for resource in cast(list[object], export.get("resourceSpans") or []):
        scopes = (
            cast(dict[str, object], resource).get("scopeSpans")
            if isinstance(resource, dict)
            else None
        )
        for scope in cast(list[object], scopes or []):
            spans = cast(dict[str, object], scope).get("spans") if isinstance(scope, dict) else None
            count += len(cast(list[object], spans)) if isinstance(spans, list) else 0
    return count


def parse(body: bytes, encoding: str) -> tuple[list[Span], int]:
    """The spans of one OTLP JSON export and how many of its records had no ids. Raises
    `ValueError` for a body that is not one."""
    if encoding in ("gzip", "x-gzip"):
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error) as error:
            raise ValueError("the body is not gzip") from error
    elif encoding not in ("", "identity"):
        raise ValueError(f"content encoding {encoding!r} is not read")
    try:
        export: object = json.loads(body)
    except ValueError as error:
        raise ValueError(
            "the body is not JSON: this ingest takes OTLP over HTTP as JSON"
        ) from error
    if not isinstance(export, dict) or not isinstance(
        cast(dict[str, object], export).get("resourceSpans", []), list
    ):
        raise ValueError("the body is not an OTLP trace export")
    found = cast(dict[str, object], export)
    spans = list(spans_of(found))
    return spans, _records(found) - len(spans)


def _name(span: Span) -> str:
    return f"{span.trace_id}/{span.span_id}"


def elsewhere(spans: list[Span], environment: str | None) -> tuple[list[Span], list[Span]]:
    """B159.23: the spans this control may record and the ones that name another environment
    than `environment`. With no environment served, or for a span that names none, nothing is
    refused."""
    if environment is None:
        return spans, []
    mine: list[Span] = []
    other: list[Span] = []
    for span in spans:
        named = environment_of(span)
        (mine if named is None or named == environment else other).append(span)
    return mine, other


def answer(
    refused: list[Span], unread: int, foreign: list[Span] | None = None
) -> dict[str, object]:
    """OTLP's answer: empty for full success, else `partialSuccess` with how many spans were
    refused and which, sealed ones first, then `foreign`, the spans of another environment."""
    foreign = foreign or []
    rejected = len(refused) + len(foreign) + unread
    if not rejected:
        return {}
    sealed = [s for s in refused if is_sealed(s)]
    other = [s for s in refused if not is_sealed(s)]
    parts: list[str] = []
    if sealed:
        named = ", ".join(_name(s) for s in sealed[:NAMED])
        parts.append(f"{len(sealed)} sealed spans refused: {named}")
    if foreign:
        named = ", ".join(_name(s) for s in foreign[:NAMED])
        parts.append(f"{len(foreign)} spans of another environment refused: {named}")
    if other:
        named = ", ".join(_name(s) for s in other[:NAMED])
        parts.append(f"{len(other)} spans the record cannot store: {named}")
    if unread:
        parts.append(f"{unread} span records without ids")
    return {"partialSuccess": {"rejectedSpans": rejected, "errorMessage": "; ".join(parts)}}


def mount_ingest(
    app: FastAPI,
    traces: TraceRecord | Callable[[], TraceRecord],
    environ: Mapping[str, str] | None = None,
    *,
    token: str | None = None,
) -> bool:
    """Mount `POST /ingest/v1/traces` on control's app, writing through `traces` (the trace
    record, or a function that gives the current one). The token is `token`, else the secret
    file `environ` names. Returns False, having mounted nothing, when there is no token.
    When `environ` names the environment this control serves, a span that names another is
    refused (B159.23)."""
    secret = token if token is not None else ingest_token(environ or {})
    if not secret:
        return False
    environment = (environ or {}).get(ENVIRONMENT, "").strip() or None
    counts = IngestCounts()
    app.state.ingest = counts

    def record() -> TraceRecord:
        return traces() if callable(traces) else traces

    async def ingest(request: Request) -> JSONResponse:
        if not _authorised(request, secret):
            counts.add(unauthorised=1)
            return JSONResponse(
                {"detail": "the ingest takes the collector's token"},
                status_code=401,
                headers={"www-authenticate": "Bearer"},
            )
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_BODY:
            return JSONResponse({"detail": "the batch is too large"}, status_code=400)
        body = await request.body()
        try:
            read, unread = parse(body, request.headers.get("content-encoding", "").lower())
        except ValueError as error:
            return JSONResponse({"detail": str(error)}, status_code=400)
        spans, foreign = elsewhere(read, environment)
        try:
            written, refused = await run_in_threadpool(lambda: record().write(spans))
        except RecordUnavailable as error:
            counts.add(unavailable=1)
            return JSONResponse(
                {"detail": f"the record is unavailable: {error}"},
                status_code=503,
                headers={"retry-after": str(RETRY_AFTER_S)},
            )
        sealed = sum(1 for span in refused if is_sealed(span))
        counts.add(
            batches=1,
            written=written,
            refused_sealed=sealed,
            refused_environment=len(foreign),
            refused_other=len(refused) - sealed + unread,
        )
        return JSONResponse(answer(list(refused), unread, foreign))

    app.add_api_route(INGEST_PATH, ingest, methods=["POST"], include_in_schema=False)
    # Control's app ends with the mount of the built pages at "/", which answers every path
    # that reaches it (a POST with 405): the ingest's route goes before it.
    app.router.routes.insert(0, app.router.routes.pop())
    return True
