"""Requests to people and what became of them, folded from the log (notes 060 and 061). Pure.

A request is open until an event names it: a person's answer, or the system's withdrawal.
Time waited is measured between the envelopes' times in whole microseconds, then divided
once, so the web's fold gives the same numbers (note 062).
"""

from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Literal

from pydantic import AwareDatetime

from .domain import Value
from .events import (
    PERSONS,
    ArtefactPromoted,
    Envelope,
    EpisodeReviewed,
    Layer,
    Payload,
    PersonKind,
    PersonRequested,
    PluginApproved,
    PromotionDeclined,
    RequestAcknowledged,
    RequestLoop,
    RequestPurpose,
    RequestReason,
    RequestRoute,
    RequestSubject,
    RequestWithdrawn,
    RolledBack,
)

RequestState = Literal["open", "answered", "withdrawn"]
MICROSECOND = timedelta(microseconds=1)


def seconds_between(start: datetime, end: datetime) -> float:
    """Seconds from `start` to `end`, through whole microseconds (note 062)."""
    return ((end - start) // MICROSECOND) / 1_000_000


def named_request(payload: Payload) -> int | None:
    """The request an event answers or withdraws, if it names one (note 060)."""
    match payload:
        case (
            ArtefactPromoted(request=request)
            | PromotionDeclined(request=request)
            | RolledBack(request=request)
            | PluginApproved(request=request)
            | EpisodeReviewed(request=request)
        ):
            return request
        case RequestAcknowledged(request=request) | RequestWithdrawn(request=request):
            return request
        case _:
            return None


def answer_verdict(payload: Payload) -> str | None:
    """What a person's answer said, in one word per kind of answer."""
    match payload:
        case ArtefactPromoted():
            return "approved"
        case PromotionDeclined():
            return "declined"
        case RolledBack():
            return "rolled_back"
        case RequestAcknowledged(verdict=verdict):
            return verdict
        case PluginApproved():
            return "plugin_approved"
        case EpisodeReviewed(verdict=verdict):
            return verdict
        case _:
            return None


class RequestRow(Value):
    """One request and what became of it."""

    seq: int
    at: AwareDatetime
    route: RequestRoute
    loop: RequestLoop
    purpose: RequestPurpose
    reason: RequestReason
    subject: RequestSubject
    answerers: tuple[PersonKind, ...]
    agent: str | None
    department: str | None
    layer: Layer | None
    note: str
    state: RequestState
    closed_seq: int | None = None
    closed_at: AwareDatetime | None = None
    # Who answered: a real or a simulated person, and which one; none when withdrawn or open.
    answered_by: PersonKind | None = None
    answerer: str | None = None
    # Design note 083: which version of a simulated person answered (its persona's digest).
    answerer_digest: str | None = None
    answer: str | None = None
    verdict: str | None = None
    # Seconds from the request to its answer or withdrawal; none while open.
    waited: float | None = None


def _row(seq: int, at: datetime, request: PersonRequested) -> RequestRow:
    return RequestRow(
        seq=seq,
        at=at,
        route=request.route,
        loop=request.loop,
        purpose=request.purpose,
        reason=request.reason,
        subject=request.subject,
        answerers=request.answerers,
        agent=request.agent,
        department=request.department,
        layer=request.layer,
        note=request.note,
        state="open",
    )


def _closed(row: RequestRow, envelope: Envelope) -> RequestRow:
    payload = envelope.payload
    withdrawn = isinstance(payload, RequestWithdrawn)
    kind = envelope.actor.kind
    person: PersonKind | None = (
        "human" if kind == "human" else "simulated_person" if kind in PERSONS else None
    )
    return row.model_copy(
        update={
            "state": "withdrawn" if withdrawn else "answered",
            "closed_seq": envelope.seq,
            "closed_at": envelope.at,
            "answered_by": None if withdrawn else person,
            "answerer": None if withdrawn else envelope.actor.id,
            "answerer_digest": None if withdrawn else envelope.actor.digest,
            "answer": payload.type,
            "verdict": answer_verdict(payload),
            "waited": seconds_between(row.at, envelope.at),
        }
    )


def request_rows(log: Iterable[Envelope], at: int | None = None) -> tuple[RequestRow, ...]:
    """Every request in the log's prefix up to seq `at`, in the order raised."""
    rows: dict[int, RequestRow] = {}
    for envelope in log:
        if at is not None and envelope.seq > at:
            break
        payload = envelope.payload
        if isinstance(payload, PersonRequested):
            rows[envelope.seq] = _row(envelope.seq, envelope.at, payload)
            continue
        named = named_request(payload)
        if named is not None and named in rows and rows[named].state == "open":
            rows[named] = _closed(rows[named], envelope)
    return tuple(rows.values())


def open_requests(log: Iterable[Envelope]) -> dict[tuple[str, str], int]:
    """The open request on each subject (kind, id): the latest raised, when several are."""
    found: dict[tuple[str, str], int] = {}
    for row in request_rows(log):
        if row.state == "open":
            found[(row.subject.kind, row.subject.id)] = row.seq
    return found


def raised_on(log: Iterable[Envelope]) -> frozenset[tuple[str, str]]:
    """Every subject a request was ever raised on, open or closed."""
    return frozenset(
        (e.payload.subject.kind, e.payload.subject.id)
        for e in log
        if isinstance(e.payload, PersonRequested)
    )
