"""The stack executor for an experiment over the environment's processes (design note 143).

It plays a layout's journeys with a configuration that names every agent's pieces, reads a
loop's start from the baseline condition's run or the chain's last run of the processes, and
scopes itself to one agent for that agent's canaries, its learners' attempts and its screens.
"""

import dataclasses
import json
import os
import uuid
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import httpx
from habitat_core.baseline import kept_baseline
from habitat_core.broker import is_handoff
from habitat_core.classes import SURVEY, replay_episode, replay_key
from habitat_core.domain import Message, ToolCall
from habitat_core.episodes import HAND_OVER, EpisodeArchive
from habitat_core.events import (
    AgentLoopFinished,
    BaselineKept,
    ChainStopped,
    EpisodeGraded,
    JourneyCompleted,
    JourneyStarted,
    Log,
    MemoryUpdated,
    ScenariosRan,
)
from habitat_core.journeys import Journey, handover
from habitat_core.lab import config_key
from habitat_core.lab_types import (
    AgentPieces,
    DiagnosedCluster,
    JourneyRecord,
    LabConfig,
    LayoutJourney,
    LayoutVisit,
    LocatedTurn,
    OptionSettings,
    PanelRun,
    ScreenPoint,
    SpendTotal,
    VisitFailure,
    VisitRecord,
    VisitTarget,
)
from habitat_core.learning import JobResult
from habitat_core.scenarios import (
    ENDINGS,
    MAX_CANARIES,
    layout_coverage,
    point_key,
    turns_before,
)
from habitat_core.screen import ActionCall, ActionJudgeRequest, Judged, ProposedAction
from habitat_core.splits import open_tasks
from habitat_core.weakness import (
    Failure,
    agent_actions,
    clusters,
    failure_from,
    result_after,
    route,
    seat_at,
)
from habitat_core.workspace import EnvironmentDecl

from habitat_control.ports import Reports
from habitat_control.shell.artefacts import get_context, get_profile
from habitat_control.shell.baselines import (
    BaselineError,
    baselines_log,
    current_content,
    pinned_version,
)
from habitat_control.shell.gate import reward_policy
from habitat_control.shell.journeys import fetch_journey, run_journey, run_visit, titles
from habitat_control.shell.lab import Diagnosed, Plan, StepFailedError
from habitat_control.shell.lab_scenarios import (
    ProcessesPlayed,
    RecordedMeasurements,
    StartRecord,
    earlier_stop,
    latest_memory,
    measurements_of,
    plays_of,
    precedents_of,
    reference_of,
    source_record,
    stores_of,
    with_check_reference,
)
from habitat_control.shell.lab_stack import (
    DepartmentView,
    StackExecutor,
    department_views,
    service_answer,
)
from habitat_control.shell.ladder import Recorded
from habitat_control.shell.meter import Units
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    SANDBOX_WORKERS,
    EpisodeError,
    Pieces,
    artefact_store,
    manifest,
    resolve_context,
    resolve_harness,
    split_lock,
)
from habitat_control.shell.stores import on_postgres
from habitat_control.shell.verification import record_map

# The layout every loop plays; the evaluation layout is the checkpoint's.
if TYPE_CHECKING:
    from habitat_core.dataset import QueryRefused
    from habitat_core.harness_asks import LabAnswer, PlanAnswer, ReviewAnswer, TrackAnswer
    from habitat_core.harness_loop import ClassTasks

    from habitat_control.shell.lab_harness import (
        ChangeAsk,
        ChooseAsk,
        ClassAsk,
        DiagnoseAnswer,
        DiagnoseAsk,
        Implemented,
        Indexed,
        RememberAsk,
        Remembered,
        ReviewQuery,
        TrackQuery,
    )
    from habitat_control.shell.lab_stack_harness import HarnessPorts

SCENARIOS = "scenarios"
EVALUATION = "evaluation"
# Design note 158 §6: how many visit replays play at once beyond one target's own.
REPLAYS_AT_ONCE = 32


def environment_of(executor: StackExecutor) -> EnvironmentDecl:
    """The environment whose processes the experiment plays: the one with journeys."""
    found = next(
        (e for e in executor.settings.workspace.org.environments if e.process is not None), None
    )
    if found is None:
        raise EpisodeError("no environment with journeys in org.yaml (design note 127)")
    return found


