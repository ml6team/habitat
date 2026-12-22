# pyright: reportUnknownMemberType=false, reportMissingTypeStubs=false
"""The performance agent's two runs and its workshop (design note 159 §3 and §4, "How step 3
is built": B159.54, B159.64 to B159.66; "How steps 4 and 5 are built": B159.93, B159.97).

`run_plan` and `run_implement` run the core's signatures through the runner every agent
shares. Each never raises for a failed agent: the answer then holds an error text and no plan
or change.

The workshop is the agent's bench (`shell.benches`): opened when the ask starts its agent and
closed when that run ends, however it ends (design note 160 §4, B160.36). The agent's tools
of it come from the `workshop` server when the ask names one, as the stack's does: the
server's tools each take the bench's id, which `bound` adds to every call and hides from the
agent, so the agent's code calls `workshop_configuration()` either way (B160.37). An ask with
no such server is given the same functions in this process (B160.39). The run's `Models` is
the bench's, so a learner's tokens count under the agent's cap whichever way its call came
(B159.42, B160.38). A plan's bench offers `configuration` alone (B160.32).

A change set that fails its checks when the agent submits it is returned as an error with no
change; control checks what it is given again, since it trusts no agent's word.

An ask with no plan (B159.93) is run with the lines of an earlier adopted change set to start
from. The strategy's part for the performance agent, when the ask holds one, is added to the
instructions of both runs (B159.97).
"""

from collections.abc import Callable, Mapping, Sequence
from typing import Any

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.harness_asks import (
    AgentUse,
    ImplementAnswer,
    ImplementAsk,
    PlanAnswer,
    PlanAsk,
)

from habitat_learn.core.performance import (
    PLAN_INSTRUCTIONS,
    PLAN_SIGNATURE,
    checked,
    implement_inputs,
    implement_instructions,
    implement_problem,
    implement_signature,
    plan_inputs,
    plan_of,
    plan_refused,
)
from habitat_learn.core.strategy import with_strategy
from habitat_learn.shell.agent import Connect, Served, Tool, bound_to, connect_http, run_agent
from habitat_learn.shell.attempt_round import run_attempt
from habitat_learn.shell.benches import (
    BENCHES,
    PLAN_TOOLS,
    PREFIX,
    WORKSHOP,
    Attempt,
    Benches,
    configuration_tool,
    workshop_tools,
)
from habitat_learn.shell.models import Models, language_model

__all__ = ["bound", "configuration_tool", "run_implement", "run_plan", "workshop_tools"]


def _used(use: AgentUse, error: str | None = None) -> dict[str, Any]:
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


def bound(bench_id: str) -> Served:
    """B160.37: the `workshop` server's tools bound to one bench. Each keeps its name and its
    description, loses `bench` from the arguments the agent is shown, and is called with the
    run's id beside what the agent passed."""
    return bound_to(PREFIX, "bench", bench_id)


def _own(ask: PlanAsk, benches: Benches, bench_id: str) -> list[Tool]:
    """The bench's tools as functions of this process, for an ask with no `workshop` server
    (B160.39); with one, the agent's come from the server and none is given here."""
    if any(server.name == WORKSHOP for server in ask.servers):
        return []
    return benches.functions(bench_id)


def _change_set_refused(submitted: Mapping[str, Any], ask: ImplementAsk) -> str | None:
    """B159.131: the problems of a submitted change set at its checks, as the answer's error
    words them; none when it has none, or the answer holds no `change_set`."""
    if "change_set" not in submitted:
        return None
    problems = checked(submitted["change_set"], ask.bench, ask.department).problems
    return "; ".join(problems) if problems else None


def run_plan(
    ask: PlanAsk,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
    benches: Benches = BENCHES,
) -> PlanAnswer:
    """B159.64: a plan for the ask's diagnosis, or the answer that it is not supported, with
    evidence. The agent reads with its servers' tools and `workshop_configuration`, on a
    bench that offers that tool alone. A plan that cannot be read as one is an error and no
    plan."""
    models = Models(build=build, tokens=ask.caps.tokens)
    with benches.opened(ask.bench, ask.department, models, offers=PLAN_TOOLS) as bench_id:
        ran = run_agent(
            PLAN_SIGNATURE,
            with_strategy(PLAN_INSTRUCTIONS, ask.strategy),
            plan_inputs(ask),
            ask,
            tools=[*_own(ask, benches, bench_id), *tools],
            build=build,
            interpreter_factory=interpreter_factory,
            module=module,
            connect=connect,
            models=models,
            served=bound(bench_id),
            refusal=lambda submitted: plan_refused(submitted, ask.record),
        )
    if ran.answer is None:
        return PlanAnswer(**_used(ran.use))
    plan = plan_of(ran.answer["plan"], ask.record)
    if isinstance(plan, str):
        return PlanAnswer(**_used(ran.use, f"the plan was refused: {plan}"))
    return PlanAnswer(plan=plan, **_used(ran.use))


def run_implement(
    ask: ImplementAsk,
    *,
    tools: Sequence[Tool] = (),
    build: Callable[[ModelEndpoint], Any] = language_model,
    interpreter_factory: Callable[[], Any] | None = None,
    module: Callable[..., Any] = dspy.RLM,
    connect: Connect = connect_http,
    attempt: Attempt = run_attempt,
    benches: Benches = BENCHES,
) -> ImplementAnswer:
    """B159.65: the change set that carries out the ask's plan, one learner-shaped change a
    surface in the order the agent wrote them, with its own summary. B159.54: a change set
    with a problem is an error and no change. `attempt` is the layers' learner. B159.93: an
    ask with no plan starts from `ask.like`, the lines of an earlier adopted change set; one
    with neither is an error before any model is called."""
    unrunnable = implement_problem(ask)
    if unrunnable is not None:
        return ImplementAnswer(error=unrunnable)
    models = Models(build=build, tokens=ask.caps.tokens)
    with benches.opened(ask.bench, ask.department, models, attempt) as bench_id:
        ran = run_agent(
            implement_signature(ask),
            with_strategy(implement_instructions(ask), ask.strategy),
            implement_inputs(ask),
            ask,
            tools=[*_own(ask, benches, bench_id), *tools],
            build=build,
            interpreter_factory=interpreter_factory,
            module=module,
            connect=connect,
            models=models,
            served=bound(bench_id),
            refusal=lambda submitted: _change_set_refused(submitted, ask),
        )
    if ran.answer is None:
        return ImplementAnswer(**_used(ran.use))
    summary = str(ran.answer.get("summary") or "")
    found = checked(ran.answer["change_set"], ask.bench, ask.department)
    if found.problems:
        refused = "the change set was refused at its checks: " + "; ".join(found.problems)
        return ImplementAnswer(summary=summary, **_used(ran.use, refused))
    return ImplementAnswer(changes=found.changes, summary=summary, **_used(ran.use))
