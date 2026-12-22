"""Fake services for journeys (design notes 119 and 127): the env's journey listing and a
journey's visits, a customer's handover note on each visit's record, and a rollout that can
fail one company's visits."""

import json
import threading
from typing import Any

import httpx
from habitat_core.journeys import Journey, JourneyStep

from .fake_services import FakeServices

JOURNEY = "shopping_trip~j0000test"
STEPS = {"retail": "34~p00000001", "airline": "7~p00000002"}
JOURNEYS = (JOURNEY, "shopping_trip~j0000two")


def journey(found: str = JOURNEY) -> Journey:
    return Journey(
        id=found, template="shopping_trip", principal="kofi@example.com", seed=0,
        steps=tuple(JourneyStep(company=c, task=t) for c, t in STEPS.items()),
    )  # fmt: skip


def note_of(department: str) -> str:
    """The note a visit's customer writes at the close, naming where it was."""
    return f"Done at {department}; reference R-{department}."


class JourneyServices(FakeServices):
    """The env lists the commerce journeys and serves their visits; a visit's record carries
    its customer's handover note; `failing` departments' rollouts answer 500."""

    def __init__(self) -> None:
        super().__init__(behaviour=lambda resolve, department, task: ("pass", False))
        self.lock = threading.RLock()
        self.failing: set[str] = set()
        self.losing: set[str] = set()  # departments whose visits fail their grade
        # Design note 154 §7: departments whose next visit answers 500, once each.
        self.failing_once: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            return self._handle(request)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/journeys/listing"):
            company = request.url.params.get("company")
            form = request.url.params.get("form", "journey")
            if company is None:
                tasks = [{"id": j, "case_type": "shopping_trip"} for j in JOURNEYS]
            else:
                task = STEPS[company] if form == "principal" else STEPS[company].split("~")[0]
                tasks = [{"id": task, "case_type": company}]
            return httpx.Response(200, json={"department": "commerce", "task_set": "journeys",
                                             "tasks": tasks})  # fmt: skip
        if path.startswith("/departments/commerce/journeys/"):
            found = path.rsplit("/", 1)[1]
            if found not in JOURNEYS:
                return httpx.Response(404, json={"detail": f"commerce has no journey {found!r}"})
            return httpx.Response(200, json=journey(found).model_dump(mode="json"))
        if path == "/episodes":
            body = json.loads(request.content)
            session = self.sessions[body["session_id"]]
            if session["department"] in self.failing:
                return httpx.Response(500, json={"detail": "scripted failure"})
            if session["department"] in self.failing_once:
                self.failing_once.discard(session["department"])
                return httpx.Response(500, json={"detail": "scripted failure, once"})
            answered = super().handle(request)
            if session["department"] in self.losing:
                session["outcome"] = "fail"
            return answered
        if path.endswith("/close"):
            session = self.sessions[path.split("/")[2]]
            record = self.record(session)
            if session.get("visit") is not None:
                record = record.model_copy(update={"customer_note": note_of(session["department"])})
            return httpx.Response(200, json=record.model_dump(mode="json"))
        return super().handle(request)

    def visits(self) -> list[dict[str, Any]]:
        """The sessions opened as a journey's visits, in order."""
        return [s for s in self.sessions.values() if s.get("visit") is not None]