@dataclasses.dataclass
class ScenariosStackExecutor(StackExecutor):
    """Design note 143: the stack executor over the environment's processes."""

    # Design note 150 §7: where the run's written-once outputs are stored; none, the record's
    # (`stores_of(settings)`). A control on another store sets its own.
    reports: Reports | None = None
    # Design note 159 (B159.48): what the record's other runs measured, read once a run.
    _measured: tuple[RecordedMeasurements, ...] | None = None
    # Design note 159, step 3: what the harness's port reaches outside control (none: the
    # stack's learn service, `memory` server and database).
    harness_ports: "HarnessPorts | None" = None

    # --- Design note 159, step 3: the harness's port (`lab_harness.HarnessExecutor`) ----------

    def contract_problem(self) -> str | None:
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.contract_problem_of(self)

    def index_loop(self, loop: int, experiment_run: int = 1) -> "Indexed":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.index_loop(self, loop, experiment_run)

    def diagnose_loop(self, ask: "DiagnoseAsk") -> "DiagnoseAnswer":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.diagnose_loop(self, ask)

    def agent_tools(self, agent: str, department: str) -> tuple[str, ...] | None:
        """Design note 171 (B171.4): the commerce stack does not state an agent's tools to
        control: the capability check reads "not known here"."""
        del agent, department
        return None

    def class_tasks(self, query: str, department: str) -> "ClassTasks | QueryRefused":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.class_tasks(self, query, department)

    def plan_change(self, ask: "ClassAsk") -> "PlanAnswer":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.plan_change(self, ask)

    def implement_change(self, ask: "ChangeAsk") -> "Implemented":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.implement_change(self, ask)

    def track_loop(self, ask: "TrackQuery") -> "TrackAnswer":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.track_loop(self, ask)

    def choose(self, ask: "ChooseAsk") -> "LabAnswer":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.choose(self, ask)

    def review(self, ask: "ReviewQuery") -> "ReviewAnswer":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.review(self, ask)

    def remember(self, ask: "RememberAsk") -> "Remembered":
        from habitat_control.shell import lab_stack_harness

        return lab_stack_harness.remember(self, ask)

    def record_verification(self, log: Log) -> None:
        """Design note 150 §9 (B150.42): the run's verification map, stored through the
        `Reports` port when a learning loop ends, where the workspace has a policy."""
        constitution = self.settings.root / self.settings.workspace.habitat.constitution
        reports = self.reports if self.reports is not None else self.record().reports
        record_map(reports, self.run_id, log, self.archives().read, constitution)

    # --- The plan ------------------------------------------------------------------------

    def stores(self) -> dict[str, str]:
        environment = environment_of(self)
        teams = {
            d: [t.front, *(r.agent for r in t.roles if r.agent != t.front)]
            for d, t in self.settings.workspace.org.teams.items()
        }
        return stores_of(environment.agents, teams)

    def plan(self) -> Plan:
        settings = self.settings
        stores = self.stores()
        baseline = self._baseline_config(stores)
        workspace = settings.workspace
        options = workspace.models.options.get(settings.profile, {})
        owner = manifest(settings, next(iter(stores)))
        with self.connect() as http:
            coverage = self._coverage(http, stores)
        return Plan(
            baseline=baseline,
            panel=(),
            profile=settings.profile,
            publishable=False,
            models={},
            options={name: route.model for name, route in options.items()},
            relative={},
            sealed_tasks={},
            measure_sample=None,
            measure_repeats=1,
            prices=workspace.prices.retrieved if workspace.prices else None,
            option_settings={
                name: OptionSettings(
                    backend=route.backend,
                    model=route.model,
                    reasoning=route.reasoning_effort,
                    temperature=route.temperature,
                    context_window=route.context_window,
                    # Design note 144 §3: the option's card for the shortlist.
                    thinking_budget=route.thinking_budget,
                    max_tokens=route.max_tokens,
                )
                for name, route in options.items()
            },
            start_label=self.start_label(owner),
            lab_runner_model=self.lab_runner_model(),
            stores=stores,
            coverage=coverage,
        )

    def _baseline_config(self, stores: Mapping[str, str]) -> LabConfig:
        """Every agent's pieces: the baseline condition's version's own (its frozen
        artefacts), else each agent's active ones in this run."""
        chosen = self.spec.baseline
        if chosen is not None:
            try:
                # Design note 154 §7 (B154.13): the version the experiment is pinned to.
                version = pinned_version(
                    baselines_log(self.settings), chosen.lineage, self.pinned_number()
                )
            except Exception:
                version = None
            if version is not None:
                agents = version.content.configuration.agents
                if all(a in agents for a in stores):
                    return LabConfig(
                        agents={
                            a: AgentPieces(context=agents[a].context, harness=agents[a].harness)
                            for a in stores
                        }
                    )
        found: dict[str, AgentPieces] = {}
        store = self.store()
        with self.connect() as http:
            for agent in stores:
                context = resolve_context(self.settings, self.services, store, agent, http)
                harness = resolve_harness(self.settings, self.services, store, agent, http)
                assert context is not None
                from habitat_core.context import context_id
                from habitat_core.harness import profile_id

                found[agent] = AgentPieces(
                    context=context_id(context),
                    harness=profile_id(harness) if harness is not None else None,
                )
        return LabConfig(agents=found)

    def pinned_number(self) -> int | None:
        """Design note 154 §7: the version of the baseline condition's run among the sources
        (the pinned one once the first loop has started); none: the current version."""
        run = next((s for s in self.sources if s.startswith("baseline-")), None)
        if run is None:
            return None
        _, _, number = run.rpartition("-v")
        return int(number) if number.isdigit() else None

    def baseline_kept(self) -> BaselineKept | None:
        """Design note 154 §7 (B154.13): the version this experiment keeps, when the
        workspace's content now differs from it; none when it does not, or when it cannot be
        compared (said, never a failure of the loop)."""
        chosen = self.spec.baseline
        number = self.pinned_number()
        run = next((s for s in self.sources if s.startswith("baseline-")), None)
        if chosen is None or number is None or run is None:
            return None
        try:
            version = pinned_version(baselines_log(self.settings), chosen.lineage, number)
            observed = current_content(self.settings, self.services, self.connect)
        except (BaselineError, EpisodeError, httpx.HTTPError) as error:
            self.progress(f"the baseline condition was not compared with the workspace: {error}")
            return None
        return kept_baseline(chosen.lineage, number, run, version.content, observed)

    def layout(self, http: httpx.Client, name: str) -> tuple[Journey, ...]:
        """A layout's journeys, from the env runtime, in its scenarios' order."""
        environment = environment_of(self)
        assert environment.process is not None
        url = f"{self.services.services['env'].url}/departments/{environment.process}"
        listed = service_answer(
            http.get(f"{url}/journeys/listing", params={"layout": name}),
            f"listing the {name} layout",
        ).json()
        return tuple(
            fetch_journey(self.services, environment.process, str(t["id"]), self.connect)
            for t in listed["tasks"]
        )

    def _coverage(self, http: httpx.Client, stores: Mapping[str, str]):  # type: ignore[no-untyped-def]
        """B143.8: what the scenarios' layout exercises of each agent's processes."""
        try:
            laid = {name: self.layout(http, name) for name in (SCENARIOS, EVALUATION)}
        except (EpisodeError, httpx.HTTPError):
            return None
        views = department_views(http, self.services)
        teams = self.settings.workspace.org.teams
        holdings: dict[str, tuple[str, tuple[str, ...]]] = {}
        for agent, store in stores.items():
            crew = teams.get(store)
            role = crew.role(agent) if crew is not None else None
            if role is not None:
                holds = tuple(role.processes)
            else:
                view = views.get(store)
                holds = tuple(p.label for p in view.processes) if view is not None else ()
            holdings[agent] = (store, holds)

        def as_layout(journeys: Sequence[Journey]) -> tuple[LayoutJourney, ...]:
            return tuple(
                LayoutJourney(
                    scenario=j.template, journey=j.id,
                    visits=tuple(
                        LayoutVisit(store=s.company, task=s.task.split("~", 1)[0],
                                    processes=s.processes)
                        for s in j.steps
                    ),
                )
                for j in journeys
            )  # fmt: skip

        return layout_coverage(as_layout(laid[SCENARIOS]), as_layout(laid[EVALUATION]), holdings)

    # --- The start and the chain's record -------------------------------------------------

    def start_record(self, plan: Plan) -> StartRecord:
        """A loop's start: the chain's last run of the processes (its last loop's run after an
        adoption, else that loop's start), else the baseline condition's run."""
        for source in self.sources:
            log = self.log_of(source)
            played = [e.payload for e in log if isinstance(e.payload, ScenariosRan)]
            if source.startswith("exp-") and played:
                final = source_record(log)
                assert final is not None
                return StartRecord(
                    journeys=final.journeys, config=final.config, source=source,
                    plays=plays_of(log, final.purpose), reference=reference_of(log),
                )  # fmt: skip
            if source.startswith("baseline-"):
                journeys = self.recorded_journeys(source, log)
                if journeys:
                    return StartRecord(journeys=journeys, config=plan.baseline, source=source)
        raise StepFailedError(
            "no run of the processes to start from: the baseline condition has not been "
            "measured (design note 143)",
            SpendTotal(),
        )

    def recorded_journeys(self, run: str, log: Sequence[object]) -> tuple[JourneyRecord, ...]:
        """A run's journeys of the scenarios' layout as records: each JourneyCompleted with
        its JourneyStarted, each visit's archive read for its grade, seats and turn."""
        found = {r.scenario: r for r in self._journey_records(run, log)}
        return tuple(found[s] for s in sorted(found, key=scenario_order))

    def _journey_records(
        self, run: str, log: Sequence[object], prefix: str = ""
    ) -> tuple[JourneyRecord, ...]:
        """Each journey `run` completed whose episodes all carry `prefix`, in the order they
        completed, every visit read from its archive; a journey with a visit not archived is
        left out."""
        started: dict[str, JourneyStarted] = {}
        completed: list[JourneyCompleted] = []
        graded: dict[str, str] = {}
        for envelope in log:
            payload = envelope.payload  # type: ignore[attr-defined]
            if isinstance(payload, JourneyStarted):
                started[payload.journey] = payload
            elif isinstance(payload, JourneyCompleted):
                if all(e.startswith(prefix) for e in payload.episodes):
                    completed.append(payload)
            elif isinstance(payload, EpisodeGraded):
                graded[payload.episode_id] = payload.trajectory
        trajectories = self.archives(run)
        found: list[JourneyRecord] = []
        for done in completed:
            start = started.get(done.journey)
            if start is None or not done.episodes:
                continue
            visits: list[VisitRecord] = []
            for step, episode in zip(start.steps, done.episodes, strict=False):
                digest = graded.get(episode)
                archive = trajectories.read(digest) if digest else None
                if archive is None:
                    continue
                visits.append(visit_record(archive, str(step["company"]), str(step["agent"]), run))
            if len(visits) == len(start.steps):
                found.append(
                    JourneyRecord(
                        scenario=start.template, journey=done.journey, outcome=done.outcome,
                        visits=tuple(visits), seconds=done.seconds,
                    )
                )  # fmt: skip
        return tuple(found)

    def completed_journeys(self, work: str) -> dict[str, JourneyRecord]:
        """Design note 154 §7 (B154.12): the journeys this run already completed under
        `work`, by journey id: a resumed run of the processes plays only the others. A journey
        cut between two visits has no completion and is played again whole (B154.15)."""
        log = self.store().read()
        return {r.journey: r for r in self._journey_records(self.run_id, log, f"{work}-")}

    def loop_history(self) -> tuple[AgentLoopFinished, ...]:
        """The chain's earlier loops' ends, first to last."""
        found: list[AgentLoopFinished] = []
        for source in reversed(self.sources):
            if not source.startswith("exp-"):
                continue
            log = self.log_of(source)
            found.extend(e.payload for e in log if isinstance(e.payload, AgentLoopFinished))
        return tuple(found)

    def chain_logs(self) -> tuple[tuple[str, Log], ...]:
        """Design note 144 §1: the chain's earlier runs' logs, newest first."""
        return tuple(
            (source, self.log_of(source)) for source in self.sources if source.startswith("exp-")
        )

    def memory(self) -> MemoryUpdated | None:
        """Design note 144 §1: the experiment memory as the chain's latest loop left it."""
        return latest_memory(self.chain_logs())

    def chain_stopped(self) -> ChainStopped | None:
        """Design note 144 §6: the stop an earlier run of the chain recorded, if any."""
        return earlier_stop(self.chain_logs())

    # --- Runs of the processes ----------------------------------------------------------

    def pieces(self, config: LabConfig) -> dict[str, Pieces]:
        store = artefact_store(self.settings)
        return {
            agent: Pieces(
                context=get_context(store, p.context),
                profile=get_profile(store, p.harness) if p.harness else None,
                option=p.option,
            )
            for agent, p in config.agents.items()
        }

    def processes(
        self, config: LabConfig, layout: str, work: str, only: Sequence[str] | None = None
    ) -> ProcessesPlayed:
        """B143.9, B143.14: every scenario of `layout` once with `config`, the journeys in
        parallel, each visit by its store's agent or team on the configuration's pieces.
        Design note 162 (B162.12): with `only`, the named scenarios' journeys and no other,
        each keeping its number in the layout."""
        started = self.settings.clock()
        environment = environment_of(self)
        with self.connect() as http:
            journeys = self.layout(http, layout)
        numbered = [
            (number, journey) for number, journey in enumerate(journeys)
            if only is None or journey.template in only
        ]  # fmt: skip
        given = self.pieces(config)
        tag = uuid.uuid4().hex[:6]
        # B154.12: a resumed run of the processes keeps the journeys it completed.
        kept = self.completed_journeys(work)
        if kept:
            self.progress(
                f"{work}: {len(kept)} of {len(journeys)} journeys completed before, kept; "
                "playing the others"
            )

        def one(numbered: tuple[int, Journey]) -> JourneyRecord:
            number, journey = numbered
            if journey.id in kept:
                return kept[journey.id]
            played = retrying(
                lambda: run_journey(
                    self.settings, self.services, journey, environment.agents,
                    run_id=self.run_id, seed=0, client=self.client, meter_work=work,
                    episode_id=f"{work}-{number}-{journey.template}-{tag}", pieces=given,
                    overrides=QUARANTINED,
                ),
                notify=self.progress,
            )  # fmt: skip
            visits: list[VisitRecord] = []
            for step, finished in zip(journey.steps, played.steps, strict=True):
                archive = self.archives().read(finished.trajectory)
                assert archive is not None
                visits.append(
                    visit_record(archive, step.company, environment.agents[step.company],
                                 self.run_id)
                )  # fmt: skip
            return JourneyRecord(
                scenario=journey.template, journey=journey.id, outcome=played.outcome,
                visits=tuple(visits), seconds=played.seconds,
            )  # fmt: skip

        before = self.episodes_spend()
        try:
            with ThreadPoolExecutor(max_workers=len(numbered) or 1) as pool:
                records = tuple(pool.map(one, numbered))
        except EpisodeError as error:
            raise self._failed(error, before, work, Units(works=(work,))) from error
        return ProcessesPlayed(
            journeys=records,
            seconds=round(self.settings.clock() - started, 3),
            episodes=sum(len(r.visits) for r in records),
            spend=self.metered(Units(works=(work,))) or SpendTotal(),
        )

    def identity_parts(self) -> Mapping[str, str]:
        """Design note 169, part 3 (B169.8): the stack's services report no version of their
        tools, policy, customer, simulation or grader, and the record holds no snapshot or
        dependency digest of a play: only the environment is named. Every other part is
        unknown, so no recorded play stands in for an assignment."""
        return {"environment": environment_of(self).id}

    def replay_visits(
        self,
        configs: Sequence[LabConfig],
        targets: Sequence[VisitTarget],
        replays: int,
        work: str,
        first: int = 1,
    ) -> tuple[tuple[tuple[VisitRecord, ...], ...], ...]:
        """Design note 156 §3: each target visit played alone `replays` times with each of
        `configs`; the customer reads the hand-over notes the target's play recorded before it,
        and its seed is the replay's number, the same in every config. Design note 158 §6
        (B158.20): every target's replays in one pool, a target's all at once as before and at
        most `REPLAYS_AT_ONCE` beyond that (D15's limit when a configuration's agent runs a
        plugin); a survey's target has no journey and no notes. Design note 169 (B169.7): the
        replays are the replicates from `first`, each its customer's seed."""
        environment = environment_of(self)
        given = [self.pieces(c) for c in configs]
        rooms = titles(self.settings)
        tag = uuid.uuid4().hex[:6]
        logs: dict[str, Sequence[object]] = {}
        notes: list[str] = []
        for target in targets:
            if not target.journey:
                notes.append("")
                continue
            if target.run not in logs:
                logs[target.run] = self.log_of(target.run)
            notes.append(visit_notes(logs[target.run], target, rooms))

        # A survey target by its place in `targets`: a task id may hold `[`, `|` or `:`.
        places = [
            f"{SURVEY}{t}" if target.scenario == SURVEY else f"{target.scenario}-{target.visit}"
            for t, target in enumerate(targets)
        ]
        # Design note 159 §8 (B159.7, B159.8): a replay graded under this work before is kept.
        kept = self._replayed(work, {place: targets[t] for t, place in enumerate(places)})
        if kept:
            self.progress(f"{work}: {len(kept)} replays graded before, kept; playing the others")

        def one(arm: tuple[int, int, int]) -> VisitRecord:
            t, c, n = arm
            target = targets[t]
            agent = environment.agents[target.store]
            place = places[t]
            if (c, place, n) in kept:
                return kept[c, place, n]
            finished = retrying(
                lambda: run_visit(
                    self.settings, self.services, target.store, target.task, agent,
                    run_id=self.run_id, seed=n, client=self.client, meter_work=work,
                    episode_id=replay_episode(work, c, place, n, tag),
                    journey_id=target.journey or None, notes=notes[t], pieces=given[c],
                    overrides=QUARANTINED,
                ),
                notify=self.progress,
            )  # fmt: skip
            archive = self.archives().read(finished.trajectory)
            assert archive is not None
            return visit_record(archive, target.store, agent, self.run_id)

        agents = {environment.agents[t.store] for t in targets}
        with_plugins = [any(sandboxed(pieces.get(a)) for a in agents) for pieces in given]
        arms, per_target = replay_arms(with_plugins, replays, first)
        every = [(t, c, n) for t in range(len(targets)) for c, n in arms]
        at_once = (
            per_target
            if any(with_plugins)
            else min(len(every), max(per_target, REPLAYS_AT_ONCE)) or 1
        )
        before = self.episodes_spend()
        try:
            with ThreadPoolExecutor(max_workers=at_once) as pool:
                played = dict(zip(every, pool.map(one, every), strict=True))
        except EpisodeError as error:
            raise self._failed(error, before, work, Units(works=(work,))) from error
        return tuple(
            tuple(
                tuple(played[t, c, n] for n in range(first, first + replays))
                for t in range(len(targets))
            )
            for c in range(len(configs))
        )

    def _replayed(
        self, work: str, targets: Mapping[str, VisitTarget]
    ) -> dict[tuple[int, str, int], VisitRecord]:
        """Design note 159 §8 (B159.7): the replays this run graded under `work`, by arm, place
        and number: the first grade of each, its visit read from its archive."""
        environment = environment_of(self)
        found: dict[tuple[int, str, int], VisitRecord] = {}
        archives = self.archives()
        for envelope in self.store().read():
            payload = envelope.payload
            if not isinstance(payload, EpisodeGraded):
                continue
            key = replay_key(payload.episode_id, work)
            if key is None or key in found or key[1] not in targets:
                continue
            archive = archives.read(payload.trajectory)
            if archive is not None:
                target = targets[key[1]]
                found[key] = visit_record(
                    archive, target.store, environment.agents[target.store], self.run_id
                )
        return found

    def transferred(self, visit: VisitRecord) -> bool:
        """Design note 173 (B173.12): whether a recorded visit's play called a tool that hands
        the customer over (to a person or another agent), read from its archive."""
        for envelope in self.log_of(visit.run):
            payload = envelope.payload
            if isinstance(payload, EpisodeGraded) and payload.episode_id == visit.episode:
                archive = self.archives().read(payload.trajectory)
                return archive is not None and any(
                    isinstance(turn, ToolCall) and turn.side == "agent" and is_handoff(turn.name)
                    for turn in archive.record.transcript
                )
        return False

    # --- Design note 158: the survey and the leak list ---------------------------------

    def survey_tasks(self, agent: str, store: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Design note 158 §2 (B158.7): the store's train tasks, and those the survey leaves
        out: the evaluation layout's tasks at the store, and any the split lock holds outside
        its train split. The runtime never lists the test split."""
        del agent  # a class's agent is seated alone at `store`
        lock = split_lock(self.settings)
        with self.connect() as http:
            url = f"{self.services.services['env'].url}/departments/{store}/tasks"
            listed = service_answer(
                http.get(url, params={"split": "train"}), f"listing {store}'s train tasks"
            ).json()
            evaluation = self.layout(http, EVALUATION)
        train = tuple(str(t["id"]) for t in listed["tasks"])
        locked = (
            set(open_tasks(lock, store, "train"))
            if lock is not None and store in lock.departments
            else None
        )
        left_out = {s.task for j in evaluation for s in j.steps if s.company == store}
        if locked is not None:
            left_out.update(t for t in train if t not in locked)
        return train, tuple(sorted(left_out))

    # --- Design note 159, the open items: partitions and the record's measurements ----------

    def partitioned(self) -> bool:
        """Whether the record holds partitions: the Postgres store's does (note 159 §2); a
        files store's has none, and then a class is split by note 158 §8's two draws."""
        return on_postgres(self.settings.environ)

    def assign_partitions(self, stores: Sequence[str], seed: int) -> None:
        """B159.46 (B159.30): each of `stores`' train tasks with no partition is drawn into
        learning or held out by `seed`, recorded by control as one `PartitionsAssigned` in the
        environment's own log; the train tasks are the split lock's, as `habitat partitions
        assign` takes them, else those the env runtime lists. Nothing on a files store."""
        if not self.partitioned():
            return
        from habitat_control.shell.pg import database_of
        from habitat_control.shell.pg.dataset import assign_partitions

        lock = split_lock(self.settings)
        subjects: dict[str, tuple[str, ...]] = {}
        for store in stores:
            locked = open_tasks(lock, store, "train") if lock is not None else ()
            subjects[store] = locked or self.survey_tasks("", store)[0]
        added = assign_partitions(
            self.record(), database_of({**os.environ, **self.settings.environ}), subjects, seed
        )
        if added:
            self.progress(
                f"partitions: {len(added)} train tasks of {', '.join(stores)} drawn into "
                f"learning and held out (seed {seed})"
            )

    def partitions(self, agent: str, store: str) -> Mapping[str, str]:
        """B159.46: the partition of each of `store`'s tasks that has one; none on a files
        store."""
        del agent  # a class's agent is seated alone at `store`
        if not self.partitioned():
            return {}
        from habitat_control.shell.pg import database_of
        from habitat_control.shell.pg.dataset import partitions

        database = database_of({**os.environ, **self.settings.environ})
        return {
            p.subject: p.part
            for p in partitions(database)
            if p.department == store and p.subject_kind == "task"
        }

    def recorded_measurements(self) -> tuple[RecordedMeasurements, ...]:
        """B159.48: what the first learning loop of each experiment in the record measured of
        its start, the run that changed last first, this run left out. Its reference is the
        longest among the first loop's and those of its later loops that began a check of the
        processes (B162.25); any other later loop only copies its chain's. One log is read
        for each loop of each experiment, once a run."""
        if self._measured is None:
            runs = self.record().runs
            first: dict[str, tuple[int, str]] = {}
            loops: dict[str, list[str]] = {}
            for row in runs.experiments():
                if row.part != "loop":
                    continue
                loops.setdefault(row.experiment, []).append(row.run)
                if row.experiment not in first or row.position < first[row.experiment][0]:
                    first[row.experiment] = (row.position, row.run)
            later = {
                run: [name for name in loops[experiment] if name not in (run, self.run_id)]
                for experiment, (_, run) in first.items()
            }
            wanted = set(later) - {self.run_id}
            of = {run: experiment for experiment, (_, run) in first.items()}

            def whole(name: str) -> RecordedMeasurements | None:
                log = self.log_of(name)
                found = measurements_of(name, log)
                if found is None:
                    return None
                rest = [(run, self.log_of(run)) for run in later[name]]
                # Design note 166, part 5 (B166.31): the experiment's results as precedents,
                # each with the state its checks left it in, read from every loop's log.
                payloads = [e.payload for each in (log, *(r for _, r in rest)) for e in each]
                return dataclasses.replace(
                    with_check_reference(found, rest), experiment=of[name],
                    precedents=precedents_of(payloads),
                )  # fmt: skip

            measured = (whole(name) for name in runs.names() if name in wanted)
            self._measured = tuple(m for m in measured if m is not None)
        return self._measured

    def survey_visits(
        self, config: LabConfig, agent: str, store: str, tasks: Sequence[str], work: str
    ) -> tuple[VisitRecord, ...]:
        """Design note 158 §2 (B158.7, B158.8): each of `tasks` played alone once at `store`
        on `config`'s pieces, all at once (D15's limit when the agent runs a plugin), seed 0,
        no journey and no hand-over notes; a resumed run keeps each visit it graded under
        `work` before and plays only the others."""
        given = self.pieces(config)
        kept = self._surveyed(work, store, agent)
        if kept:
            self.progress(f"{work}: {len(kept)} of {len(tasks)} visits played before, kept")
        tag = uuid.uuid4().hex[:6]

        def one(numbered: tuple[int, str]) -> VisitRecord:
            # By its number: a task id may hold `[`, `|` or `:`.
            number, task = numbered
            if task in kept:
                return kept[task]
            finished = retrying(
                lambda: run_visit(
                    self.settings, self.services, store, task, agent, run_id=self.run_id,
                    seed=0, client=self.client, meter_work=work,
                    episode_id=f"{work}-{number}-{tag}", pieces=given, overrides=QUARANTINED,
                ),
                notify=self.progress,
            )  # fmt: skip
            archive = self.archives().read(finished.trajectory)
            assert archive is not None
            return visit_record(archive, store, agent, self.run_id)

        at_once = SANDBOX_WORKERS if sandboxed(given.get(agent)) else len(tasks) or 1
        before = self.episodes_spend()
        try:
            with ThreadPoolExecutor(max_workers=at_once) as pool:
                return tuple(pool.map(one, enumerate(tasks)))
        except EpisodeError as error:
            raise self._failed(error, before, work, Units(works=(work,))) from error

    def _surveyed(self, work: str, store: str, agent: str) -> dict[str, VisitRecord]:
        """The visits this run graded under `work`, by task: its first grade of each."""
        found: dict[str, VisitRecord] = {}
        archives = self.archives()
        for envelope in self.store().read():
            payload = envelope.payload
            if isinstance(payload, EpisodeGraded) and payload.episode_id.startswith(f"{work}-"):
                archive = archives.read(payload.trajectory)
                if archive is not None and archive.record.task.id not in found:
                    found[archive.record.task.id] = visit_record(archive, store, agent, self.run_id)
        return found

    def leak_texts(self, visits: Sequence[VisitRecord]) -> tuple[tuple[str, ...], str]:
        """Design note 158 §5 (B158.6): the learning tasks' own words, from each visit's
        record (every message, every tool call's arguments, every tool's result); and the
        words every task of the department shares, its policy and its tools' schemas."""
        archives = _Archives(self)
        texts: list[str] = []
        stores: set[str] = set()
        for visit in visits:
            archive = archives.of(visit.run, visit.episode)
            if archive is None:
                continue
            stores.add(visit.store)
            for turn in archive.record.transcript:
                if isinstance(turn, ToolCall):
                    texts.append(json.dumps(turn.arguments))
                else:
                    texts.append(turn.content)
        with self.connect() as http:
            views = department_views(http, self.services)
        allowed = "\n".join(
            "\n".join((views[s].policy, *(t.model_dump_json() for t in views[s].tools)))
            for s in sorted(stores)
            if s in views
        )
        return tuple(texts), allowed

    # --- One agent ---------------------------------------------------------------------

    def for_agent(self, agent: str, store: str) -> "ScenariosStackExecutor":
        """The executor scoped to one agent: its learners, its screens and its registry read
        the spec as one agent's at its store (a seat of a team plays inside its team)."""
        teams = self.settings.workspace.org.teams
        scoped = self.spec.model_copy(
            update={"agent": agent, "departments": (store,), "team": store in teams}
        )
        return dataclasses.replace(self, spec=scoped)

    def canaries(self, journeys: Sequence[JourneyRecord]) -> tuple[ScreenPoint, ...]:
        """Decision 22, as design note 144 §4d (B144.12) extends it: the agent's decisions
        that went right in `journeys` (the loop's start), then in the experiment's earlier
        runs of the processes, latest first (`earlier_processes`): in each, every successful
        write of its own the judge classes as expected, then the last reply of each passed
        visit in which it made none. Each decision once (`point_key`); no further run is read
        once `MAX_CANARIES` are found."""
        found: list[ScreenPoint] = []
        seen: set[str] = set()
        archives = _Archives(self)
        with self.connect() as http:
            views = department_views(http, self.services)
            for played in (journeys, *self.earlier_processes()):
                if len(found) >= MAX_CANARIES:
                    break
                for point in self._right_decisions(http, views, played, archives):
                    if point_key(point) not in seen:
                        seen.add(point_key(point))
                        found.append(point)
        return tuple(found)

    def guard_candidates(self, visits: Sequence[VisitRecord]) -> tuple[ScreenPoint, ...]:
        """Design note 166 (B166.2, B166.3): the agent's right decisions in visits it passed
        (decision 22's reading, `_right_decisions`): every successful write of its own the
        judge classes as expected, then the last reply of each visit in which it made none.
        Each visit is read alone, so a point names no journey."""
        played = tuple(
            JourneyRecord(scenario="", journey="", outcome=v.outcome, visits=(v,))
            for v in visits
            if v.outcome == "pass"
        )
        with self.connect() as http:
            views = department_views(http, self.services)
            found = self._right_decisions(http, views, played, _Archives(self))
        return tuple(p.model_copy(update={"journey": None, "visit": None}) for p in found)

    def earlier_processes(self) -> Iterator[tuple[JourneyRecord, ...]]:
        """Design note 144 §4d: the experiment's earlier runs of the processes on the
        scenarios' layout, latest first: each chain run's `ScenariosRan` records but its
        checkpoint (the evaluation layout, which no decision reads), latest first, then the
        baseline condition's run: the newest version's, which the experiment's first loop
        started from, never an older version's. Read lazily, so canaries enough stop the
        reading."""
        baseline_read = False
        for source in self.sources:
            if source.startswith("baseline-") and baseline_read:
                continue
            log = self.log_of(source)
            if source.startswith("exp-"):
                played = [e.payload for e in log if isinstance(e.payload, ScenariosRan)]
                for record in reversed(played):
                    if record.purpose != "checkpoint":
                        yield record.journeys
            elif source.startswith("baseline-"):
                baseline_read = True
                journeys = self.recorded_journeys(source, log)
                if journeys:
                    yield journeys

    def _right_decisions(
        self,
        http: httpx.Client,
        views: Mapping[str, DepartmentView],
        journeys: Sequence[JourneyRecord],
        archives: "_Archives",
    ) -> tuple[ScreenPoint, ...]:
        """Decision 22: the agent's decisions that went right in one run's `journeys`: each
        successful write of its own the judge classes as expected, then the last reply of
        each passed visit in which it made none."""
        agent = self.spec.agent
        found: list[ScreenPoint] = []
        kept: list[ScreenPoint] = []
        for journey in journeys:
            for number, visit in enumerate(journey.visits):
                if agent not in visit.agents:
                    continue
                archive = archives.of(visit.run, visit.episode)
                if archive is None:
                    continue
                view = views.get(visit.store)
                writes: set[str] = (
                    {t.name for t in view.tools if t.kind == "write"} if view else set()
                )
                mine = self._expected_writes(http, archive, visit, agent, writes)
                for index, number_ in mine:
                    found.append(self._point(visit, journey, number, index, number_,
                                             "decisive_write", agent, archive))  # fmt: skip
                if not mine and visit.outcome == "pass":
                    last = self._last_reply(archive, agent)
                    if last is not None:
                        kept.append(self._point(visit, journey, number, last[0], last[1],
                                                "kept", agent, archive))  # fmt: skip
        return (*found, *kept)

    def _point(
        self,
        visit: VisitRecord,
        journey: JourneyRecord,
        number: int,
        index: int,
        action: int,
        kind: str,
        agent: str,
        archive: EpisodeArchive,
    ) -> ScreenPoint:
        turn = archive.record.transcript[index]
        tool = turn.name if isinstance(turn, ToolCall) else None
        text = (
            f"decided at action {action}: {tool}, an expected write"
            if kind == "decisive_write"
            else f"kept the customer at action {action}: its last reply"
        )
        return ScreenPoint(
            episode=visit.episode, department=visit.store, task_id=visit.task, seed=0,
            turn=LocatedTurn(kind=kind, action=action, turn=index,  # type: ignore[arg-type]
                             seat=seat_at(archive.record, index), tool=tool, text=text),
            failure=False, run=visit.run, journey=journey.journey, visit=number, agent=agent,
        )  # fmt: skip

    def _mine(self, archive: EpisodeArchive, index: int, agent: str, visit: VisitRecord) -> bool:
        seat = seat_at(archive.record, index)
        return seat == agent if seat is not None else visit.agent == agent

    def _expected_writes(
        self,
        http: httpx.Client,
        archive: EpisodeArchive,
        visit: VisitRecord,
        agent: str,
        writes: set[str],
    ) -> list[tuple[int, int]]:
        transcript = archive.record.transcript
        numbers = {index: n for n, index in enumerate(agent_actions(transcript), start=1)}
        grader = self.services.services["grader"].url
        found: list[tuple[int, int]] = []
        for index, number in numbers.items():
            turn = transcript[index]
            if not isinstance(turn, ToolCall) or turn.name not in writes:
                continue
            if not self._mine(archive, index, agent, visit):
                continue
            answered = result_after(transcript, index)
            if answered is None or answered[1].error:
                continue
            proposed = ActionCall(name=turn.name, arguments=dict(turn.arguments))
            request = ActionJudgeRequest(
                department=visit.store, task_id=visit.task,
                action=ProposedAction(kind="calls", calls=(proposed,)),
            )  # fmt: skip
            judged = Judged.model_validate(
                service_answer(
                    http.post(f"{grader}/actions/judge", json=request.model_dump(mode="json")),
                    "the grader's judge",
                ).json()
            )
            if judged.judged == "expected_write":
                found.append((index, number))
        return found

    def _last_reply(self, archive: EpisodeArchive, agent: str) -> tuple[int, int] | None:
        transcript = archive.record.transcript
        numbered = list(enumerate(agent_actions(transcript), start=1))
        for number, index in reversed(numbered):
            turn = transcript[index]
            if isinstance(turn, Message) and turn.role == "agent":
                seat = seat_at(archive.record, index)
                if seat is None or seat == agent:
                    return index, number
        return None

    def visit_turns(self, visit: VisitRecord) -> tuple[str, ...]:
        """Design note 144 §10 (B144.37): a failed visit's turns before its located decision,
        read from its archive, for the planner's dossier; none without an archive."""
        if visit.failure is None:
            return ()
        archive = self.archive_of(visit.run, visit.episode)
        if archive is None:
            return ()
        return turns_before(archive.record.transcript, visit.failure.turn.turn)

    def diagnosed_from(
        self,
        journeys: Sequence[JourneyRecord],
        config: LabConfig,
        points: Sequence[ScreenPoint],
    ) -> Diagnosed:
        """The agent's visits as its learners read a diagnosis: each visit it took part in as
        a run, its failed visits as failures with their clusters and located turns, its passed
        ones as passes (design note 143 §4: no separate diagnosis runs)."""
        agent = self.spec.agent
        reward = reward_policy(self.settings)
        runs: list[PanelRun] = []
        failures: list[JobResult] = []
        passes: list[JobResult] = []
        turns: dict[str, LocatedTurn] = {}
        recorded: list[Recorded] = []
        mined: list[Failure] = []
        with self.connect() as http:
            _, writes = self._writes(http)
        for journey in journeys:
            for visit in journey.visits:
                if agent not in visit.agents:
                    continue
                archive = self.archive_of(visit.run, visit.episode)
                if archive is None:
                    continue
                runs.append(
                    PanelRun(
                        department=visit.store, task_id=visit.task, seed=0,
                        passed=visit.outcome == "pass",
                        graded=visit.outcome in ("pass", "fail"), tokens=visit.tokens,
                        seconds=visit.seconds or 0.0, episode_id=visit.episode,
                    )
                )  # fmt: skip
                result = self._job_result(archive, config, reward)
                recorded.append(
                    Recorded(
                        episode=archive.episode_id,
                        task=f"{visit.store}/{visit.task}",
                        passed=visit.outcome == "pass",
                        transcript=tuple(archive.record.transcript),
                    )
                )
                mine = visit.failure is not None and visit.failure.agent == agent
                if visit.outcome == "pass":
                    passes.append(result)
                elif visit.outcome == "fail" and mine:
                    assert visit.failure is not None
                    failures.append(result)
                    turns[archive.episode_id] = visit.failure.turn
                    grade = archive.grade
                    mined.append(
                        failure_from(
                            episode=archive.episode_id, split="train", department=visit.store,
                            task=visit.task, transcript=archive.record.transcript,
                            termination=archive.record.termination,
                            failed=tuple(c.name for c in grade.verdict.checks if not c.passed)
                            if grade.verdict else (),
                            diff_paths=tuple(d.path for d in grade.diff), writes=writes,
                            handed_off=result.handed_off,
                        )
                    )  # fmt: skip
        found = clusters(mined)
        with self.connect() as http:
            tools, _ = self._writes(http)
        self._diagnosed[config_key(config)] = (tuple(recorded), found, tools)
        return Diagnosed(
            runs=tuple(runs),
            clusters=tuple(
                DiagnosedCluster(
                    signature=c.id,
                    surface=route(c).replace("_", " "),
                    support=len(c.episodes),
                    tasks=c.tasks,
                    episodes=c.episodes,
                )
                for c in found
            ),
            spend=SpendTotal(),
            failures=tuple(failures),
            passes=tuple(passes),
            turns=turns,
            points=tuple(points),
        )


