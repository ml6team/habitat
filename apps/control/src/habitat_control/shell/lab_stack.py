"""The stack executor for layer experiments (design note 098): real episodes, learning rounds,
environment searches and the sealed measurement, through the services.

Every configuration plays the panel as named episodes in the experiment's quarantined run, so
a resumed run reuses what an interrupted attempt played (note 069's naming). Rounds run under
the incumbent's model option (note 099) and report their learners' usage (note 100). A
promotion is recorded as the gate's autonomous decision on the panel's evidence, then the
promotion, so the run's registry, its Timeline and its views show what the experiment kept.

Design note 103: with the run's meter in the settings, a step's spend is the meter's for its
work units (its round, its search, its panel's episodes, every attempt), the measurement's is
the grader's aggregate of its tagged calls, and a refused episode or a spent gateway budget
stops the step with what it spent.
"""

import contextlib
import difflib
import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.combination import combine_contexts, combine_profiles
from habitat_core.context import AgentContext, context_id
from habitat_core.domain import ToolSpec
from habitat_core.draws import uniform
from habitat_core.environment import EnvVariant, published_caveat
from habitat_core.episodes import GATEWAY_BUDGET_ERROR, HAND_OVER, EpisodeArchive, Usage
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    EpisodeAborted,
    EpisodeGraded,
    GateDecided,
    LabStepped,
    Log,
)
from habitat_core.gate import GatingRun, Reason, SealedEvidence, summarise
from habitat_core.gateway import budget_window, resolve_routes
from habitat_core.harness import HarnessProfile, profile_id
from habitat_core.improvers import GepaConfig, OptimizeAnythingConfig
from habitat_core.judging import closed
from habitat_core.lab import LabSpec, config_key, lab_state, panel_items
from habitat_core.lab_learning import (
    add_evidence,
    choose_targets,
    move_weights,
    reusable_episodes,
    target_rates,
    train_evidence,
)
from habitat_core.lab_types import (
    ActionClass,
    ChangeSurface,
    DiagnosedCluster,
    Innovation,
    LabConfig,
    LabLayer,
    LocatedTurn,
    OptionSettings,
    Paired,
    PanelItem,
    PanelRun,
    ScreenPoint,
    SpendTotal,
)
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    EpisodeMeasures,
    JobResult,
    LearnTask,
    PlanRequest,
    PlanResult,
    SearchBudget,
)
from habitat_core.phases import LoopRecord, loop_record, option_label
from habitat_core.plugins import Plugin, plugin_from_source, plugin_id
from habitat_core.prices import model_price, publishable, usage_price
from habitat_core.registry import active_artefact, registry
from habitat_core.reward import record_handed_off, training_reward
from habitat_core.screen import (
    ActionCall,
    ActionJudgeRequest,
    Judged,
    StepAnswer,
    answer_text,
    answers_at,
    calls_made,
    screen_points,
)
from habitat_core.triage import Process
from habitat_core.weakness import Cluster, Failure, clusters, failure_from, route
from habitat_core.workshop import Bundle
from habitat_core.workspace import AgentManifest, Price, Team

from habitat_control.core.registry import seed_promotion_of
from habitat_control.core.resume import graded_by_prefix, planned_prefix
from habitat_control.ports import ArchiveStore, EventStore, Stores
from habitat_control.shell.artefacts import get_context, get_profile
from habitat_control.shell.contexts import propose, propose_profile
from habitat_control.shell.environments import Searcher, adopt, improve_environment
from habitat_control.shell.gate import (
    agent_tasks,
    envelope_policy,
    gate_policy,
    request_sealed,
    reward_policy,
    sealed_request,
)
from habitat_control.shell.improve import (
    CODING_IMPROVER,
    ContextLearner,
    HarnessLearner,
    Round,
    Workshop,
    department_offers,
    improve_context,
    improve_harness,
    reflection_endpoint,
    searches_code,
    workshop_of,
)
from habitat_control.shell.jobs import Ledger, create_jobs_app, jobs_host, serving
from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    CombineAsk,
    Combined,
    Diagnosed,
    LoopAsk,
    Plan,
    Played,
    Proposal,
    ScreenAsk,
    Screened,
    StepFailedError,
    StepRequest,
    StepStoppedError,
    StopRule,
    VariantFound,
)
from habitat_control.shell.ladder import Recorded, RunnerLadder, climb
from habitat_control.shell.learners import RoundFailedError
from habitat_control.shell.meter import Units, episode_tag
from habitat_control.shell.offers import session_offers
from habitat_control.shell.pacing import SlotPools, episode_claim, run_paced_until, slot_pools
from habitat_control.shell.plugins import (
    load_plugins,
    propose_plugin,
    resolve_plugins,
    run_plugins,
    runner_url,
)
from habitat_control.shell.runner import (
    TRANSIENT_STATUS,
    BudgetSpentError,
    EpisodeError,
    Finished,
    MeterRefusedError,
    Settings,
    TransientError,
    agent_body,
    agent_models,
    archive_store,
    artefact_store,
    ensure_run,
    harness_info,
    manifest,
    prepare,
    resolve_context,
    resolve_harness,
    run_episode,
    split_lock,
    store_context,
    store_profile,
    stores_of,
    tagged,
)
from habitat_control.shell.screen_slots import Slots, ask_all, plugin_slots, sandbox_workers
from habitat_control.shell.services import Registry
from habitat_control.shell.variants import get_variant

LAB_GATE = Actor(kind="system", id="lab")
# Design note 102: the lab's rounds keep an equal child that costs 10% less (the margin is
# revisited once L0's calibration measures the noise of cost on a minibatch).
LAB_TIE_SAVING = 0.10
# The round a panel's episodes are recorded under, and their work unit on the meter (note 103).
PANEL_ROUND = "panel"
SEARCH_SUFFIX = "-search"
Progress = Callable[[str], None]
# Tokens of one episode by kind, for an option's price relative to the profile's route
# before the run has measured either: uncached input, cached input, output (M2b's estimate:
# 150,000 input tokens, 80% cached, and 24,000 output tokens with thinking).
TOKEN_MIX = (30_000, 120_000, 24_000)
# Design note 103 (B103.16), an assumed call size until runs measure it: a simulated person
# reads one request's view and answers briefly (6,000 input, 800 output tokens), at most one
# request per episode. Judges are off in layer runs (note 098, decision 6).
PERSON_CALL = (6_000, 800)


def _silent(_: str) -> None:
    return None


class _AbortedError(Exception):
    """An episode not started again because its panel stopped (design note 138 §2)."""


class _RefusedError(Exception):
    """An attempt's change refused before its panel (B138.3, B138.4), and why."""


# As another module reads it (design note 159: a change set's registration).
RefusedError = _RefusedError


@dataclass(frozen=True, slots=True)
class AttemptBench:
    """What an attempt's request is built from: the incumbent's context and harness profile
    (registered in the run), the harness's modules with their default instructions and its
    optional ones, the departments' sessions and tools, the code workshop when the attempt
    searches code, and the surfaces it may change."""

    context: AgentContext
    profile: HarnessProfile
    modules: dict[str, str]
    optional: dict[str, str]
    sessions: object
    tools: tuple[ToolSpec, ...]
    workshop: Workshop | None
    surfaces: tuple[ChangeSurface, ...]


def bundle_of_plugins(plugins: Sequence[Plugin]) -> Bundle:
    from habitat_control.shell.ladder import bundle_of

    return bundle_of(plugins)


Planner = Callable[[PlanRequest, str], PlanResult]
Attempter = Callable[[AttemptRequest, str], AttemptResult]


@dataclass(frozen=True, slots=True)
class LabLearners:
    """The learners a step may start: a context and a harness learner per round (the learn
    service in the stack, a subprocess natively), and the environment search; design note 138
    adds a loop's planner and a phase's attempt, per round id."""

    context: Callable[[str], ContextLearner]
    harness: Callable[[str], HarnessLearner]
    searcher: Searcher
    planner: Callable[[str], Planner] | None = None
    attempter: Callable[[str], Attempter] | None = None


# Design note 138 §4: a diagnosed configuration's episodes as the ladder replays them, its
# failure clusters and the departments' tools.
type Evidence = tuple[tuple[Recorded, ...], tuple[Cluster, ...], tuple[ToolSpec, ...]]


def diagnosis_for(diagnosed: Mapping[str, Evidence], key: str) -> Evidence:
    """The diagnosis a plugin ladder reads: the incumbent's, else the latest made (design note
    156, D9: after an earlier step of the loop adopted a change, the harness step's incumbent
    is not the configuration the loop diagnosed); none when nothing was diagnosed."""
    found = diagnosed.get(key)
    if found is not None:
        return found
    made = list(diagnosed.values())
    return made[-1] if made else ((), (), ())


# Design note 138 §4: the improver an attempt's candidates are proposed by; design note 139
# §3: the improver of a validation's combination.
ATTEMPT_IMPROVER = "attempt"
VALIDATION_IMPROVER = "validation"
# Design note 138 §2: how long control waits for the env to close a session it aborts (the
# env finishes the customer's turn in flight first).
ABORT_CLOSE_S = 180.0
# Design note 138 §4: the surfaces each phase's attempts may change.
PROMPT_SURFACES: tuple[ChangeSurface, ...] = ("resolve", "triage", "playbook")


def round_note(layer: str, found: Round) -> str:
    """Why a step's round put nothing forward (B102.6): the round's own selection lines."""
    why = "; ".join(found.selection) or "its best was the active one"
    return f"the {layer} round's selection: nothing put forward ({why})"


def exposure_note(exposure: dict[str, int]) -> str:
    """B102.13: a curriculum the round never played says so, so "no gain" and "never seen"
    stay apart."""
    never = [v.removeprefix("sha256:")[:12] for v, n in exposure.items() if n == 0]
    return f"variants never played in the round: {', '.join(never)}" if never else ""


# Design note 141 §2: the replay screen's work unit on the meter, how many of its asks run at
# once, and how long one ask may take (up to four decisions, each about 40 s on the Spark).
SCREEN_WORK = "screen"
SCREEN_IN_FLIGHT = 8
SCREEN_TIMEOUT = httpx.Timeout(connect=10, read=900, write=60, pool=10)
# B141.6: a rollout that cannot reach a model, a tool route or a sandbox answers 503 and may
# be asked again. A screen of a plugin asks more at once than the sandbox pool has sandboxes
# (the overnight run of 20 Nov 2026), so an ask waits for one, about ten minutes at most.
SCREEN_BUSY_WAITS = (2.0, 4.0, 8.0, *(15.0,) * 38)


