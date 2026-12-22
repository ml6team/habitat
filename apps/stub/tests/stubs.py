"""Driving the stub app in tests: requests in and out of order, held calls, a sleep that
records each wait instead of sleeping long."""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from fastapi import FastAPI

from habitat_stub.api import create_app
from habitat_stub.core.script import StubScript


@dataclass
class Sleeper:
    """Records every wait; the first `hold` waits last until `held` is set."""

    waits: list[float] = field(default_factory=lambda: list[float]())
    held: asyncio.Event | None = None
    hold: int = 0

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)
        if self.held is not None and len(self.waits) <= self.hold:
            await self.held.wait()


def app_for(script: StubScript, sleeper: Sleeper) -> FastAPI:
    return create_app(script, sleep=sleeper, clock=lambda: 1_760_000_000.0)


async def post_all(app: FastAPI, bodies: Sequence[dict[str, Any]]) -> list[httpx.Response]:
    """Each request after the previous one's answer, in order."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://stub") as client:
        return [await client.post("/v1/chat/completions", json=b) for b in bodies]


def post(app: FastAPI, body: dict[str, Any]) -> httpx.Response:
    return asyncio.run(post_all(app, [body]))[0]


def stats(app: FastAPI) -> dict[str, Any]:
    async def get() -> dict[str, Any]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://stub") as client:
            return (await client.get("/stats")).json()

    return asyncio.run(get())


async def with_held(
    app: FastAPI, sleeper: Sleeper, held: Sequence[dict[str, Any]], then: dict[str, Any]
) -> httpx.Response:
    """`held` calls wait in flight while `then` is posted; then they are let go."""
    sleeper.held = asyncio.Event()
    sleeper.hold = len(held)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://stub") as client:
        waiting = [asyncio.create_task(client.post("/v1/chat/completions", json=b)) for b in held]
        while len(sleeper.waits) < len(held):
            await asyncio.sleep(0)
        answer = await client.post("/v1/chat/completions", json=then)
        sleeper.held.set()
        await asyncio.gather(*waiting)
    return answer
