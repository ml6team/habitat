# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportMissingTypeStubs=false, reportUnknownArgumentType=false
"""One runner for every agent of the harness (design note 159 §3 and §4, "How step 3 is built").

`run_agent` builds `dspy.RLM` from a signature with the agent's main model (the experiment's
lab runner model), its second model for reading in bulk, its tools and an interpreter, runs it
once, and returns the fields the agent submitted with what the run used. It never raises for a
failed agent: the answer is then none and the use holds an error text.

Tools. The module runs a tool in this process, outside the interpreter, so no address or key
enters the interpreter. A tool is a plain Python function, or a tool of an MCP server reached
over streamable HTTP: a server's tools are wrapped with `dspy.Tool.from_mcp_tool` and named
`<server>_<tool>` (`interactions_search`, `memory_read`). A server that names `tools` gives the
agent those and no other. Behind the gateway (design note 160) a server's address is the
gateway's with the agent's key: the gateway's rules are the grant, its listing holds every
granted target's tools as `<target>_<tool>`, and the agent is given those of the address's
target under the same `<server>_<tool>` names (B160.12). The MCP
clients live on one event loop in a thread of their own for the length of the run, and each
wrapped tool is a synchronous function that waits on that loop, because the interpreter calls
tools from its own threads.

The interpreter (B159.39). Without a factory passed in, the agent's code runs in the stack's
sandbox, at the address `HABITAT_SANDBOX_URL` names. With the variable unset the run ends with
an error that says so, before any model is called: nothing is run locally in the sandbox's
place. `LocalInterpreterFactory` is the package's CPython worker, for tests and development
only, and only when passed explicitly: it is not a sandbox, and its worker runs as the
service's user with the service's environment and network.

The caps (B159.42). The models are built through `Models` with the run's token cap; once both
have used it, the next model call is refused before it is sent and the run returns nothing. A
caller that shares its `Models` with its own tools (the performance agent's workshop) has
their model calls counted under the same cap.
"""

import asyncio
import json
import logging
import os
import threading
import time
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    contextmanager,
)
from dataclasses import dataclass, field
from typing import Any, Protocol

import dspy
import httpx2
from dspy.primitives.code_interpreter import FinalOutput
from dspy.utils.callback import BaseCallback
from dspy.utils.exceptions import AdapterParseError
from habitat_core.domain import ModelEndpoint
from habitat_core.harness_asks import AgentUse
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import MCP_DEFAULT_TIMEOUT, create_mcp_http_client

from habitat_learn.core.attempts import stopped_at_limit
from habitat_learn.core.diagnose import (
    CUT_OFF_TOLD,
    STEP_NOTE,
    STEP_NOTE_ASK,
    STEP_SECONDS,
    cut_off_line,
    history_as_asked,
    returned_answer,
    served_tool,
    step_of_reply,
    tool_name,
)
from habitat_learn.core.usage import answered_iterations, token_cap_error
from habitat_learn.shell.interpreter import SANDBOX_URL_ENV, SandboxInterpreterFactory
from habitat_learn.shell.models import Models, language_model

# One tool call may wait this long for its server.
TOOL_SECONDS = 300.0
# The workshop's tools run a layer's learner inside one call, which takes minutes: its call
# may wait as long as one step of the agent's code may run (design note 160, stage B).
SERVER_SECONDS: dict[str, float] = {"workshop": STEP_SECONDS}
ERROR_CHARS = 2000
NO_SANDBOX = (
    f"no sandbox is configured ({SANDBOX_URL_ENV} is not set): an agent's code runs in the "
    "sandbox's interpreter and nowhere else, so the agent was not started"
)

Tool = Callable[..., Any]
Connect = Callable[[Any], AbstractAsyncContextManager[Any]]
# What a caller makes of the servers' wrapped tools before the module holds them.
Served = Callable[[list[Any]], list[Any]]


class Caps(Protocol):
    """An agent's caps as the runner reads them (`AgentCaps`, or the diagnosis's own)."""

    @property
    def iterations(self) -> int: ...
    @property
    def second_model_calls(self) -> int: ...
    @property
    def output_chars(self) -> int: ...
    @property
    def tokens(self) -> int: ...


