"""The live floor: the engine in wall-clock time, real episodes, plans and visitors (note 034).

One asyncio loop owns the world and is the only writer of the town run's log. Episodes and
plans run in worker threads and come back to the loop as engine inputs. The visit desk is
the API's one write path; a visitor takes the path a simulated customer takes: the env
runtime's human seat, graded by the grader.
"""

import asyncio
import contextlib
import secrets
import time
import uuid
from collections.abc import AsyncGenerator, Callable, Coroutine
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import FastAPI
from habitat_core.domain import CustomerBrief
from habitat_core.events import (
    ClockAdvanced,
    DayStarted,
    EpisodeCompleted,
    EpisodeGraded,
    Log,
    TaskQueued,
)
from habitat_core.floor import (
    Input,
    Leave,
    Planned,
    PlanRequest,
    Resolved,
    Run,
    Step,
    Tick,
    Visit,
    carried_over,
    next_morning,
    open_day,
    recorded,
    resume,
    step,
    visit_problem,
    workspace_layout,
)
from habitat_core.matrix import matrix_id
from habitat_core.problems import Problem
from habitat_core.world import Outcome, World
from pydantic import ValidationError

from habitat_control.core.episode import plan_episode
from habitat_control.core.visits import (
    VisitCard,
    VisitCards,
    VisitLedger,
    VisitOpened,
    VisitRequest,
    VisitStatus,
    VisitTurns,
    message_problem,
    said,
    token_problem,
)
from habitat_control.shell.retry import transient_summary
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    TransientError,
    execute_episode,
    reward_handoffs,
    rollout_agent,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.stores import Held, held_log
from habitat_control.shell.town import (
    GRADER,
    TOWN,
    Floor,
    Planner,
    TownError,
    TownRun,
    outcome_of,
    register_contexts,
    start_run,
)
from habitat_control.shell.visits import Refused

CARDS_SHOWN = 12
STOP = "###STOP###"
RETRY_DELAYS = (5.0, 20.0, 60.0, 120.0)


@dataclass(slots=True)
class _Visit:
    """One visitor's seat: mutated only on the floor's loop."""

    id: str
    department: str
    task_id: str
    ledger: VisitLedger
    case: str | None = None
    session: str | None = None
    agent: str | None = None
    left: bool = False


