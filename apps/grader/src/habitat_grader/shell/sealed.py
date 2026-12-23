"""Sealed evidence for the gate, run by the grader alone (design note 021, ADR promotion-gate).

The grader is the only holder of the sealed token besides the env runtime. It lists the
agent's sealed tasks from its own split lock, runs both arms through the env runtime and
the rollout worker, grades every record itself, keeps the archives in its own directory,
and answers with aggregates only. Repeats, sample and seeds come from its own gate.yaml: the
`sealed` block for gates, the `measure` block for measurements when it is set (note 100).

Design note 103: a request's meter tag rides beside the sealed mark on every model endpoint
the grader hands out for it, so the request's spend can be summed from the trace store, in
the grader's zone, and leave as an aggregate.
"""

import hashlib
import logging
import random
import shutil
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Literal

import httpx
from habitat_core.canonical import canonical_json
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint, ToolSpec, Turn, Value
from habitat_core.episodes import (
    EpisodeArchive,
    EpisodeRecord,
    EpisodeSummary,
    GradeReport,
    archive_digest,
    archive_json,
    recorded_usage,
    transient_record,
    transient_summary,
)
from habitat_core.gate import (
    GatePolicy,
    GatingRun,
    MeteredUsage,
    SealedEvidence,
    SealedPurpose,
    sealed_evidence,
    sealed_seeds,
    sealed_size,
)
from habitat_core.harness import HarnessProfile
from habitat_core.judging import COMPLETION, QUALITY, SealedJudges, judge_view
from habitat_core.meter import parse_tag
from habitat_core.pacing import Pacing
from habitat_core.plugins import Plugin
from habitat_core.prices import episode_cost, priced_usd
from habitat_core.reward import record_handed_off
from habitat_core.splits import split_of
from habitat_core.traces import metered_endpoint, sealed_endpoint
from habitat_core.triage import Process, TriageArms
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.judging import (
    Complete,
    judge_sealed,
    judging_stopped,
    score_of,
    tau_complete,
)
from habitat_grader.shell.pacing import run_paced
from habitat_grader.shell.replay import Witness, grade

log = logging.getLogger("habitat.grader.sealed")

TOKEN_HEADER = "habitat-sealed-token"
EPISODE_TIMEOUT = httpx.Timeout(connect=10, read=3600, write=60, pool=10)
# Design notes 036 and 069: an episode the infrastructure broke (a dropped connection, a
# service that was down, a model that stayed throttled) runs again after these waits; it is
# never graded. Only when it keeps failing does the request fail.
TRANSIENT_DELAYS = (2.0, 8.0, 30.0)
TRANSIENT_STATUS = frozenset({502, 503, 504})


GatingArm = Literal["candidate", "incumbent"]


class SealedError(Exception):
    """Sealed evidence the grader will not or cannot produce."""


class TransientSealedError(SealedError):
    """The infrastructure failed during a sealed episode: retried, never graded."""


class GatewayBudgetSealedError(SealedError):
    """A judge's key is past its gateway budget (design note 103): the episode's judging is
    incomplete, so the request stops, never answering with a mean that leaves it out. Its
    text starts with the cause, `gateway_budget`."""


class AgentSpec(Value):
    id: str
    name: str
    role_card: str
    harness: str
    modules: tuple[str, ...]


class ToolRoute(Value):
    mcp_url: str
    mcp_key: str | None = Field(default=None, repr=False)
    tool_prefix: str = ""


class ArmConfiguration(Value):
    """What one arm runs (design note 040): a context, a harness profile (none: the harness's
    defaults), model endpoints per module (none: the request's shared `models`) and the
    plugins its profile names (note 053)."""

    context: AgentContext
    harness: HarnessProfile | None = None
    models: dict[str, ModelEndpoint] | None = None
    # Design note 053: the plugin artefacts the arm's profile names, passed to the rollout
    # unchanged; the rollout checks they are exactly the profile's.
    plugins: tuple[Plugin, ...] = ()