class Server(Protocol):
    """One MCP server as the runner reads it (`ServerAddress`, or the diagnosis's own, which
    names no `tools` and so gives every tool the server lists)."""

    @property
    def name(self) -> str: ...
    @property
    def url(self) -> str: ...
    @property
    def key(self) -> str | None: ...


class Run(Protocol):
    """What every agent's ask holds (`AgentRun`): its models, its servers and its caps."""

    @property
    def model(self) -> ModelEndpoint: ...
    @property
    def second_model(self) -> ModelEndpoint: ...
    @property
    def servers(self) -> Sequence[Server]: ...
    @property
    def caps(self) -> Caps: ...


@dataclass(frozen=True)
class AgentRan:
    """One run of an agent: the fields it submitted (none when it failed or was capped), what
    the run used, and the entries of the module's trajectory."""

    answer: Mapping[str, Any] | None
    use: AgentUse
    trajectory: int = 0


class LocalInterpreterFactory:
    """The package's local CPython worker, one per run: for tests and development, passed
    explicitly. Not a sandbox, and never the default (B159.39)."""

    execution_instructions: str = dspy.LocalInterpreter.execution_instructions

    def __call__(self) -> Any:
        return dspy.LocalInterpreter(execution_timeout=STEP_SECONDS)


# Design note 159 (B159.126): a submitted answer's refusal in the record's words, or none.
Refusal = Callable[[Mapping[str, Any]], str | None]


class Returning:
    """B159.126, B159.127: a run's interpreters, with the first SUBMIT the record would
    refuse returned to the agent's code as the step's error. The interpreter and what the
    code computed stay as they are; whatever is submitted after that is the run's answer.
    A refusal that cannot be worked out returns nothing: the answer is checked after the run
    as before."""

    def __init__(self, factory: Callable[[], Any], refusal: Refusal) -> None:
        self._factory = factory
        self._refusal = refusal
        self.execution_instructions: str = getattr(factory, "execution_instructions", "")
        self.returned = 0

    def _said(self, result: Any) -> str | None:
        if self.returned or not isinstance(result, FinalOutput):
            return None
        if not isinstance(result.output, Mapping):
            return None
        try:
            return self._refusal(result.output)  # pyright: ignore[reportUnknownArgumentType]
        except Exception:
            log.exception("a submitted answer could not be checked before the run ended")
            return None

    def __call__(self) -> Any:
        interpreter = self._factory()
        execute = interpreter.execute

        def checked(code: str, variables: dict[str, Any] | None = None) -> Any:
            result = execute(code, variables=variables)
            said = self._said(result)
            if said is None:
                return result
            self.returned += 1
            log.warning("a submitted answer was returned to the agent once (B159.126): %s", said)
            return returned_answer(said)

        interpreter.execute = checked
        return interpreter


def sandbox_factory() -> SandboxInterpreterFactory | None:
    """The default interpreter: the stack's sandbox at `HABITAT_SANDBOX_URL`; none when the
    variable is unset, and the run then ends before it starts."""
    url = os.environ.get(SANDBOX_URL_ENV, "").strip()
    return SandboxInterpreterFactory(url) if url else None


@asynccontextmanager
async def connect_http(server: Server) -> AsyncGenerator[Any]:
    """An MCP client on the server's address over streamable HTTP, with the agent's key when
    the server is behind the gateway."""
    headers = {"authorization": f"Bearer {server.key}"} if server.key else {}
    seconds = tool_seconds(server.name)
    http = create_mcp_http_client(
        headers=headers, timeout=httpx2.Timeout(MCP_DEFAULT_TIMEOUT, read=seconds)
    )
    transport = streamable_http_client(server.url, http_client=http)
    async with http, Client(transport, read_timeout_seconds=seconds) as client:  # type: ignore[arg-type]
        yield client


def tool_seconds(server: str) -> float:
    """How long one call of a tool of `server` may wait for its answer."""
    return SERVER_SECONDS.get(server, TOOL_SECONDS)


def _waiting(server: str, name: str, tool: Any, loop: asyncio.AbstractEventLoop) -> Any:
    """A server's tool `name` under the server's name, as a synchronous function that runs
    the call on the loop the server's client lives on. The description and arguments are the
    tool's; the call names the tool as the server (or the gateway) listed it."""

    def call(**arguments: Any) -> Any:
        return asyncio.run_coroutine_threadsafe(tool.acall(**arguments), loop).result()

    return dspy.Tool(
        func=call,
        name=tool_name(server, name),
        desc=tool.desc,
        args=tool.args,
        arg_types=tool.arg_types,
        arg_desc=tool.arg_desc,
    )


