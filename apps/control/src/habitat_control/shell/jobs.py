"""The job API learners submit episodes to (design notes 023 and 027).

Served by the control process for one round, on 127.0.0.1 with an ephemeral port and a
bearer token made for the round. Every job is an ordinary episode: sealed tasks are
refused before a session opens, and the episode is recorded in the run with its context
and, on a train task, the variant it ran on. Solvability checks go to the grader, which
answers with a verdict only.

Design note 102: the job API keeps the round's allowance, counting its graded episodes in
its ledger, and answers each request with one of five outcomes, two of them evidence: an
invalid candidate (422) and a graded episode (200); a failure of the infrastructure, retried
and then answered 503; a stop (409, with the cause); a defect (500).

Design note 103: with the run's meter in the settings, an episode is admitted before its
session opens and a learner's or the designer's model call before it is made
(`/jobs/admit`); a refusal is a stop (409, `meter`), and so is a call that met a key past its
gateway budget (409, `gateway_budget`).
"""

import dataclasses
import hmac
import socket
import threading
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

import httpx
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from habitat_core.context import AgentContext
from habitat_core.domain import ToolSpec
from habitat_core.envelope import harness_envelope_problems
from habitat_core.environment import EnvVariant, variant_id
from habitat_core.environment_view import scored_variants
from habitat_core.episodes import Usage
from habitat_core.events import Layer
from habitat_core.harness import HarnessProfile
from habitat_core.judging import COMPLETION, QUALITY, closed, review_notes
from habitat_core.learning import (
    AdmitRequest,
    Admitted,
    EpisodeMeasures,
    JobRefused,
    JobRequest,
    JobResult,
    LadderRequest,
    LadderResult,
    LearnTask,
    PluginTestRequest,
    PluginTestResult,
    TaskList,
    VariantCheck,
    VariantVerdict,
)
from habitat_core.playbook import learner_change_problems
from habitat_core.registry import active_artefact, registry
from habitat_core.reward import RewardPolicy, record_handed_off, training_reward
from habitat_core.splits import split_of
from habitat_core.workshop import Bundle
from habitat_core.workspace import AgentManifest

from habitat_control.core.environment import CheckEntry, JobEntry
from habitat_control.core.registry import profile_fit_problems
from habitat_control.core.round_record import RecordedJob
from habitat_control.shell.artefacts import get_profile
from habitat_control.shell.gate import agent_tasks, envelope_policy
from habitat_control.shell.ladder import LadderRunner, RunnerLadder, climb, round_evidence
from habitat_control.shell.offers import offers_for
from habitat_control.shell.plugins import (
    PluginRefusedError,
    SuiteRunner,
    plugin_standings,
    run_plugin_suite,
    runner_for,
    runner_url,
)
from habitat_control.shell.retry import DELAYS
from habitat_control.shell.round_record import RoundRecord
from habitat_control.shell.runner import (
    BudgetSpentError,
    CandidateRefusedError,
    EpisodeError,
    Finished,
    MeterRefusedError,
    Settings,
    TransientError,
    archive_store,
    artefact_store,
    ensure_run,
    meter_price,
    prepare,
    run_episode,
    split_lock,
    store_variant,
)
from habitat_control.shell.services import Registry


@dataclass(frozen=True, slots=True)
class Job:
    """One job as the round records it: which artefact was evaluated on which task, and how
    it scored. `artefact` is the profile when the job named one, else the context (note 040)."""

    context: str
    department: str
    task_id: str
    split: str
    proxy: float
    verified: float
    layer: Layer = "context"
    artefact: str = ""
    tokens: int = 0
    # Design note 082: the scorecard's measures, the judges' scores (`judged`: a host was
    # set), and the variant the episode ran on (V6).
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    seconds: float | None = None
    closed: bool = True
    handed_off: bool = False
    handoff_warranted: bool | None = None
    completion: float | None = None
    quality: float | None = None
    judged: bool = False
    environment: str | None = None


