# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""EnvHarness's designer as the search's operators (design note 027).

`LLMHarnessAgent` writes, refines and judges candidates; Habitat supplies the system prompt,
the model role, the traces (from job results, train only) and the conversion from EnvHarness's
`Candidate` to a variant. The model is reached through EnvHarness's own LiteLLM client,
wrapped so that a small model that answers in text instead of a tool call still counts, and so
that every answered call's usage is kept for the round's result (design note 100).

Design note 103: every call is admitted by the search's job API first, with its size and what
the designer's calls used so far; a refused call is never made. A call the gateway refuses for
its key's budget is never retried. Either ends the search with what it found so far.
"""

import json
import re
import sys
import time
from collections.abc import Callable
from typing import Any

from envharness.agents.harness_agent import HarnessAgentContext, LLMHarnessAgent
from envharness.core.types import (
    Action,
    BaselineRolloutSummary,
    BaselineSnapshot,
    Candidate,
    Decision,
    FailureAnalysis,
    Step,
    Trace,
)
from envharness.infra.llm import ChatResponse, LiteLLMClient, LLMClient, Message, ToolCall
from envharness.orchestration.objectives import DifficultyZone
from habitat_core.domain import ModelEndpoint, ToolSpec
from habitat_core.environment import EnvVariant
from habitat_core.episodes import Usage
from habitat_core.learning import DEFAULT_MAX_OUTPUT, JobRefused

from habitat_envsearch.core.admission import (
    RETRIES,
    admit_request,
    budget_refusal,
    is_transient,
    prompt_text,
    retry_wait,
)
from habitat_envsearch.core.search import (
    Decision as HabitatDecision,
)
from habitat_envsearch.core.search import (
    Node,
    Rollouts,
    candidate_variant,
    judges_label,
    judges_summary,
)
from habitat_envsearch.core.usage import DESIGN_ROLE, designer_usage
from habitat_envsearch.shell.jobs import SearchStopped
from habitat_envsearch.shell.ports import Admission, TaskView
from habitat_envsearch.shell.prompts import SYSTEM

FENCED = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


def _json_object(text: str) -> dict[str, Any] | None:
    found = FENCED.search(text)
    candidate = found.group(1) if found else text[text.find("{") : text.rfind("}") + 1]
    try:
        parsed = json.loads(candidate)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


class TolerantClient(LLMClient):
    """A forced tool call that comes back as JSON text still counts as the call."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.model_id = inner.model_id

    def chat(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] = "auto",
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        response = self.inner.chat(messages, tools, tool_choice, temperature, max_tokens, **kwargs)
        if response.tool_calls or not tools or not isinstance(tool_choice, dict):
            return response
        name = str(tool_choice.get("function", {}).get("name", ""))
        arguments = _json_object(response.content or "")
        if not name or arguments is None:
            return response
        return ChatResponse(
            content=response.content,
            tool_calls=[ToolCall(id="text", name=name, arguments=arguments)],
            raw=response.raw,
        )


class GatewayBudgetSpent(SearchStopped):
    """The gateway answered a designer call 429 with the budget marker (design note 103,
    B103.5): the role's key is past its budget. The call is not retried and no rollout is
    scored for it; the search ends with `stopped: gateway_budget`."""

    def __init__(self, role: str, answer: str) -> None:
        super().__init__(
            JobRefused(
                cause="gateway_budget",
                text=f"the gateway refused a {role} call, its key's budget is spent: "
                f"{answer[:200]}",
            )
        )


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


