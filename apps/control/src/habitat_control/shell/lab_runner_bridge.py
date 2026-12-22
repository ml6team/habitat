"""The harness bridge (design note 142 §3): a local agent harness served as an
OpenAI-compatible chat endpoint, so the gateway routes the lab runner roles to it like any
other backend. It runs on the host, beside the harness and its login, never in a container.

One completion runs the harness once, headless, in an empty temporary directory removed
afterwards; at most `concurrency` run at a time. A harness that fails answers 502 with its
error, so the learner's call fails as a throttled backend's would and is retried by its pacing.

Design note 169, part 6 (B169.12): a refusal of the harness's provider answers 400 with the
words `PROVIDER_REFUSED`, so it is not retried (a client retries only transient failures)
and control counts it as a refusal, apart from a failure of the harness.
"""

import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from habitat_core.workspace import Harness
from pydantic import BaseModel, ConfigDict, JsonValue

from habitat_control.core.harnesses import (
    BINARIES,
    Answer,
    Call,
    completion,
    forced_tool_ask,
    harness_call,
    isolated_env,
    parse_answer,
    prompt_of,
    refusal_of,
)

# What runs a call: its command in a directory within a timeout, answering the exit code,
# its output and its error output. Tests fake it; the bridge runs the harness.
Runner = Callable[[Call, Path, float], tuple[int, str, str]]
TIMEOUT: Final = 900.0


class HarnessMissingError(Exception):
    pass


class ChatRequest(BaseModel):
    # The OpenAI request's other fields (temperature, max_tokens, tools) are read by no
    # harness; they are accepted and ignored.
    model_config = ConfigDict(extra="ignore")

    model: str
    messages: list[dict[str, JsonValue]]
    # Design note 156, D6: a forced tool is asked for in the prompt (`forced_tool_ask`).
    tools: list[JsonValue] = []
    tool_choice: JsonValue = None


def run_call(
    call: Call, cwd: Path, timeout: float, environ: Mapping[str, str] | None = None
) -> tuple[int, str, str]:
    """One harness command in `cwd`. Design note 169, part 8 (B169.30): with an environment
    of its own (`isolated_env` of the host's, or of `environ`), so no key, base URL, config
    directory or user instruction of the host reaches the lab runner."""
    try:
        found = subprocess.run(
            call.argv, input=call.stdin, cwd=cwd, capture_output=True, text=True,
            timeout=timeout, check=False,
            env=isolated_env(os.environ if environ is None else environ),
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return 124, "", f"the harness ran past {timeout:.0f} seconds"
    return found.returncode, found.stdout, found.stderr


def _failed(message: str) -> JSONResponse:
    return JSONResponse(
        status_code=502, content={"error": {"message": message, "type": "harness_error"}}
    )


def _refused(message: str) -> JSONResponse:
    """B169.12: a refusal of the provider, which no client retries."""
    return JSONResponse(
        status_code=400, content={"error": {"message": message, "type": "provider_refused"}}
    )


def create_bridge(
    harness: Harness,
    *,
    which: Callable[[str], str | None] = shutil.which,
    runner: Runner = run_call,
    concurrency: int = 2,
    timeout: float = TIMEOUT,
    effort: str | None = None,
) -> FastAPI:
    """The bridge for `harness`, each call at `effort` when one is named; refuses (B142.3)
    when its command is not on this machine."""
    binary = BINARIES[harness]
    if which(binary) is None:
        raise HarnessMissingError(
            f"the {harness} harness is not installed on this machine: no `{binary}` on the PATH"
        )
    slots = threading.BoundedSemaphore(concurrency)
    app = FastAPI(title="Habitat harness bridge", description="Design note 142.")

    @app.get("/healthz")
    def healthz() -> dict[str, JsonValue]:  # pyright: ignore[reportUnusedFunction]
        return {"ok": True, "harness": harness}

    @app.get("/v1/models")
    def models() -> dict[str, JsonValue]:  # pyright: ignore[reportUnusedFunction]
        return {"object": "list", "data": [{"id": harness, "object": "model"}]}

    @app.post("/v1/chat/completions", response_model=None)
    def chat(request: ChatRequest) -> dict[str, JsonValue] | JSONResponse:  # pyright: ignore[reportUnusedFunction]
        system, prompt = prompt_of(request.messages)
        prompt += forced_tool_ask(request.tools, request.tool_choice)
        call = harness_call(harness, request.model, system, prompt, effort)
        with slots, tempfile.TemporaryDirectory(prefix="habitat-lab-runner-") as cwd:
            code, stdout, stderr = runner(call, Path(cwd), timeout)
        refused = refusal_of(harness, stdout)
        if refused is not None:
            return _refused(refused)
        if code != 0:
            return _failed(f"the {harness} harness exited {code}: {(stderr or stdout)[-500:]}")
        found = parse_answer(harness, stdout)
        if not isinstance(found, Answer):
            return _failed(found)
        return completion(request.model, found, int(time.time()), f"chatcmpl-{uuid.uuid4().hex}")

    return app