def _granted(server: Server) -> frozenset[str] | None:
    """The tools of a server its address narrows the agent to; none: every tool it lists."""
    named: Sequence[object] = getattr(server, "tools", ()) or ()
    return frozenset(str(name) for name in named) if named else None


@contextmanager
def server_tools(servers: Sequence[Server], connect: Connect = connect_http):
    """The servers' tools the agent is given, wrapped for the module, while the block runs.
    One task on one loop opens the clients, waits, and closes them, since a client is closed
    by the task that opened it."""
    if not servers:
        yield []
        return
    loop = asyncio.new_event_loop()
    ready: Future[list[Any]] = Future()
    done = asyncio.Event()

    async def serve() -> None:
        try:
            async with AsyncExitStack() as stack:
                found: list[Any] = []
                for server in servers:
                    client = await stack.enter_async_context(connect(server))
                    listed = await client.list_tools()
                    granted = _granted(server)
                    prefix = str(getattr(server, "prefix", "") or "")
                    for tool in listed.tools:
                        name = served_tool(server.name, prefix, bool(server.key), tool.name)
                        if name is None or (granted is not None and name not in granted):
                            continue
                        wrapped = dspy.Tool.from_mcp_tool(client, tool, result_mode="structured")
                        found.append(_waiting(server.name, name, wrapped, loop))
                ready.set_result(found)
                await done.wait()
        except BaseException as error:
            if ready.done():
                raise
            ready.set_exception(error)

    thread = threading.Thread(target=loop.run_until_complete, args=(serve(),), daemon=True)
    thread.start()
    try:
        yield ready.result()
    finally:
        loop.call_soon_threadsafe(done.set)
        thread.join(timeout=30)
        if not thread.is_alive():
            loop.close()


log = logging.getLogger(__name__)


# The field the module itself reads a step's prose from (`dspy.RLM` reads `pred.reasoning`).
_MODULE_NOTE = "reasoning"


def wire_signature(signature: Any) -> Any:
    """A step's signature as the model is asked (B159.122): the module's `reasoning` field,
    which asks the model to think step by step, is replaced by `note`, one short line on what
    the step's code does. A signature that is no step's (no `reasoning` beside `code`) is
    returned as it is."""
    outputs = signature.output_fields
    if _MODULE_NOTE not in outputs or "code" not in outputs:
        return signature
    asked = signature.delete(_MODULE_NOTE)
    return asked.insert(0, STEP_NOTE, dspy.OutputField(desc=STEP_NOTE_ASK), str)


def _as_asked(message: dict[str, Any], *, told: bool) -> dict[str, Any]:
    """One message of a step's ask as it is sent."""
    content = message.get("content")
    if not isinstance(content, str):
        return message
    shown = history_as_asked(content)
    if told and message.get("role") == "system":
        shown = f"{shown}\n\n{CUT_OFF_TOLD}"
    return {**message, "content": shown}