class LiveFloor:
    """The engine run live, with a visit desk. Start and stop it with `lifespan`."""

    def __init__(
        self,
        settings: Settings,
        services: Registry,
        town: TownRun,
        floor: Floor,
        planner: Planner,
        *,
        speed: float = 10.0,
        concurrency: int = 2,
        client: Callable[[], httpx.Client] | None = None,
        now: Callable[[], float] = time.monotonic,
        autotick: bool = True,
    ) -> None:
        self.settings = settings
        self.services = services
        self.town = town
        self.floor = floor
        self.planner = planner
        self.speed = speed
        self.concurrency = concurrency
        self.connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(900, connect=10)))
        self.now = now
        self.autotick = autotick
        self.policy = reward_handoffs(settings)
        self._held: Held | None = None
        self._world: World | None = None
        self._visits: dict[str, _Visit] = {}
        self._running: set[asyncio.Task[None]] = set()
        self._ticker: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.names = {a.id: a.name for a in settings.workspace.agents}
        # Errors a worker could not turn into an outcome: shown by `habitat town serve`.
        self.failures: list[str] = []

    # -- lifecycle -------------------------------------------------------------------------

    @property
    def world(self) -> World:
        if self._world is None:
            raise RuntimeError("the floor has not started")
        return self._world

    def source(self) -> Log:
        return self._held.read() if self._held is not None else ()

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        held = held_log(stores_of(self.settings), self.town.run_id)
        self._held = held
        start_run(self.settings, self.town, held)
        register_contexts(self.settings, held, self.floor)
        self._resume_or_open()
        if self.autotick:
            self._ticker = asyncio.create_task(self._tick_forever())

    def _open_day(self) -> None:
        """Open the next working day in the run, carrying outcomes and memories over."""
        held = self._held
        if held is None:
            raise RuntimeError("the floor's log is not open")
        log = held.read()
        days = sum(1 for e in log if isinstance(e.payload, DayStarted))
        clocks = [e.payload.minute for e in log if isinstance(e.payload, ClockAdvanced)]
        record, memories = carried_over(log)
        self._apply(
            open_day(
                seed=self.town.seed,
                regime=self.town.regime,
                executor="live",
                settings=self.town.floor,
                layout=workspace_layout(self.settings.workspace),
                departments=tuple(d.id for d in self.settings.workspace.org.departments),
                tasks=self.floor.tasks,
                agents=self.floor.agents,
                day=days + 1,
                clock=next_morning(max(clocks, default=0)) if days else 0,
                record=record,
                memories=memories,
                matrix=matrix_id(self.town.matrix) if self.town.matrix else None,
                capacity=self.concurrency,
            )
        )

    def _resume_or_open(self) -> None:
        """Continue the day the run left open, rebuilt from its log (B036.8), or open one."""
        held = self._held
        if held is None:
            raise RuntimeError("the floor's log is not open")
        resumed = resume(held.read())
        if isinstance(resumed, tuple):
            raise TownError(f"cannot resume {self.town.run_id}: {resumed[0].render()}")
        if resumed.world is None:
            self._open_day()
            return
        self._apply(Step(world=resumed.world, emitted=resumed.missing, requests=resumed.pending))

    async def stop(self) -> None:
        if self._ticker is not None:
            self._ticker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ticker
        for task in list(self._running):
            task.cancel()
        if self._held is not None:
            self._held.verify()
            self._held.close()

    @contextlib.asynccontextmanager
    async def lifespan(self, _: FastAPI) -> AsyncGenerator[None]:
        await self.start()
        try:
            yield
        finally:
            await self.stop()

    async def advance(self, minutes: int) -> None:
        """Tick the engine by hand (tests, and floors started without the ticker)."""
        for _ in range(minutes):
            self._apply(step(self.world, Tick()))

    async def settle(self, timeout: float = 10.0) -> None:
        """Wait for every running episode and plan to come back (tests)."""
        deadline = self.now() + timeout
        while self._running and self.now() < deadline:
            await asyncio.wait(set(self._running), timeout=max(0.01, deadline - self.now()))

    async def _tick_forever(self) -> None:
        """Tick in wall-clock time; when a day ends, the next one opens the next morning."""
        interval = 60.0 / max(self.speed, 0.01)
        while self._world is not None:
            await asyncio.sleep(interval)
            if self._world.ended:
                self._open_day()
                continue
            self._apply(step(self.world, Tick()))

    # -- the engine's single writer --------------------------------------------------------

    def _apply(self, result: Step) -> None:
        held = self._held
        if held is None:
            raise RuntimeError("the floor's log is not open")
        self._world = result.world
        for emit in result.emitted:
            held.append(emit.payload, GRADER if emit.actor == "grader" else TOWN, datetime.now(UTC))
            if isinstance(emit.payload, TaskQueued) and emit.payload.visit:
                visit = self._visits.get(emit.payload.visit)
                if visit is not None:
                    visit.case = emit.payload.case
        for request in result.requests:
            match request:
                case Run():
                    self._spawn(self._run(request))
                case PlanRequest():
                    self._spawn(self._plan(request))

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._running.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._running.discard(task)
        if not task.cancelled() and task.exception() is not None:
            self.failures.append(repr(task.exception()))

    async def _run(self, request: Run) -> None:
        outcome: Outcome | None = None
        for delay in (*RETRY_DELAYS, None):
            try:
                outcome = await asyncio.to_thread(self._execute, request)
                break
            except (TransientError, httpx.TransportError) as error:
                # The infrastructure failed, not the agent: the case stays in progress and
                # runs again after a pause, never graded as a failure (note 036).
                if delay is None:
                    self.failures.append(f"{request.case}: gave up: {error}")
                    return
                self.failures.append(
                    f"{request.case}: {type(error).__name__}; retry in {delay:g} s"
                )
                await asyncio.sleep(delay)
            except (EpisodeError, ValidationError, RuntimeError) as error:
                outcome = Outcome(
                    passed=False,
                    minutes=0,
                    termination="harness_error",
                    failed_checks=(type(error).__name__,),
                )
                break
        if outcome is None:
            return
        # Live, a case completes when its episode does, at the clock's current minute (B031.7).
        self._input(Resolved(case=request.case, outcome=outcome.model_copy(update={"minutes": 0})))

    async def _plan(self, request: PlanRequest) -> None:
        reply = await asyncio.to_thread(self.planner, request)
        self._input(Planned(agent=request.agent, trigger=request.trigger, reply=reply))

    def _input(self, given: Input) -> None:
        """Record an input, then apply it: the log can always rebuild the world (note 036)."""
        held = self._held
        if held is None:
            raise RuntimeError("the floor's log is not open")
        held.append(recorded(given, self.world.clock), TOWN, datetime.now(UTC))
        self._apply(step(self.world, given))

    def _execute(self, request: Run) -> Outcome:
        """One live episode, in a worker thread; a visitor's case uses the human seat."""
        plan = plan_episode(
            self.settings.workspace, request.department, request.task_id, request.agent
        )
        if isinstance(plan, Problem):
            raise EpisodeError(plan.render())
        profile = self.floor.profiles.get(request.agent)
        act = rollout_agent(
            self.settings,
            self.services,
            plan,
            self.floor.contexts.get(request.agent),
            profile=profile,
        )
        visit = request.visit

        def seated(opened: Any) -> None:
            if visit is not None and self._loop is not None:
                self._loop.call_soon_threadsafe(self._seat, visit, opened.session_id, request.agent)

        with self.connect() as http:
            executed = execute_episode(
                self.settings,
                self.services,
                http,
                plan=plan,
                seed=request.seed,
                run_dir=self.settings.data_dir / self.town.run_id,
                act=act,
                counterpart="human" if visit else "simulator",
                governed=self.settings.transport == "gateway",
                on_open=seated if visit else None,
                retrieval=profile.settings.retrieval if profile else None,
            )
        if transient_summary(executed.summary):
            raise TransientError(f"the rollout could not reach its services: {executed.summary}")
        return outcome_of(plan, executed, request.case, self.policy)

    def _seat(self, visit: str, session: str, agent: str) -> None:
        found = self._visits.get(visit)
        if found is not None:
            found.session, found.agent = session, agent

    # -- the visit desk (VisitDesk) ----------------------------------------------------------

    def _env(self) -> str:
        return self.services.services["env"].url

    async def _get(self, url: str, **params: Any) -> httpx.Response:
        def call() -> httpx.Response:
            with self.connect() as http:
                return http.get(url, params=params)

        return await asyncio.to_thread(call)

    async def _post(self, url: str, body: dict[str, Any]) -> httpx.Response:
        def call() -> httpx.Response:
            with self.connect() as http:
                return http.post(url, json=body)

        return await asyncio.to_thread(call)

    async def cards(self, department: str) -> VisitCards | Refused:
        tasks = self.floor.tasks.get(department)
        if tasks is None:
            return Refused(detail=f"no department {department!r}", status=404)
        cards: list[VisitCard] = []
        for task_id in tasks[:CARDS_SHOWN]:
            response = await self._get(
                f"{self._env()}/departments/{department}/tasks/{task_id}/brief"
            )
            brief = (
                CustomerBrief.model_validate(response.json())
                if response.status_code == 200
                else None
            )
            cards.append(VisitCard(department=department, task_id=task_id, brief=brief))
        return VisitCards(department=department, cards=tuple(cards))

    async def open(self, request: VisitRequest) -> VisitOpened | Refused:
        if request.task_id not in self.floor.tasks.get(request.department, ()):
            return Refused(detail="only train tasks are open to visitors", status=403)
        problem = visit_problem(self.world, request.department, request.task_id)
        if problem is not None:
            return Refused(detail=problem, status=409)
        visit = uuid.uuid4().hex[:12]
        token = secrets.token_urlsafe(24)
        self._visits[visit] = _Visit(
            id=visit,
            department=request.department,
            task_id=request.task_id,
            ledger=VisitLedger(token=token, opened=self.now()),
        )
        self._input(Visit(visit=visit, department=request.department, task_id=request.task_id))
        return VisitOpened(
            visit=visit,
            token=token,
            department=request.department,
            task_id=request.task_id,
            case=self._visits[visit].case,
        )

    def _find(self, visit: str) -> _Visit | Refused:
        found = self._visits.get(visit)
        return found if found is not None else Refused(detail="no such visit", status=404)

    def _guard(self, visit: str, token: str | None) -> _Visit | Refused:
        found = self._find(visit)
        if isinstance(found, Refused):
            return found
        problem = token_problem(found.ledger, token)
        return Refused(detail=problem, status=403) if problem else found

    async def status(self, visit: str) -> VisitStatus | Refused:
        found = self._find(visit)
        if isinstance(found, Refused):
            return found
        return self._status(found)

    def _status(self, found: _Visit) -> VisitStatus:
        graded = next(
            (
                e.payload
                for e in reversed(self.source())
                if isinstance(e.payload, EpisodeGraded) and e.payload.case == found.case
            ),
            None,
        )
        completed = any(
            isinstance(e.payload, EpisodeCompleted) and e.payload.case == found.case
            for e in self.source()
        )
        base = VisitStatus(
            visit=found.id,
            department=found.department,
            task_id=found.task_id,
            state="waiting",
            case=found.case,
            agent=found.agent,
            agent_name=self.names.get(found.agent or ""),
            messages=found.ledger.messages,
        )
        if found.left:
            return base.model_copy(
                update={"state": "ended", "reason": "you left before being seated"}
            )
        if completed or graded is not None:
            return base.model_copy(
                update={
                    "state": "ended",
                    "outcome": graded.outcome if graded else "ungraded",
                    "checks": graded.checks if graded else (),
                    "termination": graded.termination if graded else None,
                    "trajectory": graded.trajectory if graded else None,
                }
            )
        if found.session is not None:
            return base.model_copy(update={"state": "seated"})
        return base

    async def turns(self, visit: str, token: str | None, after: int) -> VisitTurns | Refused:
        found = self._guard(visit, token)
        if isinstance(found, Refused):
            return found
        if found.session is None:
            return VisitTurns(turns=(), after=after, ended=found.left)
        response = await self._get(f"{self._env()}/sessions/{found.session}/turns", after=after)
        if response.status_code != 200:
            return VisitTurns(turns=(), after=after, ended=True)
        body = response.json()
        return VisitTurns(
            turns=body.get("turns", []),
            after=after,
            ended=bool(body.get("ended")),
            termination=body.get("termination"),
        )

    async def say(self, visit: str, token: str | None, content: str) -> VisitTurns | Refused:
        found = self._guard(visit, token)
        if isinstance(found, Refused):
            return found
        problem = message_problem(found.ledger, content, self.now())
        if problem is not None:
            status = 422 if "characters" in problem or "say something" in problem else 429
            return Refused(detail=problem, status=status)  # type: ignore[arg-type]
        if found.session is None:
            return Refused(detail="the agent has not taken your case yet", status=409)
        seen = await self._get(f"{self._env()}/sessions/{found.session}/turns", after=0)
        count = len(seen.json().get("turns", [])) if seen.status_code == 200 else 0
        response = await self._post(
            f"{self._env()}/sessions/{found.session}/customer", {"content": content}
        )
        if response.status_code >= 400:
            return Refused(detail="the conversation has ended", status=409)
        found.ledger = said(found.ledger, self.now())
        body = response.json()
        return VisitTurns(
            turns=body.get("turns", []),
            after=count,
            ended=bool(body.get("ended")),
            termination=body.get("termination"),
        )

    async def end(self, visit: str, token: str | None) -> VisitStatus | Refused:
        found = self._guard(visit, token)
        if isinstance(found, Refused):
            return found
        if found.session is None and not found.left:
            self._input(Leave(visit=visit))
            found.left = True
        elif found.session is not None:
            await self._post(f"{self._env()}/sessions/{found.session}/customer", {"content": STOP})
        return self._status(found)