def post_step(
    http: httpx.Client,
    url: str,
    body: Mapping[str, object],
    *,
    timeout: httpx.Timeout | float,
    waits: Sequence[float] = SCREEN_BUSY_WAITS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[httpx.Response, float]:
    """The rollout's `/step` answer, asked again after each wait while it answers 503; the
    last 503 when every wait is spent. Any other answer is returned as it came. With it the
    seconds of the ask that answered: the waits for a sandbox are the pool's, not the
    decision's (design note 143: a decision's time is read where it acts)."""

    def ask() -> tuple[httpx.Response, float]:
        began = clock()
        answer = http.post(url, json=body, timeout=timeout)
        return answer, round(max(clock() - began, 0.0), 3)

    answer, seconds = ask()
    for wait in waits:
        if answer.status_code != 503:
            break
        sleep(wait)
        answer, seconds = ask()
    return answer, seconds


@dataclass(frozen=True, slots=True)
class DepartmentView:
    """What the environment runtime lists of a department, without a session: its policy,
    its agent-side tools and its processes (design notes 044, 107)."""

    policy: str
    tools: tuple[ToolSpec, ...]
    processes: tuple[Process, ...]


def department_views(http: httpx.Client, services: Registry) -> dict[str, DepartmentView]:
    """Every department's policy, tools and processes from the runtime's listing; no session
    opens. For a team, the listing's tools include `hand_over` and its policy is the
    department's, not a seat's own (design note 133)."""
    response = service_answer(
        http.get(f"{services.services['env'].url}/departments"), "listing departments"
    )
    views: dict[str, DepartmentView] = {}
    for found in response.json():
        tools = tuple(ToolSpec.model_validate(t) for t in found.get("tools", []))
        views[str(found["id"])] = DepartmentView(
            policy=str(found.get("policy", "")),
            tools=tuple(t for t in tools if t.side == "agent"),
            processes=tuple(Process.model_validate(p) for p in found.get("processes", [])),
        )
    return views


def seat_view(
    http: httpx.Client, services: Registry, department: str, team: Team, agent: str, task_id: str
) -> DepartmentView:
    """Design note 143: a team seat's own policy, tools and processes, from the env runtime's
    seat view (no session opens)."""
    body = {
        "team": {
            "front": team.front,
            "roles": [
                {"agent": r.agent, "title": r.title, "processes": list(r.processes)}
                for r in team.roles
            ],
        },
        "agent": agent,
        "task_id": task_id,
    }
    found = service_answer(
        http.post(f"{services.services['env'].url}/departments/{department}/seat", json=body),
        f"the {agent} seat's view",
    ).json()
    return DepartmentView(
        policy=str(found.get("policy", "")),
        tools=tuple(ToolSpec.model_validate(t) for t in found.get("tools", [])),
        processes=tuple(Process.model_validate(p) for p in found.get("processes", [])),
    )


def search_kept(variants: Sequence[EnvVariant], *, outside: bool) -> tuple[str, ...]:
    """B138.15, B144.32: the variants an environment search kept, in words for the learners;
    a curriculum outside the band of learnability says so."""
    where = " outside the band of learnability" if outside else ""
    return tuple(
        f"the environment search kept a variant of task {v.task_id}{where}: {len(v.setup)} "
        f"setup calls, customer patience {v.customer.patience or 'unlimited'}"
        for v in variants
    )


def search_refusal(nearest: bool) -> str:
    """Why an environment search proposed nothing: asked for the nearest variant (B144.32),
    none was usable; otherwise none lay in the band."""
    if nearest:
        return "the search found no usable variant"
    return "the search found no variant in the band of learnability"


def service_answer(response: httpx.Response, what: str) -> httpx.Response:
    """A service's answer, or why not: the infrastructure's (502 to 504), a model call that
    met a key past its gateway budget (design note 103; the detail names the role), or a
    defect."""
    if response.status_code in TRANSIENT_STATUS:
        raise TransientError(f"{what} failed ({response.status_code}); the service may be down")
    if response.status_code == 409 and GATEWAY_BUDGET_ERROR in response.text:
        detail = str(response.json().get("detail", "")) if response.text else ""
        role = detail.split(": ", 1)[-1].split("'s key", 1)[0] if "'s key" in detail else None
        raise BudgetSpentError(f"{what}'s model call: {detail}", role or None)
    if response.status_code >= 400:
        raise EpisodeError(f"{what} failed ({response.status_code}): {response.text[:300]}")
    return response


def blended(price: Price | None) -> float | None:
    if price is None:
        return None
    uncached, cached, output = TOKEN_MIX
    return uncached * price.input + cached * price.cached_input + output * price.output


@dataclass
class StackExecutor:
    settings: Settings
    services: Registry
    run_id: str
    spec: LabSpec
    seed: int
    learners: LabLearners
    client: Callable[[], httpx.Client] | None = None
    progress: Progress = _silent
    closing: threading.Event | None = None
    # B137.10, B137.11: the runs a start may reuse episodes from, newest first.
    sources: tuple[str, ...] = ()
    _priced: dict[str, tuple[float, int, int]] = field(
        default_factory=dict[str, tuple[float, int, int]]
    )
    _pools: SlotPools | None = None
    _pools_lock: threading.Lock = field(default_factory=threading.Lock)
    # Design note 138: each diagnosed configuration's episodes as the ladder replays them, its
    # failure clusters and the departments' tools, for a code attempt's climb.
    _diagnosed: dict[str, "Evidence"] = field(default_factory=dict[str, "Evidence"])

    def pools(self) -> SlotPools:
        """B137.13: one slot pool for every panel and confirmation of the run, so a panel
        starts where the one before it ramped to."""
        with self._pools_lock:
            if self._pools is None:
                self._pools = slot_pools(self.settings.workspace)
            return self._pools

    # --- What the executor reads ------------------------------------------------------------

    def connect(self) -> httpx.Client:
        return (
            self.client() if self.client else httpx.Client(timeout=httpx.Timeout(600, connect=10))
        )

    def store(self) -> EventStore:
        return ensure_run(self.settings, self.run_id, self.seed)

    def record(self) -> Stores:
        """The record's stores (design note 150 §8): every run's log, archives and reports."""
        return stores_of(self.settings)

    def log_of(self, run: str) -> Log:
        """Another run's log from the store; none for a name that is no run. A log that does
        not load raises, as reading its file did."""
        found = self.record().runs.log(run)
        return found.read() if found is not None else ()

    def archives(self, run: str | None = None) -> ArchiveStore:
        """Where `run`'s episodes' archives are read (this run's by default)."""
        return archive_store(self.settings, run or self.run_id)

    def owner(self) -> AgentManifest:
        return manifest(self.settings, self.spec.agent)

    def context_of(self, config: LabConfig) -> AgentContext:
        return get_context(artefact_store(self.settings), config.context)

    def profile_of(self, config: LabConfig) -> HarnessProfile | None:
        return (
            get_profile(artefact_store(self.settings), config.harness) if config.harness else None
        )

    def price(self, usages: Sequence[Usage]) -> float | None:
        """Every usage priced under the run's profile; none when any role has no price."""
        found = [usage_price(self.settings.workspace, self.settings.profile, u) for u in usages]
        if not found or any(p is None for p in found):
            return None
        return round(sum(p for p in found if p is not None), 6)

    def archive_usages(self, archive: EpisodeArchive) -> tuple[Usage, ...]:
        """Every model an episode used: the agent's roles and the customer simulator's."""
        agent = archive.summary.usage if archive.summary else ()
        customer = archive.record.customer_usage
        return (*agent, *((customer,) if customer is not None else ()))

    def call_usd(self, role: str, size: tuple[int, int]) -> float:
        usage = Usage(role=role, calls=1, input_tokens=size[0], output_tokens=size[1])
        return usage_price(self.settings.workspace, self.settings.profile, usage) or 0.0

    def people_usd(self) -> float:
        """B103.16: a simulated person serving the run in model mode answers at most one
        request per episode, on its dearest persona's role."""
        roles = person_roles(self.settings, self.run_id)
        return round(max((self.call_usd(r, PERSON_CALL) for r in roles), default=0.0), 9)

    def plan(self) -> Plan:
        settings, spec = self.settings, self.spec
        owner = self.owner()
        store = self.store()
        with self.connect() as http:
            context = resolve_context(settings, self.services, store, owner.id, http)
            harness = resolve_harness(settings, self.services, store, owner.id, http)
            validation = agent_tasks(http, self.services, owner, "validation")
        assert context is not None
        tasks = {d: tuple(t for dd, t in validation if dd == d) for d in spec.departments}
        workspace = settings.workspace
        routes = resolve_routes(workspace.models, settings.profile)
        table = workspace.models.profiles[settings.profile]
        # B132.7: the agent's resolved routes are part of the baseline configuration's id.
        agent_routes = (
            {
                r: table[routes[r]].model_dump(mode="json")
                for r in workspace.agent_roles(owner)
                if r in routes
            }
            if isinstance(routes, dict)
            else {}
        )
        baseline = LabConfig(
            context=context_id(context),
            harness=profile_id(harness) if harness else None,
            routes="sha256:" + sha256_hex(canonical_json(agent_routes)) if agent_routes else None,
        )
        roles = (
            *workspace.agent_roles(owner),
            *(f"customer.{d}" for d in spec.departments),
        )
        models = (
            {r: table[routes[r]].model for r in roles if r in routes}
            if isinstance(routes, dict)
            else {}
        )
        options = workspace.models.options.get(settings.profile, {})
        base_model = next((models[r] for r in workspace.agent_roles(owner) if r in models), None)
        base_price = (
            blended(found[1])
            if base_model
            and workspace.prices
            and (found := model_price(workspace.prices, base_model))
            else None
        )

        def relative(model: str) -> float:
            found = model_price(workspace.prices, model) if workspace.prices else None
            mine = blended(found[1]) if found else None
            return mine / base_price if mine and base_price else 1.0

        lock = split_lock(settings)
        policy = gate_policy(settings)
        measure = policy.measure
        return Plan(
            baseline=baseline,
            panel=panel_items(tasks, spec.panel, spec.departments, spec.panel_seed(self.seed)),
            profile=settings.profile,
            publishable=publishable(settings.profile),
            models=models,
            options={name: route.model for name, route in options.items()},
            relative={name: relative(route.model) for name, route in options.items()},
            sealed_tasks={
                d: len(lock.departments[d].test) if lock and d in lock.departments else 0
                for d in spec.departments
            },
            measure_sample=measure.sample if measure else policy.sealed.sample,
            measure_repeats=measure.repeats if measure else policy.sealed.repeats,
            prices=workspace.prices.retrieved if workspace.prices else None,
            people_usd=self.people_usd(),
            option_settings={
                name: OptionSettings(
                    backend=route.backend,
                    model=route.model,
                    reasoning=route.reasoning_effort,
                    temperature=route.temperature,
                    context_window=route.context_window,
                )
                for name, route in options.items()
            },
            start_label=self.start_label(owner),
            lab_runner_model=self.lab_runner_model(),
        )

    def lab_runner_model(self) -> str | None:
        """B142.8: the model of the spec's lab runner on the run's profile; none without one."""
        name = self.spec.lab_runner
        runners = self.settings.workspace.models.lab_runners.get(self.settings.profile, {})
        return runners[name].model if name is not None and name in runners else None

    def start_label(self, owner: AgentManifest) -> str:
        """B138.23: the start's model in words, from the agent's resolve route."""
        workspace, profile = self.settings.workspace, self.settings.profile
        routes = resolve_routes(workspace.models, profile)
        if not isinstance(routes, dict):
            return "the start's model"
        table = workspace.models.profiles[profile]
        role = next((r for r in workspace.agent_roles(owner) if r in routes), None)
        if role is None:
            return "the start's model"
        route = table[routes[role]]
        found = OptionSettings(
            backend=route.backend, model=route.model, reasoning=route.reasoning_effort
        )
        return option_label(found)

    # --- The panel --------------------------------------------------------------------------

    def panel_run(self, item: PanelItem, archive: EpisodeArchive) -> PanelRun:
        usages = self.archive_usages(archive)
        outcome = archive.grade.outcome
        return PanelRun(
            department=item.department,
            task_id=item.task_id,
            seed=item.seed,
            passed=outcome == "pass",
            graded=outcome in ("pass", "fail"),
            spend_usd=self.price(usages),
            tokens=sum(u.input_tokens + u.output_tokens for u in usages),
            seconds=archive.seconds or 0.0,
            episode_id=archive.episode_id,
            team_tokens=sum(
                u.input_tokens + u.output_tokens
                for u in (archive.summary.usage if archive.summary else ())
            ),
        )

    def panel(
        self,
        config: LabConfig,
        items: tuple[PanelItem, ...],
        *,
        only: Sequence[int] | None = None,
        order: Sequence[int] | None = None,
        stop: StopRule | None = None,
        tag: str = "",
        abort: bool = False,
    ) -> Played:
        """The configuration on the panel's items (`only` those), in the backends' slots, each
        named by its index; items an earlier attempt of the run graded under their names are
        reused (note 069). The rest start in `order` until `stop` holds on the runs finished
        so far (design note 137); `tag` names a set apart from the panel (a confirmation).
        With `abort` (design note 138 §2, B138.6), the episodes in flight when `stop` first
        holds have their sessions closed and are recorded as aborted: never graded, counted or
        retried."""
        settings, owner = self.settings, self.owner()
        store = self.store()
        prefix = panel_prefix(config) + (f"-{tag}" if tag else "")
        trajectories = self.archives()
        wanted = tuple(only) if only is not None else tuple(range(len(items)))
        reused: dict[int, PanelRun] = {}
        for index, digest in graded_by_prefix(store.read(), prefix).items():
            archive = trajectories.read(digest) if index in wanted else None
            if archive is not None:
                reused[index] = self.panel_run(items[index], archive)
        context, profile = self.context_of(config), self.profile_of(config)
        aborting = threading.Event()
        live: dict[int, tuple[str, str]] = {}

        def one(index: int) -> tuple[PanelRun | None, int, int]:
            from habitat_control.shell.retry import retrying  # it imports the runner

            item = items[index]
            if aborting.is_set():
                return None, 0, 0

            def once() -> Finished:
                if aborting.is_set():
                    raise _AbortedError(item.task_id)
                return run_episode(
                    settings, self.services, department=item.department, task_id=item.task_id,
                    agent=owner.id, seed=item.seed, run_id=self.run_id, client=self.client,
                    context=context, profile=profile, model_option=config.option,
                    episode_id=planned_prefix(prefix, index) + uuid.uuid4().hex[:8],
                    with_baselines=False, round_id=PANEL_ROUND, quarantined=True,
                    on_session=lambda episode, session: live.__setitem__(index, (episode, session)),
                )  # fmt: skip

            try:
                done: Finished = retrying(once, notify=self.progress)
            except BaseException:
                if not aborting.is_set():
                    raise
                opened = live.get(index)
                if opened is not None:
                    store.append(
                        EpisodeAborted(
                            episode_id=opened[0], agent=owner.id, department=item.department,
                            task_id=item.task_id,
                            reason="its panel stopped (design note 138 §2)",
                        ),
                        LAB_GATE,
                        datetime.now(UTC),
                    )  # fmt: skip
                return None, 0, 0
            archive = trajectories.read(done.trajectory)
            assert archive is not None, "the runner archived the episode"
            usage = done.summary.usage if done.summary else ()
            return (
                self.panel_run(item, archive),
                sum(u.calls for u in usage),
                sum(u.throttled or 0 for u in usage),
            )

        def stop_now() -> None:
            """B138.6: close every open session of the panel, off the pacing's lock."""
            aborting.set()
            sessions = list(live.items())
            thread = threading.Thread(
                target=self._close_sessions, args=(sessions,), daemon=True, name="abort"
            )
            thread.start()

        missing = [i for i in (order or wanted) if i in wanted and i not in reused]
        if reused:
            self.progress(
                f"panel: {len(reused)} of {len(wanted)} episodes already ran; reusing them"
            )
        claim = episode_claim(settings.workspace, settings.profile, owner.id, option=config.option)
        before = self.episodes_spend()

        def stopped(found: Mapping[int, PanelRun | None]) -> bool:
            finished = tuple(r for r in found.values() if r is not None)
            return stop is not None and stop((*reused.values(), *finished))

        aborted = 0
        try:
            if stop is not None and stop(tuple(reused.values())):
                ran: dict[int, PanelRun] = {}
            else:
                done = run_paced_until(
                    missing, one, self.pools(), lambda _: claim, stopped,
                    on_stop=stop_now if abort else None,
                )  # fmt: skip
                ran = {missing[p]: run for p, run in done.items() if run is not None}
                aborted = sum(1 for run in done.values() if run is None)
        except EpisodeError as error:
            # Design note 102: a panel episode that fails for any reason but the
            # infrastructure is a defect, never a failed task.
            raise self._failed(error, before, PANEL_ROUND, Units(prefixes=(prefix,))) from error
        runs = tuple(
            reused[i] if i in reused else ran[i] for i in sorted(wanted) if i in reused or i in ran
        )
        # Note 103: every attempt's episodes, an interrupted attempt's included (B098.16).
        return Played(
            runs=runs,
            reused=frozenset(r.episode_id for r in reused.values()),
            spend=self.metered(Units(prefixes=(prefix,))),
            aborted=aborted,
        )

    def _close_sessions(self, sessions: Sequence[tuple[int, tuple[str, str]]]) -> None:
        """Close aborted episodes' sessions; a session already closed answers 409, ignored."""
        url = self.services.services["env"].url
        with httpx.Client(timeout=httpx.Timeout(ABORT_CLOSE_S, connect=10)) as http:
            for _, (_, session) in sessions:
                with contextlib.suppress(httpx.HTTPError):
                    http.post(f"{url}/sessions/{session}/close", json={"reason": "aborted"})

    def train_evidence(self) -> dict[tuple[str, str], tuple[int, int]]:
        """B137.12: every base train episode's outcome in this run and in its sources (the
        chain's earlier iterations, the baseline condition), by task."""
        logs = [self.store().read()]
        for source in self.sources:
            logs.append(self.log_of(source))
        return add_evidence(*(train_evidence(log) for log in logs))

    def earlier(
        self, config: LabConfig, items: tuple[PanelItem, ...]
    ) -> tuple[Mapping[int, PanelRun], str | None]:
        """B137.10, B137.11: from the first of the run's sources that played `config` on any
        panel item, every such item's episode, read from that run's archives."""
        for source in self.sources:
            log = self.log_of(source)
            found = reusable_episodes(
                log, items, config, profile=self.settings.profile, team=bool(self.settings.teams)
            )
            trajectories = self.archives(source)
            runs: dict[int, PanelRun] = {}
            for index, (_, digest) in found.items():
                archive = trajectories.read(digest)
                if archive is not None:
                    runs[index] = self.panel_run(items[index], archive)
            if runs:
                return runs, source
        return {}, None

    # --- Steps ------------------------------------------------------------------------------

    def episodes_spend(self) -> SpendTotal | None:
        """Every episode archived in the run, priced: the panel's, the rounds' and the searches'.
        The run's graded episodes name their archives (design note 150 §8: the store lists no
        archives by run); each is read once, since its content never changes (note 020)."""
        trajectories = self.archives()
        graded = (e.payload for e in self.store().read())
        digests = dict.fromkeys(g.trajectory for g in graded if isinstance(g, EpisodeGraded))
        for digest in digests:
            if digest in self._priced:
                continue
            archive = trajectories.read(digest)
            if archive is None:
                continue
            usages = self.archive_usages(archive)
            usd = self.price(usages)
            tokens = sum(u.input_tokens + u.output_tokens for u in usages)
            self._priced[digest] = (usd or 0.0, tokens, tokens if usd is None else 0)
        usd = round(sum(v[0] for v in self._priced.values()), 6)
        return SpendTotal(
            usd=usd,
            tokens=sum(v[1] for v in self._priced.values()),
            unpriced_tokens=sum(v[2] for v in self._priced.values()),
            by_family={"episodes": usd} if usd > 0 else {},
        )

    def metered_on(self) -> bool:
        return self.settings.meter is not None and self.settings.meter.account == self.run_id

    def metered(self, units: Units) -> SpendTotal | None:
        """The meter's spend of `units` (B103.11); none without the run's meter."""
        meter = self.settings.meter
        if meter is None or meter.account != self.run_id:
            return None
        return meter.spend(units)

    def _used(
        self,
        before: SpendTotal | None,
        learners: Sequence[Usage],
        designer: Sequence[Usage],
        works: Sequence[str] = (),
    ) -> SpendTotal:
        meter = self.settings.meter
        if meter is not None and meter.account == self.run_id and works:
            # The learners' and the designer's own counts are the floor while the stream
            # catches up (§4): the designer's in the search's work, the learner's in the round's.
            for work in works:
                if work.endswith(SEARCH_SUFFIX):
                    meter.learner(work, self.price(designer) or 0.0, "designer")
                else:
                    meter.learner(work, self.price(learners) or 0.0)
            return meter.spend(Units(works=tuple(works)))
        after = self.episodes_spend() or SpendTotal()
        episodes = round((after.usd - (before.usd if before else 0.0)), 6)
        tokens = after.tokens - (before.tokens if before else 0)
        learned = self.price(learners) or 0.0
        designed = self.price(designer) or 0.0
        families = {
            k: v
            for k, v in (("episodes", episodes), ("learners", learned), ("designer", designed))
            if v > 0
        }
        return SpendTotal(
            usd=round(episodes + learned + designed, 6),
            tokens=tokens + sum(u.input_tokens + u.output_tokens for u in (*learners, *designer)),
            by_family=families,  # type: ignore[arg-type]
        )

    def round_id(self, step: int, layer: str) -> str:
        """B137.16: the learn service answers a round it finished by its id (B072.11), so the
        id names this run's instance by its first event: a deleted run's rounds, or another
        experiment's at the same seed, never answer this run's step."""
        return f"lab-s{self.seed}-{step}-{layer}-{self.store().read()[0].hash[:8]}"

    def propose(self, request: StepRequest) -> Proposal:
        layer, incumbent, step = request.layer, request.incumbent, request.step
        if layer == "model":
            if request.option is None:
                return Proposal(candidate=None, note="every option tried")
            return Proposal(candidate=incumbent.model_copy(update={"option": request.option}))
        before = self.episodes_spend()
        settings, services, spec = self.settings, self.services, self.spec
        named = self.round_id(step, layer)
        evidence = self.train_evidence()
        seed = self.seed * 1000 + step
        if layer == "harness":
            harness_spec = spec.layers.harness
            assert harness_spec is not None
            try:
                found = improve_harness(
                    settings, services, agent=spec.agent, run_id=self.run_id,
                    learner=self.learners.harness(named), budget=request.budget,
                    validation_limit=harness_spec.validation_limit, seed=seed, round_id=named,
                    client=self.client, progress=self.progress, closing=self.closing,
                    model_option=incumbent.option, coding=True,
                    components=harness_spec.components,
                    validation_split=harness_spec.validation, evidence=evidence,
                    config=OptimizeAnythingConfig(
                        minibatch=harness_spec.minibatch,
                        validation_limit=harness_spec.validation_limit,
                        tie_saving=LAB_TIE_SAVING,
                    ),
                )  # fmt: skip
            except EpisodeError as error:
                raise self._failed(error, before, named, Units(works=(named,))) from error
            # Design note 102 (B102.6): the round's own choice, and nothing else.
            chosen = found.best
            return Proposal(
                candidate=incumbent.model_copy(update={"harness": chosen}) if chosen else None,
                round=named,
                episodes=found.episodes,
                spend=self._used(before, found.usage, (), (named,)),
                note="" if chosen else round_note("harness", found),
                stopped=found.stopped,
            )
        curriculum: tuple[str, ...] = ()
        items: tuple[LearnTask, ...] | None = None
        designer: tuple[Usage, ...] = ()
        searched = 0
        if layer == "environment":
            environment = spec.layers.environment
            assert environment is not None
            department = spec.departments[0]
            with self.connect() as http:
                train = tuple(
                    t
                    for d, t in agent_tasks(http, services, self.owner(), "train")
                    if d == department
                )
            # B131.9: tasks outside the band first, from the run's evidence for the
            # incumbent's context, else the failing tasks the previous iteration carried.
            log = self.store().read()
            planned = lab_state(log).planned
            targets = choose_targets(
                train,
                target_rates(
                    log, incumbent.context, department,
                    planned.carried if planned is not None else None,
                ),
                environment.targets, environment.kept_band, seed=seed, department=department,
            )  # fmt: skip
            try:
                search = improve_environment(
                    settings, services, department=department, run_id=self.run_id,
                    searcher=self.learners.searcher, arms=(environment.search,),
                    budget=SearchBudget(
                        rollouts=environment.rollouts, designs=environment.designs,
                        k=environment.k,
                    ),
                    agent=spec.agent, tasks=targets, seed=seed, round_id=f"{named}-search",
                    client=self.client, progress=self.progress, model_option=incumbent.option,
                    band=environment.kept_band,
                )  # fmt: skip
            except EpisodeError as error:
                searching = f"{named}-search"
                raise self._failed(error, before, searching, Units(works=(searching,))) from error
            designer = search.usage
            searched = search.rollouts
            curriculum = search.arms[0].curriculum if search.arms else ()
            if not curriculum:
                return Proposal(
                    candidate=None,
                    round=f"{named}-search",
                    episodes=searched,
                    spend=self._used(before, (), designer, (f"{named}-search",)),
                    note="the search found no variant in the band of learnability",
                )
            store = artefact_store(settings)
            variants = tuple(get_variant(store, v) for v in curriculum)
            items = (
                *(LearnTask(department=department, task_id=t, split="train") for t in train),
                *(
                    LearnTask(department=v.department, task_id=v.task_id, split="train", variant=v)
                    for v in variants
                ),
            )
        prompt_spec = spec.layers.environment if layer == "environment" else spec.layers.prompt
        assert prompt_spec is not None
        try:
            found = improve_context(
                settings, services, agent=spec.agent, run_id=self.run_id,
                learner=self.learners.context(named), budget=request.budget,
                validation_limit=prompt_spec.validation_limit, seed=seed, round_id=named,
                client=self.client, progress=self.progress, train_items=items,
                closing=self.closing, model_option=incumbent.option, search="context",
                # Design note 131 §3: the environment's round searches what the prompt
                # layer's does, so their difference stays the curriculum's.
                components=spec.layers.prompt.components if spec.layers.prompt else (),
                validation_split=prompt_spec.validation, evidence=evidence,
                config=GepaConfig(
                    minibatch=prompt_spec.minibatch,
                    validation_limit=prompt_spec.validation_limit,
                    tie_saving=LAB_TIE_SAVING,
                ),
            )  # fmt: skip
        except EpisodeError as error:
            works = (named, f"{named}-search") if layer == "environment" else (named,)
            raise self._failed(error, before, named, Units(works=works)) from error
        # Design note 102 (B102.6): the round's own choice, and nothing else.
        chosen = found.best
        candidate = (
            incumbent.model_copy(
                update={"context": chosen, **({"curriculum": curriculum} if curriculum else {})}
            )
            if chosen
            else None
        )
        notes = [n for n in (round_note(layer, found) if not chosen else "",
                             exposure_note(found.exposure)) if n]  # fmt: skip
        return Proposal(
            candidate=candidate,
            round=named,
            episodes=found.episodes + searched,
            spend=self._used(
                before,
                found.usage,
                designer,
                (named, f"{named}-search") if layer == "environment" else (named,),
            ),
            note="; ".join(notes),
            exposure=found.exposure,
            stopped=found.stopped,
        )

    def _failed(
        self, error: EpisodeError, before: SpendTotal | None, round_id: str, units: Units
    ) -> Exception:
        """A round that failed is a defect (B102.4); a failure of the infrastructure is not
        one, and stops the job to resume later. The meter's refusal and a spent gateway
        budget stop the step with what it spent (note 103)."""
        if isinstance(error, TransientError):
            return error
        spend = self.metered(units) or self._used(before, (), ())
        if isinstance(error, MeterRefusedError):
            cause = error.admission.cause or "meter"
            return StepStoppedError(cause, str(error), spend, round_id)
        if isinstance(error, BudgetSpentError):
            return StepStoppedError("gateway_budget", self.spent_text(error), spend, round_id)
        assert isinstance(error, RoundFailedError | EpisodeError)
        return StepFailedError(str(error), spend, round_id)

    def spent_text(self, error: BudgetSpentError) -> str:
        """B103.5: the role whose key is spent and its budget's window (`budgets.yaml`), and
        what lets the run resume."""
        window = budget_window(self.settings.workspace, error.role) if error.role else None
        role = error.role or "a role"
        rolls = f"its {window} window has rolled" if window else "its window has rolled"
        return (
            f"{error} ({role}'s gateway budget is spent; run the experiment again to resume "
            f"once {rolls} or a person has raised the budget in budgets.yaml)"
        )

    def inherit(self, start: LabConfig) -> None:
        """Design note 131: a chained iteration's carried context and harness profile become
        the new run's seeds (its first active artefacts), from the shared artefact store, so
        its rounds and panels start from them; a run that already has them keeps its own."""
        store = self.store()
        found = registry(store.read())
        agent = self.spec.agent
        if active_artefact(found, agent, "context") is None:
            context = self.context_of(start)
            store_context(self.settings, store, context)
            store.append(
                seed_promotion_of(agent, "context", context_id(context)),
                LAB_GATE,
                datetime.now(UTC),
            )
        if start.harness is not None and active_artefact(found, agent, "harness") is None:
            profile = self.profile_of(start)
            assert profile is not None
            store_profile(self.settings, store, profile)
            store.append(
                seed_promotion_of(agent, "harness", profile_id(profile)),
                LAB_GATE,
                datetime.now(UTC),
            )

    # --- Design note 138: a quick scan in phases ---------------------------------------------

    def history(self) -> tuple[LoopRecord, ...]:
        """The chain's earlier learning loops, first to last, from their runs' logs."""
        found: list[LoopRecord] = []
        for source in reversed(self.sources):
            if not source.startswith("exp-"):
                continue
            record = loop_record(source, self.log_of(source))
            if record is not None:
                found.append(record)
        return tuple(found)

    def _writes(self, http: httpx.Client) -> tuple[tuple[ToolSpec, ...], frozenset[str]]:
        tools, _ = department_offers(http, self.services, self.owner().badges)
        return tools, frozenset(t.name for t in tools if t.kind == "write")

    def diagnose(self, config: LabConfig, count: int, seed: int) -> Diagnosed:
        """B138.14: `config` on the `count` train tasks whose outcomes vary most in the run's
        evidence (a seeded order breaks ties and stands in without evidence), at `seed`,
        played as a tagged set of the run so an attempt run again reuses them; each failure's
        cluster (note 109 §2) and the episodes as a learner reads them."""
        owner = self.owner()
        with self.connect() as http:
            train = agent_tasks(http, self.services, owner, "train")
            tools, writes = self._writes(http)
        keys = [(d, t) for d, t in train if d in self.spec.departments]
        weights = move_weights(keys, self.train_evidence())
        chosen = sorted(keys, key=lambda k: (-weights[k], uniform(seed, "diagnose", *k)))[:count]
        items = tuple(PanelItem(department=d, task_id=t, seed=seed) for d, t in sorted(chosen))
        tag = f"diagnose-s{seed}"
        played = self.panel(config, items, tag=tag)
        prefix = panel_prefix(config) + f"-{tag}"
        trajectories = self.archives()
        archives = {
            index: trajectories.read(digest)
            for index, digest in graded_by_prefix(self.store().read(), prefix).items()
        }
        reward = reward_policy(self.settings)
        failures: list[JobResult] = []
        passes: list[JobResult] = []
        mined: list[Failure] = []
        recorded: list[Recorded] = []
        turns: dict[str, LocatedTurn] = {}
        located: list[ScreenPoint] = []
        for index, archive in sorted(archives.items()):
            if archive is None:
                continue
            result = self._job_result(archive, config, reward)
            task = f"{archive.record.task.department}/{archive.record.task.id}"
            outcome = archive.grade.outcome
            # Design note 141 (B141.9): the grade's located turn, and the point it offers.
            turn = archive.grade.turn
            if turn is not None and outcome in ("pass", "fail"):
                turns[archive.episode_id] = turn
                located.append(
                    ScreenPoint(
                        episode=archive.episode_id,
                        department=archive.record.task.department,
                        task_id=archive.record.task.id,
                        seed=archive.record.seed,
                        turn=turn,
                        failure=outcome == "fail",
                    )
                )
            recorded.append(
                Recorded(
                    episode=archive.episode_id,
                    task=task,
                    passed=outcome == "pass",
                    transcript=tuple(archive.record.transcript),
                )
            )
            if outcome == "pass":
                passes.append(result)
            elif outcome == "fail":
                failures.append(result)
                grade = archive.grade
                mined.append(
                    failure_from(
                        episode=archive.episode_id,
                        split="train",
                        department=archive.record.task.department,
                        task=archive.record.task.id,
                        transcript=archive.record.transcript,
                        termination=archive.record.termination,
                        failed=tuple(c.name for c in grade.verdict.checks if not c.passed)
                        if grade.verdict
                        else (),
                        diff_paths=tuple(d.path for d in grade.diff),
                        writes=writes,
                        handed_off=result.handed_off,
                    )
                )
            del index
        found = clusters(mined)
        self._diagnosed[config_key(config)] = (tuple(recorded), found, tools)
        return Diagnosed(
            runs=played.runs,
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
            reused=len(played.reused),
            spend=played.spend or SpendTotal(),
            failures=tuple(failures),
            passes=tuple(passes),
            turns=turns,
            points=screen_points(located),
        )

    def _job_result(self, archive: EpisodeArchive, config: LabConfig, reward: object) -> JobResult:
        """A diagnosis episode as a learner reads it, the job API's way (note 023)."""
        from habitat_core.reward import RewardPolicy

        assert isinstance(reward, RewardPolicy)
        handed_off = record_handed_off(archive.record, reward)
        paid = training_reward(reward, archive.grade.outcome, handed_off, False)
        usage = archive.summary.usage if archive.summary else ()
        measured = EpisodeMeasures(
            input_tokens=sum(u.input_tokens for u in usage),
            cached_input_tokens=sum(u.cached_input_tokens for u in usage),
            output_tokens=sum(u.output_tokens for u in usage),
            seconds=archive.seconds,
            termination=archive.record.termination,
            closed=closed(archive.record.termination),
            handed_off=handed_off,
            interventions=dict(archive.summary.interventions) if archive.summary else {},
        )
        return JobResult.model_validate(
            {
                "episode_id": archive.episode_id,
                "context": config.context,
                "profile": config.harness,
                "split": "train",
                "outcome": archive.grade.outcome,
                "reward": paid,
                "handed_off": handed_off,
                "tokens": sum(u.input_tokens + u.output_tokens for u in usage),
                "archive": archive,
                "measures": measured,
            }
        )

    @contextlib.contextmanager
    def _learner_api(self, named: str, option: str | None) -> Generator[tuple[str, str]]:
        """A job API that admits a planner's or an attempt's reflection calls on the run's
        meter (note 103) and plays no episode: its allowance is none."""
        token = secrets.token_urlsafe(24)
        app = create_jobs_app(
            self.settings, self.services, run_id=self.run_id, agent=self.owner(), token=token,
            reward=reward_policy(self.settings), ledger=Ledger(), client=self.client,
            closing=self.closing, round_id=named, model_option=option, allowance=0,
        )  # fmt: skip
        with serving(app, host=jobs_host(self.settings.environ)) as url:
            yield url, token

    def plan_loop(self, ask: LoopAsk) -> PlanResult:
        """B138.2: the planner on the learn service; a learner that fails is the runner's
        to replace with the fixed plan."""
        from habitat_control.shell.improve import subprocess_plan

        named = self.round_id(ask.step, "plan")
        request = PlanRequest(
            round=named, loop=ask.loop, phase=ask.phase, attempts=ask.attempts,
            dossier=ask.dossier,
            reflection=tagged(reflection_endpoint(self.settings), episode_tag(self.run_id, named)),
            jobs_url="http://unset",
            # Design note 144 §3: the shortlist's question in an agent's first loop.
            shortlist=ask.shortlist, agent_card=ask.agent_card, models=ask.models,
            steps=ask.steps, classes=ask.classes,
        )  # fmt: skip
        planner = (
            self.learners.planner(named) if self.learners.planner is not None else subprocess_plan()
        )
        before = self.episodes_spend()
        try:
            with self._learner_api(named, None) as (url, token):
                found = planner(request.model_copy(update={"jobs_url": url}), token)
        except EpisodeError as error:
            raise StepFailedError(str(error), SpendTotal(), named) from error
        self._used(before, found.usage, (), (named,))
        return found

    def attempt_bench(self, ask: AttemptAsk, named: str, *, code: bool = True) -> "AttemptBench":
        """What an attempt's request is built from: the incumbent's context and profile,
        registered in the run, what the harness and the departments offer, the code workshop
        when the layer searches code (never without `code`), and the surfaces it may change."""
        settings, spec = self.settings, self.spec
        layer = ask.layer
        owner = self.owner()
        store = self.store()
        incumbent = ask.incumbent
        context = self.context_of(incumbent)
        with self.connect() as http:
            profile = self.profile_of(incumbent) or resolve_harness(
                settings, self.services, store, owner.id, http
            )
            assert profile is not None
            # A proposal's parent is registered in its run (note 020). Only a screen registers
            # the start otherwise, and a loop whose model is settled screens nothing first
            # (note 144 §2): the overnight run of 20 Nov refused loop 3's context this way.
            store_context(settings, store, context)
            if incumbent.harness is not None:
                store_profile(settings, store, profile)
            info = harness_info(http, self.services, owner.harness)
            sessions = session_offers(http, self.services, settings, owner)
            tools, _ = self._writes(http)
            components = spec.layers.harness.components if spec.layers.harness else ()
            workshop = (
                workshop_of(settings, store, profile, owner.badges, http, self.services,
                            self.run_id, named)
                if code and layer == "harness" and searches_code(True, components)
                and not ask.settings_only
                else None
            )  # fmt: skip
        surfaces: tuple[ChangeSurface, ...]
        if layer == "harness":
            surfaces = ("settings", "code") if workshop is not None else ("settings",)
        else:
            named_components = spec.layers.prompt.components if spec.layers.prompt else ()
            surfaces = tuple(c for c in PROMPT_SURFACES if c in named_components) or ("resolve",)
        return AttemptBench(
            context=context, profile=profile, modules=dict(info.modules),
            optional=dict(info.optional), sessions=sessions, tools=tools, workshop=workshop,
            surfaces=surfaces,
        )  # fmt: skip

    def attempt_request(
        self,
        ask: AttemptAsk,
        named: str,
        bench: "AttemptBench",
        *,
        earlier: tuple[str, ...],
        tag: str,
    ) -> AttemptRequest:
        """One attempt's request to the layer's learner, its reflection model sending `tag`
        with every call (design note 103 §1): an attempt's own round, or, on the workshop's
        bench, the tag of the agent's run that calls the learner (design note 159, B159.58)."""
        settings, spec = self.settings, self.spec
        diagnosed = ask.diagnosed
        workshop = bench.workshop
        return AttemptRequest.model_validate(
            {
                "round": named,
                "layer": ask.layer,
                "attempt": ask.attempt,
                "agent": self.owner().id,
                "surfaces": bench.surfaces,
                "context": bench.context,
                "profile": bench.profile,
                "envelope": envelope_policy(settings).harness,
                "failures": diagnosed.failures if diagnosed else (),
                "passes": diagnosed.passes if diagnosed else (),
                "focus": ask.focus,
                "hypothesis": ask.hypothesis,
                "avoid": ask.avoid,
                "earlier": earlier,
                "reflection": tagged(reflection_endpoint(settings), tag),
                "jobs_url": "http://unset",
                "modules": tuple(bench.modules),
                "defaults": {**bench.modules, **bench.optional},
                "sessions": bench.sessions,
                "tools": bench.tools,
                "run_dir": str(settings.data_dir / self.run_id / "rounds" / named),
                # Design note 141: the variants the screen ranks, and where each failure went
                # wrong (B141.9).
                "variants": ask.variants,
                "turns": dict(diagnosed.turns) if diagnosed is not None else {},
                # Design note 144 §10 (B144.38): where the screen measures the change.
                "screened_at": ask.screened_at,
                # Design note 156 (B156.21): the agent's own departments.
                "departments": tuple(spec.departments),
                **(workshop.request_fields() if workshop is not None else {}),
            }
        )

    def attempt(self, ask: AttemptAsk) -> Attempted:
        """B138.14, B138.15: one attempt on the learn service, then its candidate registered
        in the run (code climbs the ladder first, on the diagnosis's episodes)."""
        from habitat_control.shell.improve import subprocess_attempt

        layer = ask.layer
        named = self.round_id(ask.step, f"{layer}-a{ask.attempt}")
        before = self.episodes_spend()
        incumbent = ask.incumbent
        bench = self.attempt_bench(ask, named)
        context, profile = bench.context, bench.profile
        curriculum: tuple[str, ...] = ()
        designer: tuple[Usage, ...] = ()
        searched = 0
        earlier = ask.earlier
        outside = False
        if layer == "environment":
            found = self._environment_search(ask, named)
            if isinstance(found, Attempted):
                return found
            curriculum, designer, searched, kept, outside = found
            earlier = (*earlier, *kept)
        surfaces = bench.surfaces
        request = self.attempt_request(
            ask, named, bench, earlier=earlier, tag=episode_tag(self.run_id, named)
        )
        attempter = (
            self.learners.attempter(named)
            if self.learners.attempter is not None
            else subprocess_attempt()
        )
        try:
            with self._learner_api(named, incumbent.option) as (url, token):
                result = attempter(request.model_copy(update={"jobs_url": url}), token)
        except EpisodeError as error:
            raise StepFailedError(
                str(error), self._used(before, (), designer, ()), named
            ) from error
        spend = self._used(before, result.usage, designer, (named,))
        tokens = sum(u.input_tokens + u.output_tokens for u in result.usage)
        surface: ChangeSurface = result.surface or surfaces[0]
        common = {
            "surface": surface,
            "analysis": result.analysis,
            "lines": result.lines,
            "truncated": result.truncated,
            "tokens": tokens,
            "spend": spend,
            "round": named,
            "episodes": searched,
        }
        if result.refused or result.surface is None:
            return Attempted(candidate=None, refused=result.refused or "no change", **common)  # type: ignore[arg-type]
        try:
            candidate = self._register(ask, named, result, context, profile, curriculum)
        except _RefusedError as refused:
            return Attempted(candidate=None, refused=str(refused), **common)  # type: ignore[arg-type]
        common["outside_band"] = outside
        variants: list[VariantFound] = []
        for number, variant in enumerate(result.variants, start=2):
            # Design note 141 §2: each variant registered like the attempt's first change.
            changed = result.model_copy(
                update={
                    "instructions": variant.instructions,
                    "playbook": variant.playbook,
                    "settings": variant.settings,
                    "variants": (),
                }
            )
            try:
                found = self._register(
                    ask, f"{named}-v{number}", changed, context, profile, curriculum
                )
            except _RefusedError as refused:
                variants.append(
                    VariantFound(candidate=None, lines=variant.lines, refused=str(refused))
                )
                continue
            variants.append(VariantFound(candidate=found, lines=variant.lines))
        return Attempted(candidate=candidate, variants=tuple(variants), **common)  # type: ignore[arg-type]

    def register_change(
        self,
        ask: AttemptAsk,
        named: str,
        result: AttemptResult,
        context: AgentContext,
        profile: HarnessProfile,
        curriculum: tuple[str, ...],
    ) -> LabConfig:
        """One change registered on `ask.incumbent`, as an attempt's is (design note 159,
        B159.65: a change set's changes go through it one surface after another). Raises
        `RefusedError` with the reason."""
        return self._register(ask, named, result, context, profile, curriculum)

    def _register(
        self,
        ask: AttemptAsk,
        named: str,
        result: AttemptResult,
        context: AgentContext,
        profile: HarnessProfile,
        curriculum: tuple[str, ...],
    ) -> LabConfig:
        """The attempt's candidate, registered in the run so its page opens it (note 136)."""
        settings, agent = self.settings, self.spec.agent
        incumbent = ask.incumbent
        surface = result.surface
        if surface in ("resolve", "triage", "playbook", "curriculum"):
            update: dict[str, object] = {}
            if result.instructions:
                update["instructions"] = {**context.instructions, **result.instructions}
            if result.playbook is not None:
                update["playbook"] = result.playbook
            if not update:
                raise _RefusedError("the attempt returned no change to the context")
            new = context.model_copy(update=update)
            try:
                found = propose(
                    settings, self.run_id, agent, new, parent=incumbent.context,
                    improver=ATTEMPT_IMPROVER, round_id=named,
                )  # fmt: skip
            except EpisodeError as error:
                raise _RefusedError(f"the context was refused: {error}") from error
            return incumbent.model_copy(
                update={"context": found, **({"curriculum": curriculum} if curriculum else {})}
            )
        if surface == "settings":
            if result.settings is None:
                raise _RefusedError("the attempt returned no settings")
            new_profile = profile.model_copy(
                update={
                    "settings": result.settings.model_copy(
                        update={"plugins": profile.settings.plugins}
                    )
                }
            )
        else:
            new_profile = self._climbed(ask, named, result, profile)
        try:
            found = propose_profile(
                settings, self.run_id, agent, new_profile,
                parent=incumbent.harness or profile_id(profile),
                improver=ATTEMPT_IMPROVER, round_id=named,
            )  # fmt: skip
        except EpisodeError as error:
            raise _RefusedError(f"the profile was refused: {error}") from error
        return incumbent.model_copy(update={"harness": found})

    def _climbed(
        self, ask: AttemptAsk, named: str, result: AttemptResult, profile: HarnessProfile
    ) -> HarnessProfile:
        """B138.4, B138.29: the bundle's plugin up rungs 1 and 3 to 5 on the diagnosis's
        episodes (rung 2 when a people's suite names it); the profile naming it, or refused."""
        if result.bundle is None:
            raise _RefusedError("the attempt returned no code")
        settings = self.settings
        store = self.store()
        recorded, mined, tools = diagnosis_for(self._diagnosed, config_key(ask.incumbent))
        current = load_plugins(settings, profile)
        parent = bundle_of_plugins(current)
        child = Bundle(plugins=result.bundle)
        found = climb(
            settings, store, child=child,
            runner=RunnerLadder(runner_url(self.services), self.client),
            tools={t.name: t for t in tools}, episodes=recorded, parent=parent,
            clusters=mined, approved=frozenset(
                row.name for row in run_plugins(store).plugins if row.standing == "approved"
            ),
            in_round=True, round_id=named, suite_optional=True,
        )  # fmt: skip
        if not found.passed:
            raise _RefusedError("the plugin failed the ladder: " + "; ".join(found.reasons))
        active_v2 = {p.name for p in current if p.version == 2}
        named_plugins: dict[str, str] = {
            n: i for n, i in profile.settings.plugins.items() if n not in active_v2
        }
        for name, source in sorted(result.bundle.items()):
            plugin = plugin_from_source(name, source.source, source.manifest)
            if not isinstance(plugin, Plugin):
                raise _RefusedError(f"the plugin {name} does not load: {plugin.render()}")
            artefact = plugin_id(plugin)
            if artefact not in set(profile.settings.plugins.values()):
                propose_plugin(
                    settings, store, plugin, parent=profile.settings.plugins.get(name),
                    improver=CODING_IMPROVER, round_id=named,
                    actor=Actor(kind="learner", id=CODING_IMPROVER), agent=self.spec.agent,
                )  # fmt: skip
            named_plugins[name] = artefact
        return profile.model_copy(
            update={"settings": profile.settings.model_copy(update={"plugins": named_plugins})}
        )

    def _environment_search(
        self, ask: AttemptAsk, named: str
    ) -> "tuple[tuple[str, ...], tuple[Usage, ...], int, tuple[str, ...], bool] | Attempted":
        """B138.15: the search for variants (note 131 §4's targets); none found ends the phase.
        B144.32: asked for it, a search without a variant in its band keeps its usable variant
        nearest the band, and says so; only none usable proposes nothing."""
        environment = self.spec.layers.environment
        assert environment is not None
        department = self.spec.departments[0]
        settings, services = self.settings, self.services
        with self.connect() as http:
            train = tuple(
                t for d, t in agent_tasks(http, services, self.owner(), "train") if d == department
            )
        log = self.store().read()
        planned = lab_state(log).planned
        seed = self.seed * 1000 + ask.step
        targets = choose_targets(
            train,
            target_rates(
                log, ask.incumbent.context, department,
                planned.carried if planned is not None else None,
            ),
            environment.targets, environment.kept_band, seed=seed, department=department,
        )  # fmt: skip
        searching = f"{named}-search"
        before = self.episodes_spend()
        try:
            search = improve_environment(
                settings, services, department=department, run_id=self.run_id,
                searcher=self.learners.searcher, arms=(environment.search,),
                budget=SearchBudget(
                    rollouts=environment.rollouts, designs=environment.designs, k=environment.k
                ),
                agent=self.spec.agent, tasks=targets, seed=seed, round_id=searching,
                client=self.client, progress=self.progress, model_option=ask.incumbent.option,
                band=environment.kept_band, nearest_outside_band=ask.nearest_outside_band,
            )  # fmt: skip
        except EpisodeError as error:
            raise self._failed(error, before, searching, Units(works=(searching,))) from error
        curriculum = search.arms[0].curriculum if search.arms else ()
        outside = bool(search.arms) and search.arms[0].outside_band
        if not curriculum:
            return Attempted(
                surface="curriculum", analysis=None, candidate=None,
                refused=search_refusal(ask.nearest_outside_band),
                spend=self._used(before, (), search.usage, (searching,)), round=searching,
                episodes=search.rollouts, ends_phase=True,
            )  # fmt: skip
        store = artefact_store(settings)
        kept = search_kept([get_variant(store, c) for c in curriculum], outside=outside)
        return curriculum, search.usage, search.rollouts, kept, outside

    # --- Design note 141: the replay screen ----------------------------------------------------

    def screen(self, ask: ScreenAsk) -> Screened:
        """B141.6: each arm asked `asks` times at every point through the rollout's `/step`,
        each answer judged by the grader against the task's expected actions. The start is
        asked once per point and its answers stand beside every variant's; at most
        `SCREEN_IN_FLIGHT` asks run at once. Every model call carries the run's meter tag
        under the work `screen`. A service the screen cannot reach stops it as the
        infrastructure's (`TransientError`), a spent gateway budget stops the step for its
        budget, and any other failure fails the step."""
        started = self.settings.clock()
        # Design note 166 (B166.7): asked alone, the variants are the only arms, and each
        # point's answers hold the variant's on both sides.
        arms = ask.variants if ask.alone else (ask.start, *ask.variants)
        beside = 0 if ask.alone else 1
        if not ask.points:
            return Screened(answers=tuple(() for _ in ask.variants))
        # The screen plays no episode: a failed step's spend is its work's on the meter.
        before = self.episodes_spend()
        work = ask.work or SCREEN_WORK
        units = Units(works=(work,))
        try:
            archives = self._point_archives(ask.points)
            with self.connect() as http:
                views = department_views(http, self.services)
                tag = episode_tag(self.run_id, work, f"s{ask.step}")
                bodies = [
                    [
                        self._step_body(http, arm, point, archives[point.episode], views, tag)
                        for point in ask.points
                    ]
                    for arm in arms
                ]
        except EpisodeError as error:
            raise self._failed(error, before, SCREEN_WORK, units) from error
        # Design note 144 §4a: the calls each point's conversation made before its decision.
        made = [
            calls_made(archives[p.episode].record.transcript[: p.turn.turn]) for p in ask.points
        ]
        jobs = [
            (arm, index)
            for arm in range(len(arms))
            for index in range(len(ask.points))
            for _ in range(ask.asks)
        ]

        def asked(job: tuple[int, int]) -> tuple[ActionClass, int, float, str]:
            arm, index = job
            point = ask.points[index]
            with self.connect() as http:
                return self._ask_and_judge(http, bodies[arm][index], point, made[index])

        def plugged(job: tuple[int, int]) -> bool:
            body = bodies[job[0]][job[1]]["agent"]
            return isinstance(body, dict) and bool(body.get("plugins"))  # type: ignore[union-attr]

        # Design note 154 §7 (B154.11): plugin asks take one of the pool's sandboxes each.
        slots = Slots(in_flight=ask.in_flight or SCREEN_IN_FLIGHT, plugins=None)
        if any(plugged(job) for job in jobs):
            with self.connect() as http:
                sandbox = self.services.services.get("sandbox")
                workers = sandbox_workers(http, sandbox.url if sandbox is not None else None)
            slots, note = plugin_slots(workers, ask.in_flight or SCREEN_IN_FLIGHT)
            if note is not None:
                self.progress(note)
        try:
            # A failed ask stops the screen: the asks not started yet never start.
            found = ask_all(jobs, asked, plugged, slots)
        except EpisodeError as error:
            raise self._failed(error, before, SCREEN_WORK, units) from error
        classes: dict[tuple[int, int], list[ActionClass]] = {}
        tokens: dict[tuple[int, int], int] = {}
        seconds: dict[tuple[int, int], list[float]] = {}
        said: dict[tuple[int, int], list[str]] = {}
        for (arm, index), (judged, used, took, text) in zip(jobs, found, strict=True):
            classes.setdefault((arm, index), []).append(judged)
            tokens[(arm, index)] = tokens.get((arm, index), 0) + used
            seconds.setdefault((arm, index), []).append(took)
            said.setdefault((arm, index), []).append(text)
        answers = tuple(
            tuple(
                answers_at(
                    index,
                    point.turn.kind,
                    classes[(arm if ask.alone else 0, index)],
                    classes[(arm, index)],
                    start_tokens=0 if ask.alone else tokens[(0, index)],
                    candidate_tokens=tokens[(arm, index)],
                    start_seconds=seconds[(arm if ask.alone else 0, index)] if ask.timed else (),
                    candidate_seconds=seconds[(arm, index)] if ask.timed else (),
                    # Design note 144 §4b (B144.10): each ask's answer on record.
                    start_answers=said[(arm if ask.alone else 0, index)],
                    candidate_answers=said[(arm, index)],
                )
                for index, point in enumerate(ask.points)
            )
            for arm in range(beside, len(arms))
        )
        return Screened(
            answers=answers,
            tokens=sum(tokens.values()),
            seconds=round(max(self.settings.clock() - started, 0.0), 3),
        )

    def _point_archives(self, points: Sequence[ScreenPoint]) -> dict[str, EpisodeArchive]:
        """Each point's episode as its run archived it: the diagnosis's in this run, or, design
        note 143, a run of the processes' in the run the point names."""
        found: dict[str, EpisodeArchive] = {}
        for point in points:
            archive = self.archive_of(point.run or self.run_id, point.episode)
            if archive is None:
                raise EpisodeError(f"the screen's point {point.episode} has no archive in the run")
            found[point.episode] = archive
        return found

    def archive_of(self, run: str, episode: str) -> EpisodeArchive | None:
        """An episode's archive in `run`, by its graded event's trajectory."""
        log = self.store().read() if run == self.run_id else self.log_of(run)
        digest = next(
            (
                e.payload.trajectory
                for e in log
                if isinstance(e.payload, EpisodeGraded) and e.payload.episode_id == episode
            ),
            None,
        )
        return self.archives(run).read(digest) if digest else None

    def _step_body(
        self,
        http: httpx.Client,
        config: LabConfig,
        point: ScreenPoint,
        archive: EpisodeArchive,
        views: Mapping[str, DepartmentView],
        tag: str,
    ) -> dict[str, object]:
        """The `/step` request of one arm at one point, built as `run_episode` builds an
        episode's agent: the point's seat (the learnt role takes the arm's context and
        profile, a colleague its own active ones), the profile's cleared plugins, every module
        on the arm's model option with the meter tag, the department's policy, tools and
        processes, the recorded prefix and the episode's triage label."""
        settings, store = self.settings, self.store()
        learnt = self.spec.agent
        seat = point.turn.seat or point.agent or learnt
        own = seat == learnt
        plan, _ = prepare(settings, point.department, point.task_id, seat)
        context = resolve_context(
            settings, self.services, store, plan.agent, http,
            self.context_of(config) if own else None,
        )  # fmt: skip
        harness = resolve_harness(
            settings, self.services, store, plan.agent, http,
            self.profile_of(config) if own else None,
        )  # fmt: skip
        plugins = resolve_plugins(settings, store, harness, quarantined=True)
        models = agent_models(settings, plan.agent, plan.modules, config.option, tag)
        view = views.get(point.department)
        if view is None:
            raise EpisodeError(f"the environment runtime lists no department {point.department}")
        crew = settings.workspace.org.teams.get(point.department)
        if archive.record.seats and crew is not None:
            # Design note 143: a seat is asked with what it reads: its policy, tools and
            # processes, served by the env without a session.
            view = seat_view(http, self.services, point.department, crew, seat, point.task_id)
        # Design note 133: `hand_over` is offered in a team's sessions only.
        tools = tuple(t for t in view.tools if archive.record.seats or t.name != HAND_OVER)
        return {
            "agent": agent_body(plan, context, harness, plugins),
            "policy": view.policy,
            "tools": [t.model_dump(mode="json") for t in tools],
            "department": point.department,
            "processes": [p.model_dump(mode="json") for p in view.processes],
            "models": {m: e.model_dump(mode="json") for m, e in models.items()},
            "prefix": [
                t.model_dump(mode="json") for t in archive.record.transcript[: point.turn.turn]
            ],
            "intent": archive.summary.intent if archive.summary is not None else None,
        }

    def _ask_and_judge(
        self,
        http: httpx.Client,
        body: Mapping[str, object],
        point: ScreenPoint,
        made: Sequence[ActionCall] = (),
    ) -> tuple[ActionClass, int, float, str]:
        """One ask through the rollout's `/step` and its answer's class from the grader's
        judge, with the tokens the answer used, the seconds the ask took (design note 143:
        a decision's time, read where it acts) and the answer as its record keeps it (design
        note 144 §4b). The judge gets the point's due write (its turn's tool) and the calls
        the conversation made before the decision (§4a)."""
        rollout = self.services.services["rollout"].url
        grader = self.services.services["grader"].url
        try:
            stepped, took = post_step(
                http, f"{rollout}/step", body, timeout=SCREEN_TIMEOUT,
                waits=SCREEN_BUSY_WAITS, clock=self.settings.clock,
            )  # fmt: skip
            answered = StepAnswer.model_validate(
                service_answer(stepped, "the rollout's step").json()
            )
            # Design note 143: at a misroute the seats that hold the missing write's tool.
            request = ActionJudgeRequest(
                department=point.department, task_id=point.task_id, action=answered.action,
                owners=point.turn.owners, due=point.turn.tool, made=tuple(made),
            )  # fmt: skip
            judging = http.post(f"{grader}/actions/judge", json=request.model_dump(mode="json"))
            judged = Judged.model_validate(service_answer(judging, "the grader's judge").json())
        except httpx.TransportError as error:
            raise TransientError(f"the screen could not reach a service: {error}") from error
        text = answer_text(answered.action, answered.reason)
        return judged.judged, answered.tokens, took, text

    # --- Design note 139: the combination ----------------------------------------------------

    def combine(self, ask: CombineAsk) -> Combined:
        """B139.11, B139.15: the positive branches' contexts or harness profiles combined on
        the start's (`habitat_core.combination`, the branches in the loop's rank, B139.18),
        registered like an intervention with the start as its parent (improver `validation`),
        so its step page opens it with its diff against the start."""
        settings, agent = self.settings, self.spec.agent
        named = self.round_id(ask.step, f"{ask.layer}-validate")
        names = {step: f"intervention {self._attempt_of(step)}" for step, _, _ in ask.branches}
        order = tuple(step for step, _, _ in ask.branches)
        start = ask.start
        if ask.layer == "harness":
            base = self.profile_of(start)
            if base is None:
                with self.connect() as http:
                    base = resolve_harness(
                        settings, self.services, self.store(), self.owner().id, http
                    )
            assert base is not None
            profiles: list[tuple[int, float, HarnessProfile]] = []
            for step, config, gain in ask.branches:
                found = self.profile_of(config)
                assert found is not None, "a harness branch names a profile"
                profiles.append((step, gain, found))
            combined = combine_profiles(base, profiles, order=order, names=names)
            artefact = propose_profile(
                settings, self.run_id, agent, combined.content,
                parent=start.harness or profile_id(base), improver=VALIDATION_IMPROVER,
                round_id=named,
            )  # fmt: skip
            candidate = start.model_copy(update={"harness": artefact})
            parts, left, lines = combined.parts, combined.left_out, combined.lines
        else:
            context = self.context_of(start)
            branches = [
                (step, gain, self.context_of(config)) for step, config, gain in ask.branches
            ]
            mixed = combine_contexts(context, branches, order=order, names=names)
            artefact = propose(
                settings, self.run_id, agent, mixed.content, parent=start.context,
                improver=VALIDATION_IMPROVER, round_id=named,
            )  # fmt: skip
            candidate = start.model_copy(update={"context": artefact})
            parts, left, lines = mixed.parts, mixed.left_out, mixed.lines
        combines = tuple(step for step in order if any(p.step == step for p in parts))
        return Combined(
            candidate=candidate, parts=parts, combines=combines, left_out=left, lines=lines
        )

    def _attempt_of(self, step: int) -> int:
        """A step's attempt number in this run's log (the branch's "intervention n")."""
        found = next((s for s in lab_state(self.store().read()).steps if s.step == step), None)
        return found.attempt if found is not None and found.attempt is not None else step

    # --- The sealed measurement -------------------------------------------------------------

    def measure(self, final: LabConfig, baseline: LabConfig) -> tuple[SealedEvidence, SpendTotal]:
        owner = self.owner()
        settings = self.settings
        body = sealed_request(
            settings, self.services, owner, self.context_of(final), self.context_of(baseline),
            "measure", candidate_profile=self.profile_of(final),
            incumbent_profile=self.profile_of(baseline),
            candidate_models=agent_models(settings, owner.id, owner.modules, option=final.option),
            incumbent_models=agent_models(
                settings, owner.id, owner.modules, option=baseline.option
            ),
            meter=episode_tag(self.run_id, "measure"),
        )  # fmt: skip
        with self.connect() as http:
            try:
                sealed = request_sealed(http, self.services, body, self.store())
            except BudgetSpentError as error:
                raise StepStoppedError(
                    "gateway_budget", self.spent_text(error), SpendTotal(), "measure"
                ) from error
        arms = (sealed.pooled.candidate, sealed.pooled.incumbent)
        spends = [a.spend_usd for a in arms]
        if all(s is not None for s in spends):
            usd = round(sum(s for s in spends if s is not None), 6)
        else:
            # An arm without spend on record (an older grader): episodes at the run's mean.
            spent = self.episodes_spend() or SpendTotal()
            count = max(len(self._priced), 1)
            usd = round(sum(a.episodes for a in arms) * spent.usd / count, 6)
        tokens = sum((a.input_tokens or 0) + (a.output_tokens or 0) for a in arms)
        archives = SpendTotal(
            usd=usd, tokens=tokens, by_family={"measurement": usd},
            by_purpose={"measurement": usd} if self.metered_on() else {},
        )  # fmt: skip
        meter = self.settings.meter
        if meter is None or meter.account != self.run_id or meter.partial:
            return sealed, archives
        return sealed, measured_spend(
            meter.measured(sealed.metered), sealed, archives, self.progress
        )

    # --- Promotions and what they changed ---------------------------------------------------

    def _gate(self, layer: str, artefact: str, step: int, paired: Paired, evidence: object) -> None:
        store = self.store()
        found = registry(store.read())
        active = active_artefact(found, self.spec.agent, layer)  # type: ignore[arg-type]
        if active is None or active == artefact:
            return
        text = (
            f"layer experiment step {step} (note 098): {paired.candidate.rate:.0%} against "
            f"{paired.incumbent.rate:.0%} on {paired.n} panel items, gain {paired.gain:+.2f}, "
            f"P(better) {paired.p_better:.2f}"
        )
        decided = store.append(
            GateDecided(
                agent=self.spec.agent,
                layer=layer,  # type: ignore[arg-type]
                candidate=artefact,
                incumbent=active,
                outcome="promote",
                mode="autonomous",
                reasons=(Reason(rule="validation", verdict="pass", text=text),),
                validation=evidence,  # type: ignore[arg-type]
                sealed=None,
            ),
            LAB_GATE,
            datetime.now(UTC),
        )
        store.append(
            ArtefactPromoted(
                agent=self.spec.agent,
                layer=layer,  # type: ignore[arg-type]
                artefact=artefact,
                previous=active,
                gate=decided.seq,
                reason=f"layer experiment step {step}",
            ),
            LAB_GATE,
            datetime.now(UTC),
        )

    def _evidence(self, incumbent: LabConfig, candidate: LabConfig) -> object:
        """The panel as the gate's validation summary, so the Gate view reads it."""
        state = lab_state(self.store().read())
        runs = [
            GatingRun.model_validate(
                {
                    "department": r.department,
                    "task_id": r.task_id,
                    "arm": arm,
                    "outcome": "pass" if r.passed else "fail",
                    "tokens": r.tokens,
                    "seconds": r.seconds,
                }
            )
            for arm, config in (("candidate", candidate), ("incumbent", incumbent))
            for r in state.runs.get(config_key(config), ())
            if r.graded
        ]
        return summarise(runs, score="pass_rate", repeats=self.spec.panel.repeats, confidence=0.95)

    def promote(
        self, layer: LabLayer, incumbent: LabConfig, candidate: LabConfig, step: int, paired: Paired
    ) -> None:
        evidence = self._evidence(incumbent, candidate)
        if candidate.context != incumbent.context:
            self._gate("context", candidate.context, step, paired, evidence)
        if candidate.harness and candidate.harness != incumbent.harness:
            self._gate("harness", candidate.harness, step, paired, evidence)
        if layer == "environment" and candidate.curriculum:
            # B102.14: `adopt` skips a curriculum already in place.
            adopt(
                self.settings, self.run_id, self.spec.departments[0], candidate.curriculum,
                LAB_GATE, f"layer experiment step {step}",
            )  # fmt: skip

    def describe(self, step: LabStepped) -> Innovation | None:
        if step.candidate is None or step.layer == "baseline":
            return None
        layer: LabLayer = step.layer
        before, after = step.incumbent, step.candidate
        lines: list[str] = []
        if layer == "model":
            options = self.settings.workspace.models.options.get(self.settings.profile, {})
            route = options.get(after.option or "")
            detail = (
                f"{route.model}, thinking {route.reasoning_effort or 'default'}" if route else "?"
            )
            return Innovation(
                step=step.step,
                layer=layer,
                title=f"the agent's modules run on option {after.option} ({detail})",
            )
        if after.context != before.context:
            lines.extend(_context_diff(self.context_of(before), self.context_of(after)))
        if after.harness != before.harness:
            lines.extend(_profile_diff(self.profile_of(before), self.profile_of(after)))
        if after.curriculum and after.curriculum != before.curriculum:
            store = artefact_store(self.settings)
            for found in after.curriculum:
                v = get_variant(store, found)
                rules = len([line for line in v.rules.splitlines() if line.strip()])
                caveat = published_caveat(v)
                lines.append(
                    f"variant of {v.department} task {v.task_id}: {len(v.setup)} setup calls, "
                    f"{rules} lines of rules, patience {v.customer.patience or 'unlimited'}"
                    + (f", customer style {v.customer.style!r}; {caveat}" if caveat else "")
                )
        title = {
            "prompt": "new instructions from a GEPA round",
            "harness": "a new harness profile from an optimize_anything round",
            "environment": "a reshaped training curriculum, and the instructions learnt on it",
        }[layer]
        return Innovation(step=step.step, layer=layer, title=title, lines=tuple(lines[:40]))


def person_roles(settings: Settings, run_id: str) -> tuple[str, ...]:
    """The model roles of the simulated person a job serves the run with (note 083), when
    one is queued, running or paused in model mode; none otherwise."""
    from habitat_core.jobs import PersonJob, fold_jobs

    from habitat_control.shell.jobstore import job_store
    from habitat_control.shell.persons import PersonaError, chosen_personas

    for view in fold_jobs(job_store(settings.data_dir).read()).jobs:
        job = view.job.spec
        if not isinstance(job, PersonJob) or view.status not in ("queued", "running", "paused"):
            continue
        if run_id not in job.runs or job.script is not None:
            continue
        try:
            personas = chosen_personas(settings.root, settings.workspace, job.personas)
        except PersonaError:
            return ()
        return tuple(sorted({p.role for p in personas}))
    return ()


def panel_prefix(config: LabConfig) -> str:
    """Every panel episode of `config` is named with this prefix (note 069's naming), every
    attempt included: the panel's work unit on the meter (note 103)."""
    return "lab-" + config_key(config).removeprefix("sha256:")[:16]


def measured_spend(
    metered: SpendTotal, sealed: SealedEvidence, archives: SpendTotal, progress: Progress
) -> SpendTotal:
    """B103.13: the grader's aggregate is the measurement's spend, unless it holds fewer
    answered agent calls than the arms played episodes: then the archives' spend counts and
    the gap is named."""
    episodes = sealed.pooled.candidate.episodes + sealed.pooled.incumbent.episodes
    answered = sum(m.answered for m in sealed.metered if m.role.startswith("agent."))
    if sealed.metered and answered >= episodes:
        return metered
    progress(
        f"the measurement's metered calls ({answered} answered agent calls) are short of its "
        f"{episodes} archived episodes: its archives' spend counts (design note 103)"
    )
    return archives if archives.usd >= metered.usd else metered


def _context_diff(before: AgentContext, after: AgentContext) -> list[str]:
    lines: list[str] = []
    for module in sorted(before.instructions.keys() | after.instructions.keys()):
        old = before.instructions.get(module, "").splitlines()
        new = after.instructions.get(module, "").splitlines()
        if old == new:
            continue
        lines.append(f"instructions for {module}:")
        lines.extend(
            line
            for line in difflib.unified_diff(old, new, lineterm="", n=1)
            if not line.startswith(("---", "+++"))
        )
    known = {lesson.text for lesson in before.lessons}
    lines.extend(f"+ lesson: {lesson.text}" for lesson in after.lessons if lesson.text not in known)
    return lines


def _profile_diff(before: HarnessProfile | None, after: HarnessProfile | None) -> list[str]:
    old = before.settings.model_dump(mode="json") if before else {}
    new = after.settings.model_dump(mode="json") if after else {}
    return [
        f"{key}: {json.dumps(old.get(key))[:80]} -> {json.dumps(new.get(key))[:80]}"
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    ]


def run_directory(settings: Settings, run_id: str) -> Path:
    return settings.data_dir / run_id


__all__ = ["LabLearners", "StackExecutor", "run_directory"]
