"""The stub's HTTP app (design note 068): OpenAI's chat-completions shape over the pure core.

Sleep and the clock are passed in, so tests run in milliseconds.
"""

import asyncio
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, cast

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from habitat_stub import __version__
from habitat_stub.core.answers import answer
from habitat_stub.core.draws import latency, request_digest, sample, throttled, uniform
from habitat_stub.core.prompts import Message, text_of
from habitat_stub.core.script import StubScript
from habitat_stub.core.usage import cached_tokens, persona_script, prefix_blocks, usage
from habitat_stub.shell.ledger import Ledger, Stats, load_calibration, load_script

NAME = "habitat-stub"
SCRIPT_ENV = "HABITAT_STUB_SCRIPT"
SEED_ENV = "HABITAT_STUB_SEED"
THROTTLE_ENV = "HABITAT_STUB_THROTTLE"
LATENCY_ENV = "HABITAT_STUB_LATENCY"
CAPACITY_ENV = "HABITAT_STUB_CAPACITY"
CALIBRATION_ENV = "HABITAT_STUB_CALIBRATION"

Sleep = Callable[[float], Awaitable[None]]


class Health(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    version: str


def _error(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"message": message, "type": kind, "code": kind}}
    )


def create_app(
    script: StubScript,
    *,
    sleep: Sleep = asyncio.sleep,
    clock: Callable[[], float] = time.time,
) -> FastAPI:
    app = FastAPI(title=NAME, version=__version__)
    ledger = Ledger()

    @app.get("/healthz")
    def healthz() -> Health:  # pyright: ignore[reportUnusedFunction]
        return Health(name=NAME, version=__version__)

    @app.get("/v1/models")
    def models() -> dict[str, object]:  # pyright: ignore[reportUnusedFunction]
        return {
            "object": "list",
            "data": [{"id": m, "object": "model", "owned_by": NAME} for m in script.models],
        }

    @app.get("/stats")
    def stats() -> Stats:  # pyright: ignore[reportUnusedFunction]
        return Stats(
            models=ledger.stats,
            in_flight=ledger.in_flight,
            script_seed=script.seed,
            throttle_rate=script.throttle_rate,
        )

    @app.post("/v1/chat/completions")
    async def completions(request: Request) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        body = cast(dict[str, Any], await request.json())
        model = str(body.get("model", ""))
        persona = script.models.get(model)
        if persona is None:
            return _error(404, "model_not_found", f"model {model!r} is not in the stub's script")
        messages = cast(list[Message], body.get("messages") or [])
        digest = request_digest(model, body)
        arrival = ledger.arrived(digest)
        if throttled(script, uniform(script.seed, digest, arrival, "throttle"), ledger.in_flight):
            ledger.model(model).throttled += 1
            await sleep(script.throttle_seconds)
            return _error(429, "rate_limit_exceeded", "the stub's throttle (design note 068)")
        # Design note 088: a calibrated persona answers with one recorded call's latency and
        # output tokens; otherwise the latency is drawn from its timing.
        recorded = sample(persona, uniform(script.seed, digest, arrival, "sample"))
        ledger.in_flight += 1
        try:
            wait = (
                recorded.latency
                if recorded is not None
                else latency(persona.timing, uniform(script.seed, digest, arrival, "latency"))
            )
            await sleep(wait)
        finally:
            ledger.in_flight -= 1
        counting = persona_script(script, persona)
        prompt = text_of(messages)
        blocks = prefix_blocks(prompt, counting)
        cached = cached_tokens(blocks, ledger.cache.get(model, {}), counting)
        ledger.remember(model, blocks)
        said = answer(persona, messages)
        used = usage(prompt, said, cached, persona.reasoning_tokens, counting, recorded)
        counted = ledger.model(model)
        counted.calls += 1
        counted.input_tokens += used.input_tokens
        counted.cached_input_tokens += used.cached_input_tokens
        counted.output_tokens += used.output_tokens
        counted.latency_seconds += wait
        return JSONResponse(
            {
                "id": f"chatcmpl-{digest[:24]}-{arrival}",
                "object": "chat.completion",
                "created": int(clock()),
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": said},
                        "finish_reason": "stop",
                    }
                ],
                "usage": used.openai(),
            },
            headers={"x-stub-latency": f"{wait:.6f}"},
        )

    return app


def create_app_from_environ(environ: Mapping[str, str] | None = None) -> FastAPI:
    """The app for compose's `fake-llm` service: the script and its options from the
    environment (`HABITAT_STUB_*`)."""
    found = os.environ if environ is None else environ
    script = found.get(SCRIPT_ENV)
    calibration = found.get(CALIBRATION_ENV)
    return create_app(
        load_script(
            Path(script) if script else None,
            seed=int(found[SEED_ENV]) if SEED_ENV in found else None,
            throttle=float(found[THROTTLE_ENV]) if THROTTLE_ENV in found else None,
            latency=found.get(LATENCY_ENV),
            capacity=int(found[CAPACITY_ENV]) if CAPACITY_ENV in found else None,
            calibration=load_calibration(Path(calibration)) if calibration else None,
        )
    )