class RetryingClient(LLMClient):
    """Retries a throttled or failed call as EnvHarness's client did for the designer (two
    retries, after 1 and 2 seconds), but never a call the gateway refused for its key's budget
    (B103.5): that raises `GatewayBudgetSpent` at once. The client inside retries nothing."""

    def __init__(
        self,
        inner: LLMClient,
        role: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
        log: Callable[[str], None] = _stderr,
    ) -> None:
        self.inner = inner
        self.model_id = inner.model_id
        self.role = role
        self.sleep = sleep
        self.log = log

    def chat(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] = "auto",
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        for attempt in range(RETRIES + 1):
            try:
                return self.inner.chat(
                    messages, tools, tool_choice, temperature, max_tokens, **kwargs
                )
            except Exception as error:
                answer = budget_refusal(error)
                if answer is not None:
                    raise GatewayBudgetSpent(self.role, answer) from error
                if not is_transient(error) or attempt == RETRIES:
                    raise
                seconds = retry_wait(attempt)
                self.log(
                    f"designer retry {attempt + 1}/{RETRIES}: {type(error).__name__}, "
                    f"waiting {seconds:g}s"
                )
                self.sleep(seconds)
        raise AssertionError("unreachable")


class MeteredClient(LLMClient):
    """The designer's model as the search calls it. Every call is asked of the job API first
    (design note 103, B103.4) with its size and what the designer's calls used so far, and a
    refused call is never made; every answer's LiteLLM response (`raw`) is kept, whose usage the
    round reports (note 100). Without an admission, calls are made unadmitted, as before."""

    def __init__(
        self,
        inner: LLMClient,
        role: str,
        admission: Admission | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT,
    ) -> None:
        self.inner = inner
        self.model_id = inner.model_id
        self.role = role
        self.admission = admission
        self.max_output = max_output
        self.answers: list[Any] = []

    def chat(
        self,
        messages: list[Message],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] = "auto",
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> ChatResponse:
        if self.admission is not None:
            used = designer_usage(self.role, self.answers)
            prompt = prompt_text((m.content for m in messages), tools)
            limit = max_tokens or self.max_output
            self.admission.admit(admit_request(self.role, prompt, limit, next(iter(used), None)))
        response = self.inner.chat(messages, tools, tool_choice, temperature, max_tokens, **kwargs)
        self.answers.append(response.raw)
        return response


def model_client(endpoint: ModelEndpoint) -> LLMClient:
    """The designer's model on `endpoint`: EnvHarness's LiteLLM client making one attempt, retried
    by `RetryingClient` (design note 103); the libraries' own retries follow the endpoint's
    params, as control sets them (note 069)."""
    params: dict[str, Any] = dict(endpoint.params)
    params.pop("temperature", None)
    inner = LiteLLMClient(
        endpoint.model,
        api_base=endpoint.base_url,
        max_retries=0,
        api_key=endpoint.api_key or "unused",
        **params,
    )
    return TolerantClient(RetryingClient(inner, endpoint.role))


def _traces(
    task: TaskView, rollouts: Rollouts, variant: EnvVariant | None, tag: str
) -> list[Trace]:
    candidate = _candidate(variant)
    return [
        Trace(
            episode_id=f"{task.task_id}-{tag}-{d.seed}",
            iteration_id=tag,
            task_id=task.task_id,
            candidate=candidate,
            candidate_id=tag,
            rollout_idx=index,
            rollout_seed=d.seed,
            steps=[Step(raw_action=Action(name=name)) for name in d.actions],
            success=d.passed,
            final_reward=1.0 if d.passed else 0.0,
            duration_steps=len(d.actions),
            kind="accepted",
            error=("component touched the state" if d.touched else None),
            # Design note 082: the judges' scores as the label EnvHarness shows the designer,
            # their feedback as its description.
            failure_analysis=(
                FailureAnalysis(label=judges_label(d), description=d.feedback)
                if judges_label(d)
                else None
            ),
        )
        for index, d in enumerate(rollouts.digests)
    ]


def _candidate(variant: EnvVariant | None) -> Candidate:
    if variant is None:
        return Candidate()
    return Candidate(
        rules_code=variant.rules,
        in_env_actions=[Action(name=c.name, kwargs=dict(c.arguments)) for c in variant.setup],
    )