class SealedRequest(Value):
    """What control sends. No repeats, sample or seeds: those are the grader's own.

    Since Phase 5 a configuration per arm (`arms`); a request from before names only the two
    contexts, and both arms then run the harness's defaults (B040.7)."""

    purpose: Literal["gate", "measure"] = "gate"
    agent: AgentSpec
    candidate: AgentContext | None = None
    incumbent: AgentContext | None = None
    arms: dict[GatingArm, ArmConfiguration] | None = None
    models: dict[str, ModelEndpoint]
    customers: dict[str, ModelEndpoint | None]
    tools: dict[str, ToolRoute]
    env_url: str
    rollout_url: str
    # Design note 044: with both arms' triage models, the answer also carries sealed triage.
    triage: TriageArms | None = None
    # Design note 079: how to reach the judges; the rubrics are the grader's own.
    judges: SealedJudges | None = None
    # Design note 069: how many sealed episodes may run at once; none runs one at a time.
    pacing: Pacing | None = None
    # Design note 071: the models profile the arms run on, to price the archives' tokens.
    profile: str | None = None
    # Design note 103: the meter tag control gives the request (`<account>/measure/-`), added
    # to every endpoint handed out for it; none (a request from before): nothing is tagged
    # or metered.
    meter: str | None = None

    @field_validator("meter")
    @classmethod
    def _meter_tag(cls, meter: str | None) -> str | None:
        if meter is not None and parse_tag(meter) is None:
            raise ValueError(f"{meter!r} is not a meter tag (<account>/<work>/<episode>)")
        return meter

    @model_validator(mode="after")
    def _two_arms(self) -> "SealedRequest":
        if self.arms is not None:
            if set(self.arms) != {"candidate", "incumbent"}:
                raise ValueError("arms names exactly a candidate and an incumbent")
        elif self.candidate is None or self.incumbent is None:
            raise ValueError("a sealed request names its arms, or both contexts")
        return self

    def configurations(self) -> dict[GatingArm, ArmConfiguration]:
        if self.arms is not None:
            return {"candidate": self.arms["candidate"], "incumbent": self.arms["incumbent"]}
        assert self.candidate is not None
        assert self.incumbent is not None
        return {
            "candidate": ArmConfiguration(context=self.candidate),
            "incumbent": ArmConfiguration(context=self.incumbent),
        }


class _Opened(BaseModel):
    """The env runtime's answer to opening a session; fields the grader does not use are ignored."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    session_id: str
    policy: str
    tools: tuple[ToolSpec, ...]
    transcript: tuple[Turn, ...]
    ended: bool
    processes: tuple[Process, ...] = ()


def sealed_tasks(context: GraderContext, department: str) -> tuple[str, ...]:
    lock = context.split_lock
    found = context.departments.get(department)
    if lock is None or found is None:
        raise SealedError(f"no sealed set for {department!r}: no split lock or no such department")
    return tuple(
        sorted(
            t.id
            for t in found.environment.catalogue()
            if split_of(lock, department, t.id) == "test"
        )
    )


def played_policy(context: GraderContext, purpose: SealedPurpose) -> GatePolicy:
    """The grader's gate policy with the `sealed` block a request of `purpose` plays: the
    `measure` block's size for a measurement when it is set (design note 100)."""
    policy = context.gate_policy
    return policy.model_copy(update={"sealed": sealed_size(policy, purpose)})


def sample(
    context: GraderContext, department: str, tasks: tuple[str, ...], size: int | None
) -> tuple[str, ...]:
    """A seeded, fixed sample of `size` per department: the gate's for development profiles
    (note 021), a measurement's from the `measure` block (note 100); none keeps every task."""
    if size is None or size >= len(tasks):
        return tasks
    seed = context.split_policy.seed if context.split_policy else 0
    return tuple(sorted(random.Random(f"{seed}:{department}:gate-sample").sample(tasks, size)))


def _check(response: httpx.Response, what: str) -> httpx.Response:
    if response.status_code in TRANSIENT_STATUS:
        raise TransientSealedError(f"{what} failed ({response.status_code}); a service is down")
    if response.status_code >= 400:
        raise SealedError(f"{what} failed ({response.status_code}): {response.text[:300]}")
    return response


class _Archives:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def write(self, archive: EpisodeArchive) -> str:
        digest = archive_digest(archive)
        self.directory.mkdir(parents=True, exist_ok=True)
        name = digest.removeprefix("sha256:") + ".json"
        (self.directory / name).write_text(archive_json(archive), encoding="utf-8")
        return digest


