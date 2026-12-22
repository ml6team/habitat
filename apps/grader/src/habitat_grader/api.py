"""HTTP surface of the grader (design note 014).

Importing this module must not import tau2: packs load when a workspace is loaded.
"""

import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Query
from habitat_core.alarms import CanaryUse
from habitat_core.domain import Check
from habitat_core.episodes import EpisodeRecord, GradeReport
from habitat_core.gate import SealedEvidence, sealed_evidence
from habitat_core.learning import VariantVerdict
from habitat_core.screen import ActionJudgeRequest, Judged
from habitat_core.splits import split_of
from habitat_core.survey import SurveyRequest, SurveyResult
from habitat_core.triage import SealedTriageRequest, TriageCheck, TriageVerdict
from pydantic import BaseModel, ConfigDict

from habitat_grader import __version__
from habitat_grader.core.baselines import baseline_calls
from habitat_grader.shell.actions import SealedTaskError, judge_action
from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.grading import Grade, GradingPool, workers_from
from habitat_grader.shell.judging import Complete, tau_complete
from habitat_grader.shell.logs import quieten_tau
from habitat_grader.shell.replay import RefusedError, grade, scripted_record
from habitat_grader.shell.sealed import (
    SealedError,
    SealedRequest,
    customers_of,
    metered_evidence,
    played_policy,
    run_sealed,
    triage_arms_of,
)
from habitat_grader.shell.survey import run_survey
from habitat_grader.shell.traces import TraceStore, trace_store_from
from habitat_grader.shell.triage import (
    TriageError,
    check_triage,
    run_sealed_triage,
    sealed_triage_runs,
)
from habitat_grader.shell.variants import (
    HttpSeat,
    VariantCheckRequest,
    VariantError,
    check_variant,
)

NAME = "habitat-grader"


class Health(BaseModel):
    name: str
    version: str


class BaselineResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    baseline: str
    outcome: str
    checks: tuple[Check, ...]


class CanaryUses(BaseModel):
    """The key canary's uses the gateway logged (design note 078): never a key or a payload."""

    model_config = ConfigDict(frozen=True)

    uses: tuple[CanaryUse, ...]


class TaskBaselines(BaseModel):
    model_config = ConfigDict(frozen=True)

    department: str
    task_id: str
    results: tuple[BaselineResult, ...]


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(600, connect=10))


