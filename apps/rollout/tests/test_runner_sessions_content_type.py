"""The sandbox runner's `/sessions` API is called with JSON bodies that say they are JSON
(design note 108 §5).

The overnight run of 20 Nov 2026: the first generated plugin a screen asked with was refused
by the sandbox pool, every `POST /sessions` answered 422 ("Input should be a valid dictionary
or object"), because the body was sent without `content-type: application/json` and the
runner's FastAPI read it as a string. The fakes parse the body whatever its type, so no test
saw it."""

import asyncio
import json

import httpx

from habitat_rollout.shell.plugins import RunnerSessions

URL = "http://sandbox-pool:8080"


def test_every_session_request_declares_its_json_body() -> None:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/sessions":
            return httpx.Response(201, json={"session": "s1"})
        return httpx.Response(200, json={"done": {"answer": None}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    sessions = RunnerSessions(URL, client)

    async def play() -> None:
        assert await sessions.open(()) == "s1"
        await sessions._post("/sessions/s1/answer", {"result": None})  # pyright: ignore[reportPrivateUsage]

    asyncio.run(play())
    assert [r.url.path for r in seen] == ["/sessions", "/sessions/s1/answer"]
    for request in seen:
        assert request.headers.get("content-type") == "application/json"
        assert isinstance(json.loads(request.content), dict)
