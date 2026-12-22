"""Fake services for the live floor (design note 034): a human customer seat in the env
runtime, a rollout that waits for it, and simulated episodes that can be held open.

`/episodes` for a human session blocks until the visitor ends the conversation or the seat
times out, as the env runtime's human seat does; for a simulated session it returns at once
unless `hold` is set, in which case it waits for `release`.
"""

import json
import threading
from dataclasses import dataclass, field
from typing import Any

import httpx
from habitat_core.domain import CustomerBrief, Message, TaskRef
from habitat_core.episodes import EpisodeRecord

from tests.fake_services import FakeServices


@dataclass
class FakeSeat(FakeServices):
    seat_timeout: float = 5.0
    hold: bool = False
    said: dict[str, list[str]] = field(default_factory=lambda: dict[str, list[str]]())
    ended: dict[str, threading.Event] = field(default_factory=lambda: dict[str, threading.Event]())
    released: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def release(self) -> None:
        self.released.set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/brief"):
            task = path.split("/")[4]
            brief = CustomerBrief(
                task_id=task, persona="You are Yusuf.", goal=f"Sort out task {task}."
            )
            return httpx.Response(200, json=brief.model_dump(mode="json"))
        if path == "/sessions":
            response = super().handle(request)
            session = response.json()["session_id"]
            with self.lock:
                self.said[session] = []
                self.ended[session] = threading.Event()
            return response
        if path.startswith("/sessions/") and path.endswith("/customer"):
            session = path.split("/")[2]
            content = json.loads(request.content)["content"]
            with self.lock:
                self.said[session].append(content)
            if "###STOP###" in content:
                self.sessions[session]["termination"] = "customer_stop"
                self.ended[session].set()
            return httpx.Response(
                200,
                json={"turns": [self._turn("customer", content)], "ended": "###STOP###" in content},
            )
        if path.startswith("/sessions/") and path.endswith("/turns"):
            session = path.split("/")[2]
            after = int(request.url.params.get("after", "0"))
            turns = [self._turn("agent", "Hi!")] + [
                self._turn("customer", c) for c in self.said.get(session, [])
            ]
            return httpx.Response(
                200, json={"turns": turns[after:], "ended": self.ended[session].is_set()}
            )
        if path == "/episodes":
            body = json.loads(request.content)
            session = self.sessions[body["session_id"]]
            if session.get("counterpart") == "human":
                done = self.ended[body["session_id"]].wait(self.seat_timeout)
                if not done:
                    session["termination"] = "counterpart_timeout"
            elif self.hold:
                self.released.wait(10)
        return super().handle(request)

    def record(self, session: dict[str, Any]) -> EpisodeRecord:
        record = super().record(session)
        return record.model_copy(
            update={
                "termination": session.get("termination", "customer_stop"),
                "counterpart": "human" if session.get("counterpart") == "human" else "simulator",
                "task": TaskRef(
                    id=session["task_id"], department=session["department"], split="train"
                ),
            }
        )

    @staticmethod
    def _turn(role: str, content: str) -> dict[str, Any]:
        return Message(role=role, content=content).model_dump(mode="json")  # type: ignore[arg-type]
