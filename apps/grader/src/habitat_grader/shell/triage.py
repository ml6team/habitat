"""Triage verified by the grader (design note 044).

The grader labels a task with its pack's `process_of(gold)`: it is the only holder of gold,
so it is the only place a process is ever computed. On train and validation tasks it answers
correct or not; on sealed tasks it never answers per task, and runs sealed triage for the
gate in aggregates, on openings it opens once with the gate's token.
"""

import logging
from collections.abc import Callable, Mapping
from typing import Literal

import httpx
from habitat_core.domain import ModelEndpoint, ToolSpec, Turn
from habitat_core.gate import GatingRun, SealedEvidence, sealed_evidence, sealed_seeds, triage_run
from habitat_core.splits import split_of
from habitat_core.traces import sealed_endpoint
from habitat_core.triage import (
    Process,
    SealedTriageRequest,
    TriageArm,
    TriageArms,
    TriageCheck,
    TriageReply,
    TriageVerdict,
)
from habitat_sdk.protocols import Processes
from pydantic import BaseModel, ConfigDict

from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.sealed import (
    TOKEN_HEADER,
    SealedError,
    played_policy,
    sample,
    sealed_tasks,
)

log = logging.getLogger("habitat.grader.triage")

Arm = Literal["candidate", "incumbent"]


class TriageError(Exception):
    """A check the grader refuses, with the HTTP status that says why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class _Opened(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    session_id: str
    tools: tuple[ToolSpec, ...] = ()
    transcript: tuple[Turn, ...]
    ended: bool = False
    processes: tuple[Process, ...] = ()


def _labeller(context: GraderContext, department: str) -> Processes:
    found = context.departments.get(department)
    if found is None:
        raise TriageError(404, f"no department {department!r}")
    if not isinstance(found.environment, Processes):
        raise TriageError(422, f"the department {department!r} declares no processes")
    return found.environment


def task_process(context: GraderContext, department: str, task_id: str) -> str:
    """The task's process from its gold. Callers decide what may leave the grader."""
    labeller = _labeller(context, department)
    suite = context.departments[department].suite
    return labeller.process_of(suite.gold(task_id))


def check_triage(context: GraderContext, check: TriageCheck) -> TriageVerdict:
    """Correct or not, for open tasks only (B044.1 to B044.3). The process never leaves."""
    found = context.departments.get(check.department)
    if found is None or check.task_id not in {t.id for t in found.environment.catalogue()}:
        raise TriageError(404, "unknown department or task")
    lock = context.split_lock
    if lock is not None and split_of(lock, check.department, check.task_id) == "test":
        raise TriageError(403, "sealed triage is reported only through the gate, in aggregates")
    return TriageVerdict(
        correct=task_process(context, check.department, check.task_id) == check.label
    )


def _check(response: httpx.Response, what: str) -> httpx.Response:
    if response.status_code >= 400:
        raise SealedError(f"{what} failed ({response.status_code}): {response.text[:300]}")
    return response


def _open(
    client: httpx.Client,
    env_url: str,
    token: str,
    department: str,
    task_id: str,
    seed: int,
    customer: ModelEndpoint | None,
) -> _Opened:
    """A sealed opening: the session opened with the token, the customer's first words
    taken, and the session closed again without a grade (B044.10)."""
    opened = _Opened.model_validate(
        _check(
            client.post(
                f"{env_url}/sessions",
                headers={TOKEN_HEADER: token},
                json={
                    "department": department,
                    "task_id": task_id,
                    "seed": seed,
                    "counterpart": "simulator",
                    # Design note 067: the sealed opening's customer carries the sealed mark.
                    "customer_model": (
                        sealed_endpoint(customer).model_dump(mode="json") if customer else None
                    ),
                },
            ),
            "opening a sealed session",
        ).json()
    )
    _check(
        client.post(
            f"{env_url}/sessions/{opened.session_id}/close", json={"reason": "agent_closed"}
        ),
        "closing a sealed session",
    )
    return opened


def _triage(
    client: httpx.Client,
    rollout_url: str,
    agent: str,
    arm: TriageArm,
    opened: _Opened,
) -> str | None:
    body = {
        "agent": agent,
        "instructions": arm.instructions,
        "processes": [p.model_dump(mode="json") for p in opened.processes],
        "opening": [t.model_dump(mode="json") for t in opened.transcript],
        "model": sealed_endpoint(arm.model).model_dump(mode="json"),
    }
    response = _check(client.post(f"{rollout_url}/triage", json=body), "triage")
    return TriageReply.model_validate(response.json()).label


def sealed_triage_runs(
    context: GraderContext,
    *,
    agent: str,
    departments: tuple[str, ...],
    arms: TriageArms,
    customers: Mapping[str, ModelEndpoint | None],
    env_url: str,
    rollout_url: str,
    purpose: Literal["gate", "measure"],
    token: str,
    http: Callable[[], httpx.Client],
) -> tuple[tuple[GatingRun, ...], int | None]:
    """Both arms on every sealed opening in scope; a run passes when its label is the
    task's process. The grader's own repeats, seeds and sample apply (note 021)."""
    unknown = sorted(set(departments) - set(context.departments))
    if unknown:
        raise SealedError(f"unknown departments: {', '.join(unknown)}")
    for department in departments:
        try:
            _labeller(context, department)
        except TriageError as error:
            raise SealedError(str(error)) from error
    # Design note 100: a measurement plays the `measure` block's size, as `run_sealed` does.
    size = played_policy(context, purpose).sealed
    seeds = sealed_seeds(context.gate_policy, purpose)
    scope = {d: sealed_tasks(context, d) for d in sorted(departments)}
    chosen = {d: sample(context, d, tasks, size.sample) for d, tasks in scope.items()}
    sampled = size.sample if any(chosen[d] != scope[d] for d in scope) else None
    by_arm: Mapping[Arm, TriageArm] = {"candidate": arms.candidate, "incumbent": arms.incumbent}
    runs: list[GatingRun] = []
    with http() as client:
        for department, tasks in chosen.items():
            log.info("sealed triage %s: %s tasks, seeds %s", department, len(tasks), list(seeds))
            for task_id in tasks:
                process = task_process(context, department, task_id)
                for seed in seeds:
                    opened = _open(
                        client, env_url, token, department, task_id, seed, customers.get(department)
                    )
                    for arm, chosen_arm in by_arm.items():
                        label = _triage(client, rollout_url, agent, chosen_arm, opened)
                        runs.append(triage_run(department, task_id, arm, label == process))
    return tuple(runs), sampled


def run_sealed_triage(
    context: GraderContext,
    request: SealedTriageRequest,
    *,
    token: str | None,
    http: Callable[[], httpx.Client],
) -> SealedEvidence:
    if token is None:
        raise SealedError("the grader holds no sealed token")
    runs, sampled = sealed_triage_runs(
        context,
        agent=request.agent,
        departments=request.departments,
        arms=request.arms,
        customers=request.customers,
        env_url=request.env_url,
        rollout_url=request.rollout_url,
        purpose=request.purpose,
        token=token,
        http=http,
    )
    return sealed_evidence(runs, played_policy(context, request.purpose), sampled)