class ProseAdapter(dspy.ChatAdapter):
    """The chat adapter, which asks a step for one line on what it does and its code
    (B159.122) and also reads a step written as prose and one fenced block of code (B159.35),
    or as prose and an invocation of the interpreter (B159.120): a model served through an
    agent harness answers those ways, and the JSON fallback cannot read them either."""

    def __init__(self) -> None:
        super().__init__(use_json_adapter_fallback=False)

    def __call__(
        self,
        lm: Any,
        lm_kwargs: dict[str, Any],
        signature: Any,
        demos: list[dict[str, Any]],
        inputs: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """B159.119, B159.121: an answer that cannot be read is asked for once more, with the
        same messages; a second one that cannot be read is the run's error. Nothing else is
        asked again: a server's failure or refusal is no `AdapterParseError` (B159.118).
        B159.122: the model is asked with the step's signature as `wire_signature` writes it,
        and the module is handed the line under the name it reads."""
        asked = wire_signature(signature)
        try:
            found = super().__call__(lm, lm_kwargs, asked, demos, inputs)
        except AdapterParseError:
            log.warning("a step's answer could not be read: asked once more (B159.121)")
            found = super().__call__(lm, lm_kwargs, asked, demos, inputs)
        if asked is signature:
            return found
        return [
            {(_MODULE_NOTE if name == STEP_NOTE else name): value for name, value in one.items()}
            for one in found
        ]

    def format(
        self, signature: Any, demos: list[dict[str, Any]], inputs: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """B159.123: the earlier steps' lines are shown under "Note:", as they were asked.
        B164.4: a step's ask says what a cut-off answer of the second model starts with, after
        the agent's own instructions, which stay as they are (B159.97)."""
        messages = super().format(signature, demos, inputs)
        step = STEP_NOTE in signature.output_fields and "code" in signature.output_fields
        return [_as_asked(message, told=step) for message in messages]

    def parse(self, signature: Any, completion: str) -> dict[str, Any]:
        try:
            return super().parse(signature, completion)
        except Exception:
            step = step_of_reply(completion)
            fields = set(signature.output_fields)
            line = next(iter(fields & {STEP_NOTE, _MODULE_NOTE}), None)
            if step is None or line is None or fields != {line, "code"}:
                raise
            return {line: step[0], "code": step[1]}


class _Steps(BaseCallback):
    """Counts the calls of one predictor: the module's steps."""

    def __init__(self) -> None:
        self.predictor: object = None
        self.count = 0

    def on_module_start(self, call_id: str, instance: Any, inputs: dict[str, Any]) -> None:  # noqa: ARG002
        if instance is self.predictor:
            self.count += 1


@dataclass
class Reads:
    """What the second model's asks of one run took (design note 164, B164.4, B164.6): when
    the first was sent and the last answered, and how many answers ended at the output cap.
    Asks of one batch run on threads of their own, so every change is made under the lock."""

    cut_off: int = 0
    first_sent: float | None = None
    last_answered: float | None = None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def seconds(self) -> float:
        """From the first ask sent to the last answered; nothing while none was answered."""
        if self.first_sent is None or self.last_answered is None:
            return 0.0
        return round(max(0.0, self.last_answered - self.first_sent), 3)


def _mark_cut_off(response: Any, line: str) -> bool:
    """Whether `response` ended at its output cap (the provider's finish reason `length`,
    B138.2); each choice that did then starts with `line`. A response of another shape is
    left as it is."""
    if not stopped_at_limit({"response": response}):
        return False
    for choice in getattr(response, "choices", None) or ():
        message = getattr(choice, "message", None)
        if getattr(choice, "finish_reason", None) == "length" and message is not None:
            message.content = f"{line}\n{message.content or ''}"
    return True


def reading(lm: Any, cap: int | None, clock: Callable[[], float] = time.monotonic) -> Reads:
    """`lm` as an agent's second model (design note 164): every ask is timed, and an answer
    that ended at the output cap of `cap` tokens reaches the agent's code with a first line
    that says so (B164.4). Nothing is asked again. An answer that ended before the cap is
    returned unchanged (B164.5). The wrapping is where the model sends its request, as the
    token cap's is, so a call the cap refused is neither timed as answered nor counted."""
    reads = Reads()
    line = cut_off_line(cap)

    def sent() -> None:
        now = clock()
        with reads.lock:
            if reads.first_sent is None:
                reads.first_sent = now

    def answered(response: Any) -> Any:
        cut = _mark_cut_off(response, line)
        now = clock()
        with reads.lock:
            reads.last_answered = now
            reads.cut_off += int(cut)
        return response

    forward, aforward = lm.forward, getattr(lm, "aforward", None)

    def timed_forward(*args: Any, **kwargs: Any) -> Any:
        sent()
        return answered(forward(*args, **kwargs))

    lm.forward = timed_forward
    if aforward is not None:

        async def timed_aforward(*args: Any, **kwargs: Any) -> Any:
            sent()
            return answered(await aforward(*args, **kwargs))

        lm.aforward = timed_aforward
    return reads


def _output_cap(endpoint: ModelEndpoint) -> int | None:
    found = endpoint.params.get("max_tokens")
    return found if isinstance(found, int) and found > 0 else None


def used(use: AgentUse, error: str | None = None) -> dict[str, Any]:
    """What a run used, as an answer's own fields; `error` in place of the run's when the
    answer it returned was refused."""
    return {
        "iterations": use.iterations,
        "second_model_calls": use.second_model_calls,
        "second_model_seconds": use.second_model_seconds,
        "second_model_cut_off": use.second_model_cut_off,
        "usage": use.usage,
        "error": error or use.error,
    }


def bound_to(prefix: str, argument: str, value: str) -> Served:
    """The servers' tools whose names start with `prefix`, bound to one value of `argument`
    (a bench of the workshop, a session of the lab server: design note 160, B160.37,
    B160.65). Each keeps its name and its description, loses `argument` from the arguments
    the agent is shown, and is called with `value` beside what the agent passed. A server
    answers a tool's value as structured content; an answer that arrives as text is read as
    the JSON it is. The other tools pass as they are."""

    def bind(tool: Any) -> Any:
        def call(**arguments: Any) -> Any:
            found = tool.func(**{**arguments, argument: value})
            return json.loads(found) if isinstance(found, str) else found

        def shown(given: Any) -> dict[str, Any]:
            return {name: kept for name, kept in dict(given or {}).items() if name != argument}

        return dspy.Tool(
            func=call,
            name=tool.name,
            desc=tool.desc,
            args=shown(tool.args),
            arg_types=shown(tool.arg_types),
            arg_desc=shown(tool.arg_desc),
        )

    def served(tools: list[Any]) -> list[Any]:
        return [bind(tool) if str(tool.name).startswith(prefix) else tool for tool in tools]

    return served


def _error(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"[:ERROR_CHARS]


def run_agent(
    signature: str,
    instructions: str,
    inputs: Mapping[str, Any],
    run: Run,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
    models: Models | None = None,
    served: Served | None = None,
    clock: Callable[[], float] = time.monotonic,
    refusal: Refusal | None = None,
) -> AgentRan:
    """One run of an agent. `signature` is the module's, in DSPy's text form, and `inputs`
    its input fields; `tools` are plain functions given beside the servers' tools, and
    `served` may replace the servers' wrapped tools before the module holds them (the tracker
    collects what the `memory` server acknowledged that way). `build` makes a model for an
    endpoint and `module` the recursive language model, both replaced by stand-ins in tests.
    `models` is the caller's own `Models` when its tools call models too, so that one token
    cap counts them all; it then carries the cap. Each run gets a fresh interpreter, so
    nothing the agent computed outlives the run except what it submitted. `clock` times the
    second model's asks (B164.6). `refusal` says why the record would refuse a submitted
    answer: the first such SUBMIT is returned to the agent's code (B159.126)."""
    factory = interpreter_factory or sandbox_factory()
    if factory is None:
        return AgentRan(answer=None, use=AgentUse(error=NO_SANDBOX))
    if refusal is not None:
        factory = Returning(factory, refusal)
    built = models if models is not None else Models(build=build, tokens=run.caps.tokens)
    main, second = built.lm(run.model), built.lm(run.second_model)
    reads = reading(second, _output_cap(run.second_model), clock)
    steps = _Steps()
    answer: dict[str, Any] | None = None
    trajectory = 0
    error: str | None = None
    try:
        made = dspy.make_signature(signature, instructions)
        with server_tools(run.servers, connect) as listed:
            given = served(list(listed)) if served is not None else list(listed)
            agent = module(
                made,
                max_iters=run.caps.iterations,
                max_llm_calls=run.caps.second_model_calls,
                max_output_chars=run.caps.output_chars,
                tools=[*given, *tools],
                sub_lm=second,
                interpreter_factory=factory,
            )
            steps.predictor = agent.generate_action
            callbacks = [*dspy.settings.get("callbacks", []), steps]
            with dspy.context(lm=main, callbacks=callbacks, adapter=ProseAdapter()):
                found = agent(**dict(inputs))
        trajectory = len(found.trajectory)
        answer = {name: getattr(found, name) for name in made.output_fields}
    except Exception as failed:
        error = _error(failed)
    iterations = steps.count
    if built.capped is not None:
        # Whatever the module made of the refused call, a capped run returns nothing.
        iterations = answered_iterations(steps.count, main.history)
        answer, trajectory = None, 0
        error = token_cap_error(built.capped.cap, iterations)
    return AgentRan(
        answer=answer,
        use=AgentUse(
            iterations=iterations,
            second_model_calls=len(second.history),
            second_model_seconds=reads.seconds,
            second_model_cut_off=reads.cut_off,
            usage=built.usage(),
            error=error,
        ),
        trajectory=trajectory,
    )
