"""A person answers a waiting gate decision: in the terminal, or through the Gate view's
token-guarded route (design note 054). The pure rules are `habitat_core.approvals`; the
run's store applies the log's own checks when it appends."""

import hmac
from datetime import UTC, datetime
from typing import Literal

from habitat_core.approvals import Pending, answer, pending
from habitat_core.events import Actor, GateDecided
from habitat_core.people import DEFAULT_ROUTING, PeopleRouting
from habitat_core.problems import Problem
from pydantic import BaseModel, ConfigDict

from habitat_control.ports import EventStore
from habitat_control.shell.people import ServedRun, raise_due, served_log
from habitat_control.shell.store import StoreError

PERSON_HEADER = "X-Habitat-Person"
DECISIONS_PREFIX = "/api/decisions"


def answer_in_run(
    store: EventStore,
    agent: str,
    layer: str,
    decision: int | None,
    *,
    approve: bool,
    reason: str,
    person: Actor,
    routing: PeopleRouting = DEFAULT_ROUTING,
) -> int | str:
    """The seq of the decision answered, or why it was refused."""
    log = store.read()
    found = answer(log, agent, layer, decision, approve=approve, reason=reason)
    if isinstance(found, Problem):
        return found.message
    try:
        store.append(found, person, datetime.now(UTC))
    except StoreError as error:
        return str(error)
    # Note 061: the answer named the decision's request; what it makes stale is withdrawn.
    raise_due(store, routing)
    assert found.gate is not None  # an answer always names its decision
    return found.gate


class Refused(BaseModel):
    """A refusal with the HTTP status it maps to."""

    model_config = ConfigDict(frozen=True)

    detail: str
    status: Literal[401, 404, 409]


class DecisionAnswer(BaseModel):
    """The Gate view's request: which run it was made on, and why."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run: str
    reason: str = ""


class DecisionAnswered(BaseModel):
    model_config = ConfigDict(frozen=True)

    seq: int
    agent: str
    layer: str
    outcome: str


class WaitingDecisions(BaseModel):
    """What the Gate view may answer: whether answering is on here, and what waits."""

    model_config = ConfigDict(frozen=True)

    enabled: bool
    run: str | None
    waiting: tuple[Pending, ...]


class DecisionDesk:
    """Answers decisions in the served run for a person holding the decisions token: the
    followed run of the record's stores, or a run's directory (`people.ServedRun`)."""

    def __init__(self, served: ServedRun, token: str, person: Actor) -> None:
        self._served = served
        self._token = token
        self._person = person

    def waiting(self) -> WaitingDecisions:
        found = served_log(self._served)
        if found is None:
            return WaitingDecisions(enabled=True, run=None, waiting=())
        run, store = found
        log = store.read()
        keys = sorted(
            {
                (e.payload.agent, str(e.payload.layer))
                for e in log
                if isinstance(e.payload, GateDecided)
            }
        )
        waiting = tuple(p for agent, layer in keys for p in pending(log, agent, layer))
        return WaitingDecisions(
            enabled=True, run=run, waiting=tuple(sorted(waiting, key=lambda p: p.seq))
        )

    def answer(
        self, seq: int, request: DecisionAnswer, token: str | None, *, approve: bool
    ) -> DecisionAnswered | Refused:
        if token is None or not hmac.compare_digest(token, self._token):
            return Refused(detail="answering a decision needs the person's token", status=401)
        found = served_log(self._served)
        if found is None:
            return Refused(detail="no run is served", status=404)
        served, store = found
        if request.run != served:
            return Refused(
                detail=f"the served run is {served}, not {request.run}; reload", status=409
            )
        decision = next(
            (
                e.payload
                for e in store.read()
                if e.seq == seq and isinstance(e.payload, GateDecided)
            ),
            None,
        )
        if decision is None:
            return Refused(detail=f"seq {seq} is not a gate decision", status=404)
        reason = request.reason or ("approved by a person" if approve else "declined by a person")
        result = answer_in_run(
            store, decision.agent, str(decision.layer), seq, approve=approve, reason=reason,
            person=self._person,
        )  # fmt: skip
        if isinstance(result, str):
            return Refused(detail=result, status=409)
        return DecisionAnswered(
            seq=seq,
            agent=decision.agent,
            layer=str(decision.layer),
            outcome="promoted" if approve else "declined",
        )
