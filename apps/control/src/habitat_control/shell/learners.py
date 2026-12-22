"""Where a round's learner runs (design note 072): the learn service when control's services
name one (compose), else `python -m habitat_learn` as a subprocess (natively, `habitat up`).

The service runs the learner in its own container; control posts the round, polls its state
and reads the result, while it serves the round's job API and records the round as before.
Anything that says nothing about the round itself (the learner interrupted, the service
restarted or unreachable, the job asked to stop) is a `RoundInterruptedError`: the job exits
75 and its next attempt resumes the round.
"""

import contextlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from habitat_core.domain import Value
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    PlanRequest,
    PlanResult,
    RoundCommand,
    RoundStart,
    RoundStatus,
)

from habitat_control.shell.runner import EpisodeError
from habitat_control.shell.services import Registry

LEARN = "learn"
POLL_S = 2.0
# Note 036's backoff for transient errors: four retries, then the job is interrupted.
RETRIES_S = (2.0, 8.0, 30.0, 60.0)


class RoundInterruptedError(Exception):
    """The round stopped for a reason that says nothing about it; its job exits 75."""


class RoundFailedError(EpisodeError):
    """The round's learner failed (design note 102): it exited 70 on a defect control
    reported, or with any other error. A layers run records the step as failed and is
    interrupted for a person."""


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(60, connect=10))


@dataclass(frozen=True)
class LearnService:
    """One round on the learn service at `url`."""

    url: str
    round_id: str
    client: Callable[[], httpx.Client] = _client
    stopping: threading.Event = field(default_factory=threading.Event)
    poll: float = POLL_S
    retries: tuple[float, ...] = RETRIES_S
    sleep: Callable[[float], None] = time.sleep

    def run[R: Value](
        self, command: RoundCommand, request: Value, token: str | None, result: type[R]
    ) -> R:
        start = RoundStart(command=command, request=request.model_dump(mode="json"), token=token)
        where = f"{self.url}/rounds/{self.round_id}"
        status = self._ask(lambda http: http.post(where, json=start.model_dump(mode="json")))
        while True:
            match status.state:
                case "succeeded":
                    assert status.result is not None
                    return result.model_validate(status.result)
                case "failed":
                    raise RoundFailedError(f"the learner failed: {status.reason}")
                case "interrupted":
                    raise RoundInterruptedError(f"the learner stopped: {status.reason}")
                case "running":
                    if self.stopping.wait(self.poll):
                        self._stop(where)
                        raise RoundInterruptedError("the round job was asked to stop")
                    status = self._ask(lambda http: http.get(where))

    def _ask(self, send: Callable[[httpx.Client], httpx.Response]) -> RoundStatus:
        """One request, retried while the service does not answer (note 036)."""
        for delay in (*self.retries, None):
            try:
                with self.client() as http:
                    response = send(http)
            except httpx.TransportError as error:
                if delay is None or self.stopping.is_set():
                    raise RoundInterruptedError(
                        f"the learn service does not answer: {type(error).__name__}"
                    ) from error
                self.sleep(delay)
                continue
            if response.status_code == 404:
                raise RoundInterruptedError(
                    "the learn service does not know the round: it restarted"
                )
            if response.status_code == 422:
                raise EpisodeError(f"the learn service refused the round: {response.text[:300]}")
            if response.status_code >= 500:
                if delay is None:
                    raise RoundInterruptedError(
                        f"the learn service answered {response.status_code}"
                    )
                self.sleep(delay)
                continue
            response.raise_for_status()
            return RoundStatus.model_validate(response.json())
        raise AssertionError("unreachable")

    def _stop(self, where: str) -> None:
        """Ask the service to stop the learner; best effort, the job is stopping anyway."""
        with contextlib.suppress(httpx.HTTPError), self.client() as http:
            http.delete(where, timeout=5)


def learn_service(
    services: Registry,
    round_id: str,
    stopping: threading.Event | None = None,
    client: Callable[[], httpx.Client] = _client,
) -> LearnService | None:
    """The learn service for this round, when control's services name one (compose)."""
    found = services.services.get(LEARN)
    if found is None:
        return None
    return LearnService(
        url=found.url, round_id=round_id, client=client, stopping=stopping or threading.Event()
    )


def service_context(service: LearnService) -> Callable[[ContextRequest, str], ContextResult]:
    return lambda request, token: service.run("context", request, token, ContextResult)


def service_harness(service: LearnService) -> Callable[[HarnessRequest, str], HarnessResult]:
    return lambda request, token: service.run("harness", request, token, HarnessResult)


def service_plan(service: LearnService) -> Callable[[PlanRequest, str], PlanResult]:
    """Design note 138 §3: a loop's planner on the learn service."""
    return lambda request, token: service.run("plan", request, token, PlanResult)


def service_attempt(service: LearnService) -> Callable[[AttemptRequest, str], AttemptResult]:
    """Design note 138 §4: a phase's attempt on the learn service."""
    return lambda request, token: service.run("attempt", request, token, AttemptResult)
