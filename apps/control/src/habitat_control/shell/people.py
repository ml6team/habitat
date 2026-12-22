"""People in the loop in a run (design note 061): raising what is due, and the one entry
point every answerer goes through. The pure rules are `habitat_core.people`; the run's store
applies the log's own checks when it appends.

Every answerer uses `answer_in_run`: `habitat review`, `habitat requests answer`, the
desk's review control, the scripted person and, from milestone M3, the simulated-person
service (actor `simulated_person`).
"""

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

import yaml
from habitat_core.approvals import answer as answer_decision
from habitat_core.events import Actor, Envelope, Layer, Log, Payload, PersonKind, ReviewVerdict
from habitat_core.people import (
    DEFAULT_ROUTING,
    PEOPLE_FILE,
    PeopleRouting,
    PersonAnswer,
    ScriptedPerson,
    Skipped,
    answer_request,
    due_requests,
    review,
    script_digest,
    scripted_answers,
)
from habitat_core.problems import Problem
from habitat_core.requests import RequestRow, open_requests, request_rows
from pydantic import BaseModel, ConfigDict, ValidationError

from habitat_control.ports import EventStore, Stores
from habitat_control.shell.store import Due, StoreError
from habitat_control.shell.stores import followed, run_at

PEOPLE = Actor(kind="system", id="people")
REQUESTS_PREFIX = "/api/requests"
REVIEWS_PATH = "/api/reviews"


class Store(Protocol):
    def read(self) -> Log: ...
    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope: ...
    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]: ...


class RoutingError(Exception):
    """`constitution/people.yaml` is not a valid routing file."""


def load_routing(constitution: Path) -> PeopleRouting:
    """The workspace's routing rules, or the defaults when the file is absent (note 061)."""
    path = constitution / PEOPLE_FILE
    if not path.is_file():
        return DEFAULT_ROUTING
    try:
        return PeopleRouting.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError) as error:
        raise RoutingError(f"{PEOPLE_FILE}: {error}") from error


def raise_due(store: Store, routing: PeopleRouting) -> int:
    """Append every request the log should hold and every withdrawal due, folded from the log
    under the store's lock, so writers raising at once raise each request once (note 085);
    how many."""
    raised = store.append_due(lambda log: due_requests(log, routing), PEOPLE, datetime.now(UTC))
    return len(raised)


def _appended(store: Store, payload: Payload, actor: Actor, routing: PeopleRouting) -> int | str:
    try:
        seq = store.append(payload, actor, datetime.now(UTC)).seq
    except StoreError as error:
        return str(error)
    raise_due(store, routing)
    return seq


def answer_in_run(
    store: Store, request: int, answer: PersonAnswer, actor: Actor, routing: PeopleRouting
) -> int | str:
    """The one entry point: the seq of the answer recorded, or why it was refused."""
    if actor.kind not in ("human", "simulated_person"):
        return f"a {actor.kind} does not answer requests to people"
    kind: PersonKind = "human" if actor.kind == "human" else "simulated_person"
    found = answer_request(store.read(), request, answer, kind)
    if isinstance(found, Problem):
        return found.message
    return _appended(store, found, actor, routing)


def review_in_run(
    store: Store,
    episode: str,
    verdict: ReviewVerdict,
    note: str,
    person: Actor,
    routing: PeopleRouting,
) -> int | str:
    """A real person's review of an episode or case, naming its open request if any."""
    found = review(store.read(), episode, verdict, note)
    if isinstance(found, Problem):
        return found.message
    return _appended(store, found, person, routing)


def decide_now(
    store: Store,
    agent: str,
    layer: Layer,
    seq: int,
    *,
    approve: bool,
    reason: str,
    person: Actor,
    routing: PeopleRouting,
) -> int | str:
    """A person's answer to a decision as the gate records it: through `approvals.answer`,
    which names the decision's open request (note 061)."""
    found = answer_decision(store.read(), agent, layer, seq, approve=approve, reason=reason)
    if isinstance(found, Problem):
        return found.message
    return _appended(store, found, person, routing)


def request_on(log: Log, kind: str, subject: str) -> int | None:
    """The open request on a subject, for answers recorded outside `answer_in_run`."""
    return open_requests(log).get((kind, subject))


# --- The scripted person ---------------------------------------------------------------------


def load_script(path: Path) -> ScriptedPerson:
    try:
        return ScriptedPerson.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError, OSError) as error:
        raise RoutingError(f"{path.name}: {error}") from error


