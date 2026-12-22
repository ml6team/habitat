# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportMissingTypeStubs=false, reportUnknownArgumentType=false
"""An agent's interpreter in the stack's sandbox (design note 159, B159.39 and B159.43).

`SandboxInterpreter` is the module's `CodeInterpreter` over the sandbox's HTTP API. `start`
takes one of the sandbox's interpreter workers for the run (`POST /interpreters`); `execute`
posts one step's code (`.../call`) and, while the sandbox answers with a tool request, runs
that tool in this process and posts its result (`.../answer`), until the step is done;
`shutdown` ends the session, and its worker with it. So the agent's code runs with no network
and no credentials, and a tool's address and key never enter the sandbox.

It fails closed. No free worker, a session the sandbox lost, a sandbox that stops answering or
a step past the service's own limit ends the run with `CodeInterpreterError`, which the module
does not hand back to the model; nothing is run locally in its place.
"""

import asyncio
import inspect
import json
import time
from collections.abc import Callable
from typing import Any, cast

import httpx
from dspy.primitives.code_interpreter import CodeExecutionError, CodeInterpreterError, FinalOutput

from habitat_learn.core.diagnose import STEP_SECONDS

SANDBOX_URL_ENV = "HABITAT_SANDBOX_URL"
# One request waits for the sandbox's step clock (120 s) and its margin, and no longer.
REQUEST_SECONDS = 180.0
ANSWER_LIMIT = 1024 * 1024
ERROR_CHARS = 2000
INSTRUCTIONS = (
    "Code runs as Python 3.12 in a sandbox with the standard library only: no package for data "
    "analysis is installed, no network, and no file of yours. Variables, imports and functions "
    "persist from one step to the next. The tools and SUBMIT are global functions; a tool's "
    "arguments and result are JSON values. What you print is returned, and a last line that is "
    "an expression is printed. A step that computes for more than two minutes without calling a "
    "tool is stopped and every variable is lost, so work in small steps."
)

Tool = Callable[..., Any]
Clock = Callable[[], float]


def _detail(response: httpx.Response) -> str:
    try:
        found = response.json()
    except ValueError:
        return response.text[:ERROR_CHARS]
    if isinstance(found, dict) and "detail" in found:
        return str(cast("dict[str, Any]", found)["detail"])[:ERROR_CHARS]
    return response.text[:ERROR_CHARS]