class _Archives:
    """Episodes' archives by run, each run's log read once for its graded episodes' digests:
    canaries from every run read many visits of the same runs (design note 144 §4d)."""

    def __init__(self, executor: StackExecutor) -> None:
        self.executor = executor
        self.digests: dict[str, dict[str, str]] = {}

    def of(self, run: str, episode: str) -> EpisodeArchive | None:
        if run == self.executor.run_id:
            return self.executor.archive_of(run, episode)
        if run not in self.digests:
            found: dict[str, str] = {}
            for envelope in self.executor.log_of(run):
                if isinstance(envelope.payload, EpisodeGraded):
                    # As `archive_of`: an episode's first graded event names its archive.
                    found.setdefault(envelope.payload.episode_id, envelope.payload.trajectory)
            self.digests[run] = found
        digest = self.digests[run].get(episode)
        return self.executor.archives(run).read(digest) if digest else None


def visit_record(archive: EpisodeArchive, store: str, agent: str, run: str) -> VisitRecord:
    """One visit as a run of the processes records it: its grade, its seats, its successful
    hand-overs, its misroute and its located failure (the seat whose decision it was, or the
    store's agent)."""
    record, grade = archive.record, archive.grade
    transcript = record.transcript
    handovers = 0
    for index, turn in enumerate(transcript):
        if isinstance(turn, ToolCall) and turn.side == "agent" and turn.name == HAND_OVER:
            answered = result_after(transcript, index)
            handovers += answered is not None and not answered[1].error
    turn = grade.turn
    failure = (
        VisitFailure(agent=turn.seat or agent, turn=turn)
        if grade.outcome == "fail" and turn is not None
        else None
    )
    usage = archive.summary.usage if archive.summary else ()
    return VisitRecord(
        store=store, task=record.task.id, agent=agent, episode=archive.episode_id, run=run,
        outcome=grade.outcome,  # type: ignore[arg-type]
        seconds=archive.seconds, seats=tuple(record.seats), handovers=handovers,
        misroutes=int(failure is not None and failure.turn.kind == "misroute"),  # type: ignore[comparison-overlap]
        failure=failure, tokens=sum(u.input_tokens + u.output_tokens for u in usage),
        # Design note 156 §2: an ending the seated agent owns.
        ending=record.termination if record.termination in ENDINGS else None,
    )  # fmt: skip