@dataclass(frozen=True, slots=True)
class ScriptedReport:
    answered: tuple[int, ...]
    refused: tuple[tuple[int, str], ...]
    skipped: tuple[Skipped, ...]


def answer_scripted(
    store: Store, script: ScriptedPerson, routing: PeopleRouting, rounds: int = 10
) -> ScriptedReport:
    """The scripted person answers every open request it may, as a simulated person, until
    nothing it can answer is open (an answer may make other requests stale or due)."""
    # Note 083: the script's digest names the version that answered.
    actor = Actor(kind="simulated_person", id=script.id, digest=script_digest(script))
    raise_due(store, routing)
    answered: list[int] = []
    refused: list[tuple[int, str]] = []
    skipped: tuple[Skipped, ...] = ()
    for _ in range(rounds):
        found = scripted_answers(store.read(), script)
        skipped = found.skipped
        progress = False
        for request, answer in found.answers:
            result = answer_in_run(store, request, answer, actor, routing)
            if isinstance(result, str):
                refused.append((request, result))
            else:
                answered.append(request)
                progress = True
        if not progress:
            break
    return ScriptedReport(answered=tuple(answered), refused=tuple(refused), skipped=skipped)


# --- The API's requests and the desk's review control ----------------------------------------


class RequestsView(BaseModel):
    """`/api/requests`: every request with its state, and whether answering is on here."""

    model_config = ConfigDict(frozen=True)

    enabled: bool
    run: str | None
    requests: tuple[RequestRow, ...]


class RequestAnswer(BaseModel):
    """The desk's request: which run it was made on, and the answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run: str
    answer: PersonAnswer


class ReviewRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    run: str
    episode: str
    verdict: ReviewVerdict
    note: str = ""


class Answered(BaseModel):
    model_config = ConfigDict(frozen=True)

    seq: int
    request: int | None


class Refused(BaseModel):
    model_config = ConfigDict(frozen=True)

    detail: str
    status: Literal[401, 404, 409]


# The run a desk answers in (design note 150 §8): the record's stores, whose followed run it
# serves, or a run's directory, the address `(stores_at(<data>), <run>)` (`shell.stores.run_at`).
ServedRun = Stores | Callable[[], Path | None]


def served_log(served: ServedRun) -> tuple[str, EventStore] | None:
    """The served run's name and its log; none when no run is served or it has no log. The
    name is looked up among the record's runs, never joined to a path."""
    if isinstance(served, Stores):
        stores, run = served, followed(served)
    else:
        found = served()
        if found is None:
            return None
        stores, run = run_at(found)
    if run is None:
        return None
    store = stores.runs.log(run)
    return (run, store) if store is not None else None


class RequestDesk:
    """Answers requests in the served run for a person holding the decisions token."""

    def __init__(
        self,
        served: ServedRun,
        token: str,
        person: Actor,
        routing: Callable[[], PeopleRouting] = lambda: DEFAULT_ROUTING,
    ) -> None:
        self._served = served
        self._token = token
        self._person = person
        self._routing = routing

    def requests(self) -> RequestsView:
        found = served_log(self._served)
        if found is None:
            return RequestsView(enabled=True, run=None, requests=())
        run, store = found
        return RequestsView(enabled=True, run=run, requests=request_rows(store.read()))

    def _checked(self, run: str, token: str | None) -> EventStore | Refused:
        if token is None or not hmac.compare_digest(token, self._token):
            return Refused(detail="answering a request needs the person's token", status=401)
        found = served_log(self._served)
        if found is None:
            return Refused(detail="no run is served", status=404)
        served, store = found
        if run != served:
            return Refused(detail=f"the served run is {served}, not {run}; reload", status=409)
        return store

    def answer(self, seq: int, body: RequestAnswer, token: str | None) -> Answered | Refused:
        store = self._checked(body.run, token)
        if isinstance(store, Refused):
            return store
        result = answer_in_run(store, seq, body.answer, self._person, self._routing())
        if isinstance(result, str):
            return Refused(detail=result, status=409)
        return Answered(seq=result, request=seq)

    def review(self, body: ReviewRequest, token: str | None) -> Answered | Refused:
        store = self._checked(body.run, token)
        if isinstance(store, Refused):
            return store
        result = review_in_run(
            store, body.episode, body.verdict, body.note, self._person, self._routing()
        )
        if isinstance(result, str):
            return Refused(detail=result, status=409)
        recorded = store.read()[result].payload
        return Answered(seq=result, request=getattr(recorded, "request", None))