class SandboxInterpreter:
    """One agent's run in one interpreter worker of the sandbox. `tools` is the mutable
    dictionary the module fills, `output_fields` the fields `SUBMIT` takes."""

    execution_instructions: str = INSTRUCTIONS

    def __init__(
        self,
        url: str,
        *,
        tools: dict[str, Tool] | None = None,
        output_fields: list[dict[str, Any]] | None = None,
        step_seconds: float = STEP_SECONDS,
        transport: httpx.BaseTransport | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self.tools: dict[str, Tool] = dict(tools or {})
        self.output_fields: list[dict[str, Any]] | None = output_fields
        self.step_seconds = step_seconds
        self._clock = clock
        self._client = httpx.Client(
            base_url=url.rstrip("/"), timeout=REQUEST_SECONDS, transport=transport
        )
        self._session: str | None = None
        self._ended = False

    # --- The session ---

    def _fail(self, message: str) -> CodeInterpreterError:
        """End the session for good and name why (B159.39)."""
        self._release()
        return CodeInterpreterError(message[:ERROR_CHARS])

    def _release(self) -> None:
        session, self._session, self._ended = self._session, None, True
        try:
            if session is not None:
                self._client.delete(f"/interpreters/{session}", timeout=10.0)
        except httpx.HTTPError:
            pass  # the sandbox ends a session nobody closes at its own clock
        finally:
            self._client.close()

    def start(self) -> None:
        if self._ended:
            raise CodeInterpreterError("the sandbox interpreter's session has ended")
        if self._session is not None:
            return
        try:
            response = self._client.post("/interpreters")
        except httpx.HTTPError as error:
            raise self._fail(
                f"the sandbox did not answer: {type(error).__name__}: {error}"
            ) from error
        if response.status_code != 201:
            raise self._fail(
                f"no interpreter worker of the sandbox is free ({response.status_code}): "
                f"{_detail(response)}"
            )
        self._session = str(response.json()["interpreter"])

    def shutdown(self) -> None:
        if not self._ended:
            self._release()

    def __call__(self, code: str, variables: dict[str, Any] | None = None) -> Any:
        return self.execute(code, variables)

    # --- A step ---

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(f"/interpreters/{self._session}/{path}", json=body)
        except httpx.HTTPError as error:
            raise self._fail(
                f"the sandbox stopped answering: {type(error).__name__}: {error}"
            ) from error
        if response.status_code != 200:
            raise self._fail(
                f"the sandbox lost the interpreter's session ({response.status_code}): "
                f"{_detail(response)}"
            )
        found = response.json()
        if not isinstance(found, dict) or set(cast("dict[str, Any]", found)) not in (
            {"done"},
            {"broker"},
        ):
            raise self._fail("the sandbox answered something other than a frame")
        return cast("dict[str, Any]", found)

    def _run_tool(self, request: Any) -> dict[str, Any]:
        """A tool's result as the sandbox takes it: its value, or the error the code gets."""
        asked = cast("dict[str, Any]", request) if isinstance(request, dict) else {}
        name, arguments = asked.get("tool"), asked.get("arguments")
        positional = asked.get("positional", [])
        tool = self.tools.get(name) if isinstance(name, str) else None
        if tool is None or not isinstance(arguments, dict) or not isinstance(positional, list):
            return {"error": f"no tool {name!r} was given to this agent"}
        try:
            value = tool(*cast("list[Any]", positional), **cast("dict[str, Any]", arguments))
            if inspect.isawaitable(value):
                value = asyncio.run(cast("Any", value))
        except Exception as error:
            return {"error": f"{type(error).__name__}: {error}"[:ERROR_CHARS]}
        try:
            size = len(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError, RecursionError) as error:
            return {"error": f"the result of {name} is not JSON: {error}"[:ERROR_CHARS]}
        if size > ANSWER_LIMIT:
            return {"error": f"the result of {name} is larger than 1 MiB ({size} bytes): ask less"}
        return {"value": value}

    def execute(self, code: str, variables: dict[str, Any] | None = None) -> Any:
        """One step: the printed text, `FinalOutput` when the code called SUBMIT, `SyntaxError`
        or `CodeExecutionError` for the code's own failures, `CodeInterpreterError` when the
        session is lost."""
        given = dict(variables or {})
        try:
            json.dumps(given, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise CodeInterpreterError(f"a step's variables are JSON values: {error}") from error
        self.start()
        deadline = self._clock() + self.step_seconds
        fields = [str(field["name"]) for field in self.output_fields or []]
        frame = self._post(
            "call", {"code": code, "variables": given, "tools": list(self.tools), "fields": fields}
        )
        while "broker" in frame:
            result = self._run_tool(frame["broker"])
            if self._clock() >= deadline:
                break
            frame = self._post("answer", {"result": result})
        if self._clock() >= deadline:
            raise self._fail(f"a step ran for more than {self.step_seconds:g} s with its tools")
        done = cast("dict[str, Any]", frame["done"]) if isinstance(frame["done"], dict) else {}
        kind, output = done.get("kind"), str(done.get("output") or "")
        if kind == "result":
            return output or None
        if kind == "final":
            return FinalOutput(done.get("fields"))
        if kind == "syntax":
            raise SyntaxError(str(done.get("error")))
        if kind in ("error", "restarted"):
            printed = f"\n\nPrinted before the error:\n{output}" if output else ""
            raise CodeExecutionError(f"{done.get('error')}{printed}")
        raise self._fail(f"the sandbox answered a step with an unknown kind {kind!r}")


class SandboxInterpreterFactory:
    """A fresh `SandboxInterpreter` per run, on the sandbox at `url`."""

    execution_instructions: str = INSTRUCTIONS

    def __init__(
        self,
        url: str,
        *,
        step_seconds: float = STEP_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.url = url
        self.step_seconds = step_seconds
        self.transport = transport

    def __call__(self) -> SandboxInterpreter:
        return SandboxInterpreter(
            self.url, step_seconds=self.step_seconds, transport=self.transport
        )
