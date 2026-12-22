"""Fake services for parallel episodes (design note 069): Phase 2's fakes behind a lock,
counting the episodes in flight, holding each one for a delay that sets the order they
finish in, and failing after a number of episodes when asked."""

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from habitat_core.episodes import EpisodeSummary, Usage

from .fake_services import TASKS, FakeServices


@dataclass
class PacedFakes:
    inner: FakeServices = field(default_factory=FakeServices)
    validation: dict[str, list[str]] = field(default_factory=lambda: dict[str, list[str]]())
    reverse: bool = False
    hold: float = 0.002
    # Episodes wait in the rollout until this many are in flight at once (or 10 seconds
    # pass), the first time only: a full set of slots, whatever the machine's load.
    gather: int | None = None
    gathered: threading.Condition = field(default_factory=threading.Condition)
    fail_after: int | None = None
    usage: tuple[Usage, ...] | None = None
    summary: EpisodeSummary | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    in_flight: int = 0
    peak: int = 0
    episodes: int = 0
    graded: int = 0

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def _tasks(self, request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if not (path.startswith("/departments/") and path.endswith("/tasks")):
            return None
        department = path.split("/")[2]
        split = request.url.params.get("split", "train")
        if split != "validation" or not self.validation:
            return None
        tasks = self.validation.get(department, [])
        return httpx.Response(
            200,
            json={"tasks": [{"id": t, "department": department, "split": split} for t in tasks]},
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        listed = self._tasks(request)
        if listed is not None:
            return listed
        if request.url.path == "/grade":
            with self.lock:
                self.graded += 1
        if request.url.path != "/episodes":
            with self.lock:
                return self.inner.handle(request)
        with self.lock:
            self.episodes += 1
            if self.fail_after is not None and self.episodes > self.fail_after:
                return httpx.Response(500, text="the rollout went away")
            self.in_flight += 1
            self.peak = max(self.peak, self.in_flight)
            body: dict[str, Any] = json.loads(request.content)
            session = self.inner.sessions[body["session_id"]]
            order = self._order(session)
        if self.gather is not None:
            with self.gathered:
                self.gathered.notify_all()
                self.gathered.wait_for(lambda: self.peak >= (self.gather or 0), timeout=10)
        time.sleep(self.hold * (1 + (60 - order if self.reverse else order) / 10))
        with self.lock:
            self.in_flight -= 1
            answer = self.inner.handle(request)
        return self._summary(answer)

    def _order(self, session: dict[str, Any]) -> int:
        tasks = [t for ts in self.validation.values() for t in ts] or [
            t for (_, split), ts in TASKS.items() if split == "validation" for t in ts
        ]
        index = tasks.index(session["task_id"]) if session["task_id"] in tasks else 0
        return index * 2 + int(session.get("seed", 0))

    def _summary(self, answer: httpx.Response) -> httpx.Response:
        if self.summary is not None:
            return httpx.Response(200, json=self.summary.model_dump(mode="json"))
        if self.usage is None:
            return answer
        found = EpisodeSummary.model_validate(answer.json())
        replaced = found.model_copy(update={"usage": self.usage})
        return httpx.Response(200, json=replaced.model_dump(mode="json"))