def sandboxed(pieces: Pieces | None) -> bool:
    """Design note 157, D15: whether an agent's pieces name a harness profile with plugins."""
    return (
        pieces is not None and pieces.profile is not None and bool(pieces.profile.settings.plugins)
    )


def replay_arms(
    with_plugins: Sequence[bool], replays: int, first: int = 1
) -> tuple[list[tuple[int, int]], int]:
    """Design note 157, D15: a target's replays as (configuration, replay number), and how
    many are in flight at once. All at once, unless a configuration's agent runs a plugin:
    then the configurations in turn, two pools of sandbox workers' worth at once, so the
    replays with and without the change play at the same load while each waits its turn for
    a worker (`sandbox_seat`). Design note 169 (B169.7): the numbers from `first`."""
    numbers = range(first, first + replays)
    if not any(with_plugins):
        arms = [(c, n) for c in range(len(with_plugins)) for n in numbers]
        return arms, len(arms) or 1
    arms = [(c, n) for n in numbers for c in range(len(with_plugins))]
    return arms, len(with_plugins) * SANDBOX_WORKERS


# Design note 157, B157.24: the experiment's runs of the processes and its visit replays are
# its own episodes in its quarantined run (note 025), so they clear a plugin as its screen does
# (note 053): a person approved it, or it passed its suite and climbed its ladder.
QUARANTINED: Mapping[str, object] = {"quarantined": True}


def visit_notes(log: Sequence[object], target: VisitTarget, rooms: Mapping[str, str]) -> str:
    """Design note 156 §3: the hand-over notes the customer read before `target`'s visit in
    the play that failed it: its journey's notes from the visits before, as `JourneyCompleted`
    recorded them; none before a journey's first visit or when the play is not on record."""
    companies: dict[str, tuple[str, ...]] = {}
    for envelope in log:
        payload = envelope.payload  # type: ignore[attr-defined]
        if isinstance(payload, JourneyStarted) and payload.journey == target.journey:
            companies[payload.journey] = tuple(str(s["company"]) for s in payload.steps)
        if (
            isinstance(payload, JourneyCompleted)
            and payload.journey == target.journey
            and target.episode in payload.episodes
        ):
            stores = companies.get(payload.journey, ())
            notes = list(zip(stores, payload.notes, strict=False))[: target.visit]
            return handover(notes, rooms)
    return ""


ORDER = ("shopping_trip", "cancelled_trip", "travel_abroad")


def scenario_order(scenario: str) -> tuple[int, str]:
    """The scenarios in note 127's order, any other after them by name."""
    return (ORDER.index(scenario) if scenario in ORDER else len(ORDER), scenario)
