# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
"""The diagnostic agent as a recursive language model (design note 159 §3 and §4, B159.35).

`run_diagnosis` runs the core's signature through the one runner every agent shares
(`shell.agent.run_agent`): the main model (the experiment's lab runner model), the second
model for reading in bulk, the agent's tools and an interpreter. It returns the checked
diagnoses with what the run used, and never raises for a failed agent: the result then holds
an error text and no diagnosis.

The tools and the interpreter are the runner's: a server's tools are named `<server>_<tool>`
and run in this process, outside the interpreter. Without a factory passed in the agent's
code runs in the stack's sandbox at `HABITAT_SANDBOX_URL`, and with the variable unset the
diagnosis ends with an error that says no sandbox is configured, before any model is called
(B159.39). `LocalInterpreterFactory`, the package's CPython worker, is for tests and
development and is used only when passed explicitly: it is not a sandbox.
"""

from collections.abc import Callable, Sequence
from typing import Any

import dspy
from habitat_core.domain import ModelEndpoint

from habitat_learn.core.diagnose import (
    CONTRACT,
    INSTRUCTIONS,
    SIGNATURE,
    DiagnoseRequest,
    DiagnoseResult,
    diagnoses_of,
    diagnoses_refused,
)
from habitat_learn.core.strategy import with_strategy
from habitat_learn.shell.agent import (
    Connect,
    LocalInterpreterFactory,
    ProseAdapter,
    Tool,
    connect_http,
    run_agent,
    server_tools,
)
from habitat_learn.shell.models import language_model

__all__ = [
    "LocalInterpreterFactory",
    "ProseAdapter",
    "connect_http",
    "run_diagnosis",
    "server_tools",
]


def run_diagnosis(
    request: DiagnoseRequest,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
) -> DiagnoseResult:
    """B159.35: one diagnosis. `tools` are plain functions given beside the servers' tools;
    `build` makes a model for an endpoint and `module` the recursive language model, both
    replaced by stand-ins in tests. B159.42: once both models have used `caps.tokens`, the
    next model call is refused before it is sent, and the result holds the cap's error text,
    no diagnosis, and what the run used. B159.97: the strategy's part for the diagnostic
    agent, when the request holds one, is added to its instructions. B159.126: the first
    answer with an item the record refuses is returned to the agent's code."""
    ran = run_agent(
        SIGNATURE,
        with_strategy(INSTRUCTIONS, request.strategy),
        {"scope": request.scope, "question": request.question, "contract": CONTRACT},
        request,
        tools=tools,
        build=build,
        interpreter_factory=interpreter_factory,
        module=module,
        connect=connect,
        refusal=lambda submitted: diagnoses_refused(submitted, request.scope),
    )
    kept, refused = (
        diagnoses_of(ran.answer["diagnoses"], request.scope) if ran.answer is not None else ((), ())
    )
    return DiagnoseResult(
        diagnoses=kept,
        refused=refused,
        iterations=ran.use.iterations,
        second_model_calls=ran.use.second_model_calls,
        second_model_seconds=ran.use.second_model_seconds,
        second_model_cut_off=ran.use.second_model_cut_off,
        usage=ran.use.usage,
        trajectory=ran.trajectory,
        error=ran.use.error,
    )