def _baseline(rollouts: Rollouts) -> BaselineSnapshot:
    n = len(rollouts.digests)
    passes = sum(1 for d in rollouts.digests if d.passed)
    return BaselineSnapshot(
        n=n,
        n_success=passes,
        sr=passes / n if n else 0.0,
        per_rollout=[
            BaselineRolloutSummary(success=d.passed, steps=len(d.actions)) for d in rollouts.digests
        ],
    )


class EnvHarnessDesigner:
    """Propose, refine and decide with EnvHarness's agent; `role` names its model's calls.
    `admission` is the search's job API, which admits each call (design note 103); `max_output`
    is the endpoint's maximum output, for a call that names none."""

    def __init__(
        self,
        client: LLMClient,
        *,
        policy: str,
        tools: tuple[ToolSpec, ...],
        state_schema: str,
        band: tuple[float, float],
        role: str = DESIGN_ROLE,
        admission: Admission | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT,
    ) -> None:
        self.client = MeteredClient(client, role, admission, max_output)
        self.role = role
        self.agent = LLMHarnessAgent(self.client, system_prompt=SYSTEM)
        self.policy = policy
        self.tools = tools
        self.state_schema = state_schema
        self.band = band

    def _context(
        self, task: TaskView, history: list[Trace], judged: Rollouts | None = None
    ) -> HarnessAgentContext:
        schemas = [
            {"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in self.tools
            if t.side == "agent"
        ]
        baseline = _traces(task, task.baseline, None, "baseline")
        return HarnessAgentContext(
            history_traces=history or baseline,
            tool_schemas=schemas,
            env_state_schema=self.state_schema,
            objective=DifficultyZone(target_band=self.band),
            task_description=(
                f"{task.department} department. The customer opens with: {task.brief!r}\n"
                f"Department policy (what the agent must follow):\n{self.policy[:2000]}"
                + (
                    f"\nWhat the judges said about these rollouts (task completion, work "
                    f"quality):\n{judges_summary(judged)}"
                    if judged is not None and judges_summary(judged)
                    else ""
                )
            ),
            baseline=_baseline(task.baseline),
            baseline_traces=baseline,
        )

    def _variant(self, task: TaskView, candidate: Candidate) -> EnvVariant | str:
        actions = [(a.name, json.dumps(a.kwargs)) for a in candidate.in_env_actions]
        return candidate_variant(
            task.department, task.task_id, candidate.rules_code, actions, self.tools
        )

    def usage(self) -> tuple[Usage, ...]:
        """Every call its model answered so far, on its role (design note 100)."""
        return designer_usage(self.role, self.client.answers)

    def write(self, task: TaskView, parent: Node | None) -> EnvVariant | str:
        history = _traces(task, parent.rollouts, parent.variant, parent.id[:19]) if parent else []
        try:
            candidate = self.agent.propose(self._context(task, history))
        except Exception as error:  # the model's reply is data; a bad one costs the call
            return f"the designer failed: {type(error).__name__}: {str(error)[:200]}"
        return self._variant(task, candidate)

    def revise(self, task: TaskView, parent: Node) -> EnvVariant | str:
        traces = _traces(task, parent.rollouts, parent.variant, parent.id[:19])
        try:
            candidate = self.agent.refine(
                _candidate(parent.variant), traces, self._context(task, traces, parent.rollouts)
            )
        except Exception as error:
            return f"the designer failed: {type(error).__name__}: {str(error)[:200]}"
        return self._variant(task, candidate)

    def decide(self, task: TaskView, node: Node) -> HabitatDecision:
        traces = _traces(task, node.rollouts, node.variant, node.id[:19])
        try:
            result = self.agent.decide(
                _candidate(node.variant), traces, self._context(task, traces, node.rollouts)
            )
        except Exception:
            return "refine"
        match result.decision:
            case Decision.ACCEPT:
                return "accept"
            case Decision.REJECT:
                return "reject"
            case _:
                return "refine"