def create_app(
    context: GraderContext | None = None,
    *,
    sealed_token: str | None = None,
    sealed_dir: Path | None = None,
    http: Callable[[], httpx.Client] = _client,
    traces: TraceStore | None = None,
    clock: Callable[[], float] = time.monotonic,
    complete: Complete = tau_complete,
    grader: Grade | None = None,
) -> FastAPI:
    """`traces`: the trace store in the grader's zone; with it, governed episodes are graded
    against the gateway's spans too (note 077), the canary's uses are served (note 078) and a
    sealed request's tagged calls are summed on its evidence (note 103).
    `complete` calls a judge model for sealed judging (design note 079); tests replace it.
    `grader` grades records elsewhere (worker processes, note 069), except an episode with a
    witness, which is graded here."""
    app = FastAPI(title=NAME, version=__version__)

    @app.get("/healthz")
    def healthz() -> Health:  # pyright: ignore[reportUnusedFunction]
        return Health(name=NAME, version=__version__)

    if context is None:
        return app

    @app.post("/grade")
    def grade_episode(  # pyright: ignore[reportUnusedFunction]
        record: EpisodeRecord, governed: bool = Query(default=False)
    ) -> GradeReport:
        """`governed`: the episode's tools went through the gateway, so its spans witness the
        log (note 077); without a trace store the log alone is witness 1."""
        witness = traces.witness if governed and traces is not None else None
        try:
            if witness is None and grader is not None:
                return grader(record)
            return grade(context, record, witness=witness)
        except RefusedError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @app.get("/alarms/canary")
    def canary_alarms() -> CanaryUses:  # pyright: ignore[reportUnusedFunction]
        """The key canary's uses in the gateway's access log (note 078)."""
        if traces is None:
            raise HTTPException(status_code=503, detail="the grader has no trace store")
        return CanaryUses(uses=traces.canary_uses())

    @app.get("/baselines/task")
    def task_baselines(  # pyright: ignore[reportUnusedFunction]
        department: str = Query(), task_id: str = Query()
    ) -> TaskBaselines:
        known = context.departments.get(department)
        if known is None or task_id not in {t.id for t in known.environment.catalogue()}:
            raise HTTPException(status_code=404, detail="unknown department or task")
        lock = context.split_lock
        if lock is not None and split_of(lock, department, task_id) == "test":
            raise HTTPException(status_code=403, detail="sealed tasks report only through the gate")
        specs = context.baselines.baselines if context.baselines else {}
        env = known.environment
        results = tuple(
            BaselineResult(baseline=name, outcome=report.outcome, checks=report.verdict.checks)
            if report.verdict
            else BaselineResult(baseline=name, outcome=report.outcome, checks=())
            for name, report in (
                (
                    name,
                    grade(
                        context,
                        scripted_record(
                            env, department, task_id, baseline_calls(spec, env.tools(task_id))
                        ),
                    ),
                )
                for name, spec in sorted(specs.items())
            )
        )
        return TaskBaselines(department=department, task_id=task_id, results=results)

    @app.post("/gate/sealed")
    def gate_sealed(request: SealedRequest) -> SealedEvidence:  # pyright: ignore[reportUnusedFunction]
        """Sealed evidence for the gate, in aggregates only (design note 021). A judge's spent
        gateway budget answers 409 with a detail that starts with `gateway_budget` (note 103)."""
        if sealed_token is None:
            raise HTTPException(status_code=503, detail="the grader holds no sealed token")
        try:
            evidence = run_sealed(
                context,
                request,
                token=sealed_token,
                sealed_dir=sealed_dir or context.root / ".sealed",
                http=http,
                witness=traces.witness if traces is not None else None,
                clock=clock,
                complete=complete,
                grader=grader,
            )
            arms = triage_arms_of(request)
            if arms is not None:
                runs, sampled = sealed_triage_runs(
                    context, agent=request.agent.id, departments=tuple(sorted(request.tools)),
                    arms=arms, customers=customers_of(request), env_url=request.env_url,
                    rollout_url=request.rollout_url, purpose=request.purpose, token=sealed_token,
                    http=http,
                )  # fmt: skip
                triage = sealed_evidence(runs, played_policy(context, request.purpose), sampled)
                evidence = evidence.model_copy(update={"triage": triage.pooled})
        except SealedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        # Design note 103: summed after the request's last episode, sealed triage's included.
        return metered_evidence(evidence, request, traces.metered if traces is not None else None)

    @app.post("/gate/sealed/triage")
    def gate_sealed_triage(request: SealedTriageRequest) -> SealedEvidence:  # pyright: ignore[reportUnusedFunction]
        """Sealed triage for the model gate, in aggregates only (design note 044)."""
        if sealed_token is None:
            raise HTTPException(status_code=503, detail="the grader holds no sealed token")
        try:
            return run_sealed_triage(context, request, token=sealed_token, http=http)
        except SealedError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/triage/check")
    def triage_check(check: TriageCheck) -> TriageVerdict:  # pyright: ignore[reportUnusedFunction]
        """Correct or not, on train and validation tasks only (design note 044)."""
        try:
            return check_triage(context, check)
        except TriageError as error:
            raise HTTPException(status_code=error.status, detail=str(error)) from error

    @app.post("/actions/judge")
    def actions_judge(request: ActionJudgeRequest) -> Judged:  # pyright: ignore[reportUnusedFunction]
        """One proposed action's class against the task's expected actions, for the replay
        screen (design note 141 §2); open tasks only."""
        try:
            return judge_action(context, request)
        except RefusedError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except SealedTaskError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error

    @app.post("/survey")
    def survey(request: SurveyRequest) -> SurveyResult:  # pyright: ignore[reportUnusedFunction]
        """The customer's survey of one graded open visit, after `/grade` (design note 175,
        A6): the scores and reasons, or why there are none. Never a verdict."""
        try:
            return run_survey(context, request, complete)
        except RefusedError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except SealedTaskError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error

    @app.post("/variants/check")
    def variants_check(request: VariantCheckRequest) -> VariantVerdict:  # pyright: ignore[reportUnusedFunction]
        """Is a variant solvable? Gold played through it; a verdict only (note 027)."""
        try:
            return check_variant(context, request.variant, HttpSeat(request.env_url, http))
        except (VariantError, RefusedError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    return app


def sealed_token_from(environ: Mapping[str, str]) -> str | None:
    """The sealed-session token: from `HABITAT_SEALED_TOKEN_FILE` (a compose secret, note
    038) or `HABITAT_SEALED_TOKEN` (`habitat up`)."""
    path = environ.get("HABITAT_SEALED_TOKEN_FILE")
    if path:
        return Path(path).read_text(encoding="utf-8").strip() or None
    return environ.get("HABITAT_SEALED_TOKEN")


def create_app_from_environ() -> FastAPI:
    """For `uvicorn --factory`: the workspace comes from HABITAT_WORKSPACE."""
    quieten_tau(os.environ)
    workspace = os.environ.get("HABITAT_WORKSPACE")
    if not workspace:
        return create_app()  # no workspace mounted: the health check only
    context = load_context(Path(workspace).resolve())
    if isinstance(context, tuple):
        raise RuntimeError("; ".join(p.render() for p in context))
    sealed_dir = os.environ.get("HABITAT_SEALED_DIR")
    # Design note 069: HABITAT_GRADER_WORKERS processes grade in parallel; unset, none.
    workers = workers_from(os.environ)
    pool = GradingPool(Path(workspace).resolve(), workers) if workers else None
    return create_app(
        context,
        sealed_token=sealed_token_from(os.environ),
        sealed_dir=Path(sealed_dir) if sealed_dir else None,
        traces=trace_store_from(os.environ),
        grader=pool.grade if pool is not None else None,
    )