def _episode(
    client: httpx.Client,
    request: SealedRequest,
    token: str,
    department: str,
    task_id: str,
    seed: int,
    arm: ArmConfiguration,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[EpisodeRecord, EpisodeSummary, float, str]:
    """One sealed episode, its wall-clock seconds from opening to closing (note 071) and the
    policy its session opened with, which the judges read (note 079)."""
    started = clock()
    customer = customers_of(request).get(department)
    opened = _Opened.model_validate(
        _check(
            client.post(
                f"{request.env_url}/sessions",
                headers={TOKEN_HEADER: token},
                json={
                    "department": department,
                    "task_id": task_id,
                    "seed": seed,
                    "counterpart": "simulator",
                    "customer_model": customer.model_dump(mode="json") if customer else None,
                    # Design note 041: the arm's retrieval variant, where its profile has one.
                    "retrieval": arm.harness.settings.retrieval if arm.harness else None,
                    # Design note 076: through the gateway, the session is the agent's alone.
                    "agent": request.agent.id if governed_tools(request, department) else None,
                },
            ),
            "opening a sealed session",
        ).json()
    )
    route = request.tools[department]
    body = {
        "session_id": opened.session_id,
        "env_url": request.env_url,
        **route.model_dump(mode="json"),
        "agent": {
            **request.agent.model_dump(mode="json"),
            "context": arm.context.model_dump(mode="json"),
            "profile": arm.harness.model_dump(mode="json") if arm.harness else None,
            **(
                {"plugins": [p.model_dump(mode="json") for p in arm.plugins]} if arm.plugins else {}
            ),
        },
        "opening": {
            # Design note 107 §3: the department scopes what the context delivers.
            "department": department,
            "policy": opened.policy,
            "tools": [t.model_dump(mode="json") for t in opened.tools],
            "transcript": [t.model_dump(mode="json") for t in opened.transcript],
            "ended": opened.ended,
            "processes": [p.model_dump(mode="json") for p in opened.processes],
        },
        "models": {m: e.model_dump(mode="json") for m, e in models_of(request, arm).items()},
        # Design note 095: the rollout marks every request to the tools, so the gateway's
        # tool spans carry the sealed mark the collector keeps out of advisory platforms.
        "sealed": True,
    }
    summary = EpisodeSummary.model_validate(
        _check(
            client.post(f"{request.rollout_url}/episodes", json=body, timeout=EPISODE_TIMEOUT),
            "the rollout",
        ).json()
    )
    record = EpisodeRecord.model_validate(
        _check(
            client.post(
                f"{request.env_url}/sessions/{opened.session_id}/close",
                json={"reason": summary.termination or "agent_closed"},
            ),
            "closing a sealed session",
        ).json()
    )
    return record, summary, max(0.0, clock() - started), opened.policy


def governed_tools(request: SealedRequest, department: str) -> bool:
    """The department's tools go through the gateway, with the agent's tool key."""
    return request.tools[department].mcp_key is not None


def handed_out(request: SealedRequest, endpoint: ModelEndpoint) -> ModelEndpoint:
    """An endpoint the grader hands out for a sealed request: the sealed mark (note 067) and
    the request's meter tag beside it, when it names one (note 103)."""
    marked = sealed_endpoint(endpoint)
    return metered_endpoint(marked, request.meter) if request.meter is not None else marked


def models_of(request: SealedRequest, arm: ArmConfiguration) -> dict[str, ModelEndpoint]:
    """The arm's model endpoints, as the grader hands them out."""
    chosen = arm.models if arm.models is not None else request.models
    return {module: handed_out(request, found) for module, found in chosen.items()}


def customers_of(request: SealedRequest) -> dict[str, ModelEndpoint | None]:
    """The customer simulator's endpoint per department, as the grader hands it out."""
    return {
        department: handed_out(request, found) if found is not None else None
        for department, found in request.customers.items()
    }


def triage_arms_of(request: SealedRequest) -> TriageArms | None:
    """Sealed triage's arms, their models as the grader hands them out."""
    if request.triage is None:
        return None
    return TriageArms(
        candidate=request.triage.candidate.model_copy(
            update={"model": handed_out(request, request.triage.candidate.model)}
        ),
        incumbent=request.triage.incumbent.model_copy(
            update={"model": handed_out(request, request.triage.incumbent.model)}
        ),
    )


def judges_of(request: SealedRequest) -> SealedJudges | None:
    """The request's judge endpoints, as the grader hands them out (note 103: a sealed
    episode's judge calls carry the request's tag)."""
    if request.judges is None:
        return None
    endpoints = {name: handed_out(request, e) for name, e in request.judges.endpoints.items()}
    return request.judges.model_copy(update={"endpoints": endpoints})


class Planned(Value):
    """One sealed episode in the request's plan, before it runs."""

    department: str
    task_id: str
    seed: int
    arm: GatingArm


def _endpoint_key(endpoint: ModelEndpoint | None) -> object:
    """What an endpoint changes about an episode: never its URL or its key."""
    if endpoint is None:
        return None
    return {"role": endpoint.role, "model": endpoint.model, "params": endpoint.params}


def request_digest(request: SealedRequest, plan: tuple[Planned, ...]) -> str:
    """Names a request's evidence: what it runs, never where or with which keys (note 069)."""
    arms = request.configurations()
    body = {
        "purpose": request.purpose,
        "agent": request.agent.model_dump(mode="json"),
        "arms": {
            name: {
                "context": arm.context.model_dump(mode="json"),
                "harness": arm.harness.model_dump(mode="json") if arm.harness else None,
                "models": {m: _endpoint_key(e) for m, e in sorted((arm.models or {}).items())},
                "plugins": [p.model_dump(mode="json") for p in arm.plugins],
            }
            for name, arm in sorted(arms.items())
        },
        "models": {m: _endpoint_key(e) for m, e in sorted(request.models.items())},
        "customers": {d: _endpoint_key(e) for d, e in sorted(request.customers.items())},
        "prefixes": {d: route.tool_prefix for d, route in sorted(request.tools.items())},
        "plan": [p.model_dump(mode="json") for p in plan],
    }
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


class _Ledger:
    """The finished episodes of one request, by their place in the plan, kept until the
    request is answered (note 069). Each entry is the gate's view of the run only."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._lock = threading.Lock()

    def read(self) -> dict[int, GatingRun]:
        if not self.directory.is_dir():
            return {}
        return {
            int(path.stem): GatingRun.model_validate_json(path.read_text(encoding="utf-8"))
            for path in self.directory.glob("*.json")
        }

    def put(self, index: int, run: GatingRun) -> None:
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            temporary = self.directory / f".{index}.tmp"
            temporary.write_text(run.model_dump_json(), encoding="utf-8")
            temporary.replace(self.directory / f"{index}.json")

    def consume(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


_GRADING = threading.Lock()


def run_sealed(
    context: GraderContext,
    request: SealedRequest,
    *,
    token: str | None,
    sealed_dir: Path,
    http: Callable[[], httpx.Client],
    witness: Witness | None = None,
    clock: Callable[[], float] = time.monotonic,
    complete: Complete = tau_complete,
    grader: Callable[[EpisodeRecord], GradeReport] | None = None,
) -> SealedEvidence:
    """Both arms on the sealed tasks; aggregates per arm only (B021.8, B059.4): cost per
    resolved task, the costliest episode, closure and rework, never a task id or a per-task
    handoff. Seconds are the grader's own wall-clock around each episode. `witness`: the
    trace store's check of governed episodes' logs (note 077); sealed spans never leave the
    grader's zone. `grader` grades in worker processes when given (note 069), except a
    governed episode, which is graded here against the gateway's spans."""
    if token is None:
        raise SealedError("the grader holds no sealed token")
    unknown = sorted(set(request.tools) - set(context.departments))
    if unknown:
        raise SealedError(f"unknown departments: {', '.join(unknown)}")
    # Design note 100: a measurement plays the `measure` block's size when it is set, on seeds
    # after the gate's (note 025); a gate plays the `sealed` block's.
    policy = played_policy(context, request.purpose)
    size = policy.sealed
    seeds = sealed_seeds(context.gate_policy, request.purpose)
    arms: Mapping[GatingArm, ArmConfiguration] = request.configurations()
    archives = _Archives(sealed_dir)
    judges = judges_of(request)
    scope = {d: sealed_tasks(context, d) for d in sorted(request.tools)}
    chosen = {d: sample(context, d, tasks, size.sample) for d, tasks in scope.items()}
    sampled = size.sample if any(chosen[d] != scope[d] for d in scope) else None
    plan = tuple(
        Planned(department=department, task_id=task_id, seed=seed, arm=arm)
        for department, tasks in chosen.items()
        for task_id in tasks
        for seed in seeds
        for arm in arms
    )
    ledger = _Ledger(sealed_dir / "requests" / request_digest(request, plan))
    done = ledger.read()
    for department, tasks in chosen.items():
        log.info("sealed %s: %s tasks, seeds %s", department, len(tasks), list(seeds))
    if done:
        log.info("sealed: %s of %s episodes already ran for this request", len(done), len(plan))

    def attempt(item: Planned) -> tuple[EpisodeRecord, EpisodeSummary, float, str]:
        for delay in (*TRANSIENT_DELAYS, None):
            try:
                with http() as client:
                    found = _episode(
                        client, request, token, item.department, item.task_id, item.seed,
                        arms[item.arm], clock,
                    )  # fmt: skip
                if not (transient_summary(found[1]) or transient_record(found[0])):
                    return found
                reason = found[1].error or found[0].termination
            except (TransientSealedError, httpx.TransportError) as error:
                reason = str(error)
            if delay is None:
                raise SealedError(f"a sealed episode kept failing transiently: {reason}")
            log.warning("sealed episode failed transiently (%s); again in %s s", reason, delay)
            time.sleep(delay)
        raise AssertionError("unreachable")

    def one(index: int) -> tuple[GatingRun, int, int]:
        item = plan[index]
        configuration = arms[item.arm]
        record, summary, seconds, opened_policy = attempt(item)
        governed = witness is not None and governed_tools(request, item.department)
        if grader is not None and not governed:
            report = grader(record)
        else:
            with _GRADING:
                report = grade(context, record, witness=witness if governed else None)
        archive = EpisodeArchive(
            episode_id=uuid.uuid4().hex,
            agent=request.agent.id,
            governed=all(e.governed for e in models_of(request, configuration).values()),
            record=record,
            grade=report,
            summary=summary,
            seconds=round(seconds, 3),
            cost_usd=(
                episode_cost(context.workspace, request.profile, summary.usage)
                if request.profile
                else None
            ),
        )
        archives.write(archive)
        # Design note 079: judged here, in the grader's zone; only means leave.
        scores = (
            judge_sealed(
                context.judges, judges, judge_view(archive, opened_policy, "test"), complete
            )
            if context.judges is not None and judges is not None
            else {}
        )
        stopped = judging_stopped(scores)
        if stopped is not None:
            # Design note 103: the episode's judging is incomplete; the run stops for it.
            raise GatewayBudgetSealedError(stopped)
        run = GatingRun(
            department=item.department,
            task_id=item.task_id,
            arm=item.arm,
            outcome=report.outcome,
            handed_off=record_handed_off(record, context.reward),
            tokens=sum(u.input_tokens + u.output_tokens for u in summary.usage),
            input_tokens=sum(u.input_tokens for u in summary.usage),
            cached_input_tokens=sum(u.cached_input_tokens for u in summary.usage),
            output_tokens=sum(u.output_tokens for u in summary.usage),
            seconds=seconds,
            handoff_warranted=report.handoff_warranted,
            termination=record.termination,
            completion=score_of(scores, COMPLETION),
            quality=score_of(scores, QUALITY),
            # Design note 100: every model the episode used, the agent's and the customer
            # simulator's, priced with the request's profile; only the arm's sum leaves.
            spend_usd=(
                priced_usd(context.workspace, request.profile, recorded_usage(summary, record))
                if request.profile
                else None
            ),
        )
        ledger.put(index, run)
        calls = sum(u.calls for u in summary.usage)
        throttled = sum(u.throttled or 0 for u in summary.usage)
        return run, calls, throttled

    missing = [i for i in range(len(plan)) if i not in done]
    ran = run_paced(missing, one, request.pacing)
    runs = [done[i] if i in done else ran[i] for i in range(len(plan))]
    evidence = sealed_evidence(runs, policy, sampled)
    ledger.consume()
    return evidence


# The request's tagged model calls, summed per role from the trace store (note 103).
Meter = Callable[[str], tuple[MeteredUsage, ...]]


def metered_evidence(
    evidence: SealedEvidence, request: SealedRequest, meter: Meter | None
) -> SealedEvidence:
    """The evidence with the request's metered usage, read after its last episode (design
    note 103); unchanged when the request names no tag or the grader has no trace store."""
    if request.meter is None or meter is None:
        return evidence
    return evidence.model_copy(update={"metered": meter(request.meter)})