@dataclass(frozen=True)
class LadderSetup:
    """What a code round's ladder needs (note 109 §6): the tools the agent's departments offer,
    the plugins a person approved (proposals may not change them), and the sandbox runner (none:
    the services' own)."""

    tools: Mapping[str, ToolSpec]
    approved: frozenset[str] = frozenset()
    runner: LadderRunner | None = None


class Ledger:
    """The round's jobs and checks, appended from the API's worker threads."""

    @classmethod
    def from_record(cls, record: RoundRecord) -> "Ledger":
        """Every episode the round already ran in earlier attempts (note 072): spent, so they
        count in its evaluations whether or not this attempt's learner asks for them again."""
        ledger = cls()
        for episode in record.episodes():
            ledger.add(Job(**episode.job.model_dump()), episode.entry)
        return ledger

    def __init__(self) -> None:
        self._jobs: list[Job] = []
        self._entries: list[JobEntry] = []
        self._checks: list[CheckEntry] = []
        # Design note 052: the plugin candidates this round tested, by id.
        self._tests: list[str] = []
        self._lock = threading.Lock()

    def add(self, job: Job, entry: JobEntry | None = None) -> None:
        with self._lock:
            self._jobs.append(job)
            if entry is not None:
                self._entries.append(entry)

    def check(self, entry: CheckEntry) -> None:
        with self._lock:
            self._checks.append(entry)

    def jobs(self) -> tuple[Job, ...]:
        with self._lock:
            return tuple(self._jobs)

    def entries(self) -> tuple[JobEntry, ...]:
        with self._lock:
            return tuple(self._entries)

    def checks(self) -> tuple[CheckEntry, ...]:
        with self._lock:
            return tuple(self._checks)

    def tested(self, candidate: str) -> None:
        with self._lock:
            self._tests.append(candidate)

    def tests(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(self._tests)


REFUSED_SETUP = "the env runtime refused the variant"


def _refused_setup(response: httpx.Response) -> str | None:
    """B143.42: the grader's 422 when the env runtime refused to set the variant up (a setup
    call the variant names failed), as the reason a verdict carries; none otherwise."""
    if response.status_code != 422:
        return None
    try:
        detail = str(response.json().get("detail", ""))
    except ValueError:
        return None
    return detail[:300] if detail.startswith(REFUSED_SETUP) else None


def create_jobs_app(
    settings: Settings,
    services: Registry,
    *,
    run_id: str,
    agent: AgentManifest,
    token: str,
    reward: RewardPolicy,
    ledger: Ledger,
    client: Callable[[], httpx.Client] | None = None,
    component_writes: str = "refuse",
    suites: SuiteRunner | None = None,
    round_id: str | None = None,
    record: RoundRecord | None = None,
    closing: threading.Event | None = None,
    model_option: str | None = None,
    allowance: int | None = None,
    delays: Sequence[float] = DELAYS,
    sleep: Callable[[float], None] = time.sleep,
    meter_work: str | None = None,
    start: AgentContext | None = None,
    offered_tools: frozenset[str] | None = None,
    ladder: "LadderSetup | None" = None,
) -> FastAPI:
    """`suites` runs plugin suites (note 052); none means the services' sandbox runner.
    `record` replays the episodes earlier attempts of the round ran, and records new ones;
    once `closing` is set, new episodes are refused with 503 so the learner stops (note 072).
    `model_option` runs every episode the learner asks for on that model option of the
    profile (note 099); a learner cannot choose another. `allowance` is the round's graded
    episodes, earlier attempts' included; past it an episode no attempt ran is refused with
    409 (B102.1). A failure of the infrastructure is retried after each of `delays`, waited
    with `sleep`, then answered 503 (B102.3). `meter_work` is the work unit the episodes and
    admitted calls are metered under (note 103), the round's by default."""
    app = FastAPI(title="Habitat jobs", description="Episodes for learners (design note 023).")
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))

    def authorised(authorization: str | None = Header(default=None)) -> None:
        if authorization is None or not hmac.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(status_code=401, detail="this job API takes the round's token")

    @app.get("/jobs/tasks", dependencies=[Depends(authorised)])
    def tasks() -> TaskList:
        """Train and validation tasks; a curriculum reaches a round only in its request (note
        102: no implicit curriculum). Design note 104: what the workspace's split lock holds
        for evaluation is never listed, whatever the runtime answers."""
        lock = split_lock(settings)

        def learnable(department: str, task_id: str, split: str) -> bool:
            return lock is None or split_of(lock, department, task_id) == split

        with connect() as http:
            train = [t for t in agent_tasks(http, services, agent, "train")
                     if learnable(*t, "train")]  # fmt: skip
            validation = [t for t in agent_tasks(http, services, agent, "validation")
                          if learnable(*t, "validation")]  # fmt: skip
        return TaskList(
            train=tuple(LearnTask(department=d, task_id=t, split="train") for d, t in train),
            validation=tuple(
                LearnTask(department=d, task_id=t, split="validation") for d, t in validation
            ),
        )

    def train_only(variant: EnvVariant, department: str, task_id: str) -> None:
        """B027.1: a variant runs on the train task it reshapes, never anywhere else."""
        if (variant.department, variant.task_id) != (department, task_id):
            raise HTTPException(status_code=422, detail="the variant is for another task")
        if department not in agent.badges:
            raise HTTPException(status_code=403, detail=f"{agent.id} has no {department} badge")
        try:
            _, split = prepare(settings, department, task_id, agent.id)
        except EpisodeError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        if split != "train":
            raise HTTPException(status_code=403, detail="variants run on train tasks only")

    @app.post("/jobs/variants/check", dependencies=[Depends(authorised)])
    def check(request: VariantCheck) -> VariantVerdict:
        """The grader plays gold through the variant; the answer is a verdict (B027.4)."""
        variant = request.variant
        train_only(variant, variant.department, variant.task_id)
        store_variant(settings, ensure_run(settings, run_id), variant)
        with connect() as http:
            response = http.post(
                f"{services.services['grader'].url}/variants/check",
                json={
                    "variant": variant.model_dump(mode="json"),
                    "env_url": services.services["env"].url,
                },
            )
        refused = _refused_setup(response)
        if refused is not None:
            # B143.42: a variant the env runtime cannot set up is the designer's bad variant:
            # not solvable, a verdict like any other, never the search's error.
            verdict = VariantVerdict(solvable=False, outcome="ungradable", reasons=(refused,))
        elif response.status_code >= 400:
            raise HTTPException(status_code=422, detail=response.text[:300])
        else:
            answer = response.json()
            verdict = VariantVerdict(  # B027.4: these three fields and nothing else
                solvable=bool(answer["solvable"]),
                outcome=answer["outcome"],
                reasons=tuple(str(r) for r in answer.get("reasons", ())),
            )
        ledger.check(
            CheckEntry(
                tag=request.tag,
                variant=variant_id(variant),
                solvable=verdict.solvable,
                reasons=verdict.reasons,
            )
        )
        return verdict

    def impossible(found: str | None) -> bool:
        """A variant the grader found unsolvable, in this round or earlier in the run."""
        if found is None:
            return False
        if any(c.variant == found and not c.solvable for c in ledger.checks()):
            return True
        earlier = scored_variants(ensure_run(settings, run_id).read()).get(found)
        return earlier is not None and not earlier.solvable

    # Design note 065: what the agent's sessions offer, read once per round when needed.
    offers = offers_for(settings, agent, services, connect)

    def profile_problems(profile: HarnessProfile) -> tuple[str, ...]:
        """B040.4: a profile of this agent, within the envelope against its active one, naming
        only tools its sessions offer and a retrieval its context window holds (B065.4)."""
        misfit = profile_fit_problems(profile, agent)
        if misfit:
            return misfit
        current = active_artefact(
            registry(ensure_run(settings, run_id).read()), agent.id, "harness"
        )
        incumbent = (
            get_profile(artefact_store(settings), current)
            if current is not None
            else HarnessProfile(agent=agent.id, harness=agent.harness)
        )
        # Note 053: a round is quarantined, so a plugin that passed its suite may run.
        store = ensure_run(settings, run_id)
        return harness_envelope_problems(
            profile,
            incumbent,
            envelope_policy(settings),
            plugin_standings(store),
            quarantined=True,
            sessions=offers(profile),
        )

    @app.post("/jobs/plugins/test", dependencies=[Depends(authorised)])
    def test_plugin_job(request: PluginTestRequest) -> PluginTestResult:
        """The plugin's constitution suite in the sandbox, recorded by control (note 052)."""
        try:
            runner = suites or runner_for(services, client)
            tested = run_plugin_suite(
                settings, ensure_run(settings, run_id), request.plugin, runner, round_id
            )
        except PluginRefusedError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        ledger.tested(tested.candidate)
        return PluginTestResult(
            candidate=tested.candidate,
            passed=tested.passed,
            outcome=tested.outcome,
            suite=tested.suite,
            cases=tested.cases,
            failed=tested.failed,
            failures=tested.failures,
            problems=tested.problems,
            seconds=tested.seconds,
        )

    @app.post("/jobs/plugins/ladder", dependencies=[Depends(authorised)])
    def ladder_job(request: LadderRequest) -> LadderResult:
        """A bundle proposal's climb up the ladder's offline rungs (note 109 §6), the round's
        clusters computed from control's own record; 404 when the round searches no code."""
        if ladder is None:
            raise HTTPException(status_code=404, detail="this round searches no code")
        if record is None:
            raise HTTPException(status_code=409, detail="the ladder needs the round's record")
        try:
            runner = ladder.runner or RunnerLadder(runner_url(services), client)
            episodes, found = round_evidence(record, archive_store(settings, run_id), ladder.tools)
            return climb(
                settings, ensure_run(settings, run_id), child=Bundle(plugins=request.bundle),
                parent=Bundle(plugins=request.parent), runner=runner, tools=ladder.tools,
                episodes=episodes, clusters=found, approved=ladder.approved, in_round=True,
                round_id=round_id,
            )  # fmt: skip
        except PluginRefusedError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    def stopped_with(cause: str, text: str) -> JSONResponse:
        body = JobRefused.model_validate({"cause": cause, "text": text})
        return JSONResponse(status_code=409, content=body.model_dump(mode="json"))

    work = meter_work or round_id or "play"

    def call_usd(role: str, uncached: int, cached: int, output: int) -> float:
        """A call's tokens priced at the role's model under the profile; nothing unpriced."""
        usage = Usage(
            role=role, calls=1, input_tokens=uncached + cached, cached_input_tokens=cached,
            output_tokens=output,
        )  # fmt: skip
        return meter_price(settings, usage) or 0.0

    @app.post("/jobs/admit", dependencies=[Depends(authorised)], response_model=None)
    def admit_call(request: AdmitRequest) -> Admitted | JSONResponse:
        """B103.4: a learner's or the designer's next model call, priced at its role's model
        with its input uncached and its whole maximum output, admitted against the run's
        meter; the caller's own count of its calls so far covers the stream's lag."""
        meter = settings.meter if settings.meter and settings.meter.account == run_id else None
        if meter is None:
            return Admitted()
        estimate = call_usd(request.role, request.input_tokens, 0, request.max_output_tokens)
        cached = min(request.used_cached_input_tokens, request.used_input_tokens)
        used = call_usd(
            request.role, request.used_input_tokens - cached, cached, request.used_output_tokens
        )
        found = meter.admit_call(work, estimate, used)
        if found.admitted:
            return Admitted()
        return stopped_with(
            "gateway_budget" if found.cause == "gateway_budget" else "meter", found.text
        )

    def played(request: JobRequest, variant: EnvVariant | None) -> object:
        """The episode, retried while the infrastructure fails it (B102.3); none answered
        means it gave up."""
        for delay in (*delays, None):
            try:
                return run_episode(
                    settings, services, department=request.department,
                    task_id=request.task_id, agent=agent.id, seed=request.seed, run_id=run_id,
                    client=client, context=request.context, variant=variant,
                    component_writes=component_writes, profile=request.profile,
                    quarantined=True, round_id=round_id, with_baselines=False,
                    model_option=model_option, meter_work=meter_work,
                )  # fmt: skip
            except TransientError as error:
                if delay is None:
                    raise HTTPException(
                        status_code=503, detail=f"the infrastructure failed the episode: {error}"
                    ) from error
                sleep(delay)
        raise AssertionError("unreachable")

    # Design note 107 §7: the round's train episodes, earlier attempts' included, which new
    # playbook items and exemplars may cite.
    trained: set[str] = {
        str(e.result.get("episode_id"))
        for e in (record.episodes() if record is not None else ())
        if e.result.get("split") == "train"
    }
    trained_lock = threading.Lock()

    def learner_changes(context: AgentContext) -> tuple[str, ...]:
        if start is None:
            return ()
        with trained_lock:
            seen = frozenset(trained)
        tools = offered_tools if offered_tools is not None else frozenset(context.tool_guides)
        return learner_change_problems(start, context, seen, tools)

    @app.post("/jobs/episodes", dependencies=[Depends(authorised)], response_model=None)
    def episodes(request: JobRequest) -> JobResult | JSONResponse:
        if closing is not None and closing.is_set():
            raise HTTPException(status_code=503, detail="the round is stopping")
        if request.department not in agent.badges:
            raise HTTPException(
                status_code=403, detail=f"{agent.id} has no {request.department} badge"
            )
        try:
            _, split = prepare(settings, request.department, request.task_id, agent.id)
        except EpisodeError as error:
            raise HTTPException(status_code=403, detail=str(error)) from error
        if split not in ("train", "validation"):
            raise HTTPException(
                status_code=403, detail="learners run train and validation tasks only"
            )
        if request.profile is not None:
            refused = profile_problems(request.profile)
            if refused:
                raise HTTPException(status_code=422, detail="; ".join(refused))
        if request.context is not None:
            # B107.2, B107.3: an invalid candidate (note 102), before any session opens.
            changed = learner_changes(request.context)
            if changed:
                raise HTTPException(status_code=422, detail="; ".join(changed))
        variant = request.variant
        if variant is not None:
            train_only(variant, request.department, request.task_id)
        found = variant_id(variant) if variant is not None else None
        replayed = record.replay(request) if record is not None else None
        if replayed is not None:
            if replayed[1].split == "train":
                with trained_lock:
                    trained.add(replayed[1].episode_id)
            return replayed[1]
        if allowance is not None and len(ledger.jobs()) >= allowance:
            return stopped_with(
                "allowance_spent",
                f"the round's allowance of {allowance} episodes is spent (design note 102)",
            )
        try:
            done = played(request, variant)
        except CandidateRefusedError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except MeterRefusedError as error:
            # B103.4: no session was opened; the learner stops with its finished iterations.
            return stopped_with("meter", str(error))
        except BudgetSpentError as error:
            # B103.5: never retried, never scored.
            return stopped_with("gateway_budget", str(error))
        except EpisodeError as error:
            # Design note 102: neither the candidate's fault nor the infrastructure's.
            raise HTTPException(status_code=500, detail=str(error)) from error
        assert isinstance(done, Finished)
        archive = archive_store(settings, run_id).read(done.trajectory)
        assert archive is not None
        handed_off = record_handed_off(done.record, reward)
        paid = training_reward(reward, done.report.outcome, handed_off, impossible(found))
        gold = done.report.gold
        wrapped = gold is not None and done.record.final == gold
        usage = done.summary.usage if done.summary else ()
        tokens = sum(u.input_tokens + u.output_tokens for u in usage)
        assert done.context is not None
        evaluated_profile = request.profile is not None and done.harness is not None
        # Design note 082: what the scorecard counts of this episode, and the judges' scores.
        measured = EpisodeMeasures(
            input_tokens=sum(u.input_tokens for u in usage),
            cached_input_tokens=sum(u.cached_input_tokens for u in usage),
            output_tokens=sum(u.output_tokens for u in usage),
            seconds=done.seconds,
            termination=done.record.termination,
            closed=closed(done.record.termination),
            handed_off=handed_off,
            handoff_warranted=done.handoff_warranted,
            interventions=dict(done.summary.interventions) if done.summary else {},
        )
        scores = {s.rubric: s.score for s in done.judged}
        job = Job(
            context=done.context,
            department=request.department,
            task_id=request.task_id,
            split=split,
            proxy=paid.score,
            verified=1.0 if done.report.outcome == "pass" else 0.0,
            layer="harness" if evaluated_profile else "context",
            artefact=(done.harness or "") if evaluated_profile else done.context,
            tokens=tokens,
            input_tokens=measured.input_tokens,
            cached_input_tokens=measured.cached_input_tokens,
            output_tokens=measured.output_tokens,
            seconds=measured.seconds,
            closed=measured.closed,
            handed_off=handed_off,
            handoff_warranted=measured.handoff_warranted,
            completion=scores.get(COMPLETION),
            quality=scores.get(QUALITY),
            judged=done.judge_host is not None,
            environment=found,
        )
        entry = JobEntry(
            tag=request.tag,
            variant=found,
            task_id=request.task_id,
            outcome=done.report.outcome,
            wrapped_pass=wrapped,
            touched=bool(done.record.touches),
            errored=bool(done.record.component_errors),
            completion=scores.get(COMPLETION),
            quality=scores.get(QUALITY),
        )
        ledger.add(job, entry)
        if split == "train":
            with trained_lock:
                trained.add(done.episode_id)
        # B082.1: people's notes on earlier train episodes of this task; none on validation.
        reviews = review_notes(
            ensure_run(settings, run_id).read(), agent.id, request.department, request.task_id
        )
        answer = JobResult.model_validate(
            {
                "episode_id": done.episode_id,
                "context": done.context,
                "profile": done.harness,
                "split": split,
                "outcome": done.report.outcome,
                "reward": paid,
                "handed_off": handed_off,
                "tokens": tokens,
                "archive": archive,
                "environment": found,
                "wrapped_pass": wrapped,
                "judges": done.judged,
                "judge_host": done.judge_host,
                "measures": measured,
                "reviews": [r for r in reviews if r.episode_id != done.episode_id],
            }
        )
        if record is not None:
            record.append(
                request, RecordedJob(**dataclasses.asdict(job)), entry, answer, done.trajectory
            )
        return answer

    return app


JOBS_HOST_ENV = "HABITAT_JOBS_HOST"


def jobs_host(environ: Mapping[str, str]) -> str:
    """Where a round's job API listens: 127.0.0.1, or in the stack control's address on the
    network it shares only with learn (note 072, B072.5)."""
    return environ.get(JOBS_HOST_ENV, "").strip() or "127.0.0.1"


@contextmanager
def serving(app: FastAPI, wait: float = 10, host: str = "127.0.0.1") -> Generator[str]:
    """Serve `app` on `host` in a background thread for the duration of the block."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind((host, 0))
    port = int(listener.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + wait
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://{host}:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
