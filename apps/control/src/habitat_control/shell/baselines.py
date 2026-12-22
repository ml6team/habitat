"""Baseline conditions in control (design note 119): the workspace's baselines log, a version's
content scanned from the workspace and the services, adoption by a person, the tasks a
lineage's condition holds, the lookup an experiment makes before phase 2, the `measure` job
that plays only what a condition lacks under its own budget, and the export and import that
carry conditions to another stack.

The baselines log is the run `baselines`, a file at `<data>/baselines/events.jsonl` on every
store until note 150 §8 step 2 moves it (`shell.stores.baselines_log`). A condition's runs,
their logs and their episodes' archives are the record's, through its stores (note 150 §8),
whichever holds them. A condition's episodes are played in the run `baseline-<name>-v<n>`,
which is also the meter's account for their spend (note 103 §8), and each is recorded once in
the baselines log. Nothing here measures on its own: an experiment reads a condition and is
refused when it is short (`require_condition`); only a person's request plays. One process at
a time measures a condition (a lock beside the log): a second one waits, then finds the items
recorded. A second job request for a condition joins the job already queued, running or
paused (`submit_measure`).

B119.10 and B119.16, two experiments reading one condition and a run pinned to its version,
are the comparison runner's: it calls `require_condition` before phase 2 and builds on this
module, and binds those scenarios.
"""

import fcntl
import hashlib
import json
import math
import re
import shutil
import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal

import httpx
import yaml
from habitat_core.baseline import (
    SETTINGS_FILE,
    AgentSetup,
    BaselineContent,
    BaselineVersion,
    ConditionIndex,
    ConditionKey,
    ConditionSettings,
    ConditionStatus,
    Configuration,
    Coverage,
    Fingerprint,
    LineageSettings,
    MissingItem,
    NeededTask,
    Scan,
    adoption,
    condition_account,
    condition_id,
    condition_index,
    condition_needs,
    condition_settings,
    condition_status,
    content_id,
    coverage,
    fingerprinted,
    held_out_draw,
    held_out_name,
    item_episode_id,
    lineage,
    lineage_repeats,
    recorded_fingerprint,
    rollback,
    version_diff,
)
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.context import AgentContext
from habitat_core.episodes import EpisodeArchive, GradeReport, Usage
from habitat_core.events import (
    Actor,
    BaselineVersionAdopted,
    ConditionFingerprinted,
    ConditionItemRecorded,
    Log,
)
from habitat_core.gateway import resolve_routes
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.jobs import Job, JobStatus, JobSubmitted, MeasureJob, fold_jobs, make_job
from habitat_core.pools import POOLS_FILE, PoolDraw, PoolTask, load_pools
from habitat_core.problems import Problem, Problems
from habitat_core.registry import active_artefact, registry
from habitat_core.simulated import persona_digest
from habitat_core.simulators import condition_member
from habitat_core.study_types import BaselineReason, ItemOutcome, RoleTokens
from habitat_core.tool_grants import TOOL_LOCK_FILE
from habitat_core.workspace import AgentManifest, process_environment
from pydantic import BaseModel, ConfigDict, ValidationError

from habitat_control import __version__
from habitat_control.core.episode import run_started
from habitat_control.core.registry import seed_context, seed_harness
from habitat_control.ports import EventStore, Stores
from habitat_control.shell.artefacts import (
    ArtefactError,
    get_context,
    get_profile,
    put_context,
    put_profile,
)
from habitat_control.shell.files import file_stores
from habitat_control.shell.jobstore import job_store, scheduler_dir
from habitat_control.shell.journeys import JourneyFinished, fetch_journey, run_journey
from habitat_control.shell.lab import commit_of
from habitat_control.shell.meter import Cap, RunMeter, stream_path, stream_refusal
from habitat_control.shell.organisation import organisation_field
from habitat_control.shell.pacing import episode_claim, journey_claim, run_paced, slot_pools
from habitat_control.shell.persons import read_personas
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    SYSTEM,
    TRANSIENT_STATUS,
    Finished,
    HarnessInfo,
    MeterRefusedError,
    Settings,
    TransientError,
    archive_witness,
    artefact_store,
    event_store,
    harness_info,
    reward_handoffs,
    run_episode,
    split_lock,
    stores_of,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.store import JsonlEventStore, StoreError, complete_lines
from habitat_control.shell.stores import (
    BASELINES_LOG,
    TRAJECTORIES,
    data_dir_of,
    mark_running,
    read_log,
    run_archives,
    stores_at,
)
from habitat_control.shell.stores import baselines_log as baselines_path

# The workspace's baselines log is this run's (design note 119).
BASELINES_RUN: Final = "baselines"
# The meter's work unit of a condition's episodes (note 103 §1), and its budget's scope (§8).
WORK: Final = "baseline"
SCOPE: Final = "baseline"
# Estimates are means; an episode starts only when it fits the cap with this much to spare,
# as a layer run's do (note 098).
HEADROOM: Final = 0.1
# Habitat records no model choice for an agent beyond the profile's routes: an agent runs on
# the profile's own route for each module, whatever the profile is (note 099).
PROFILE_ROUTE: Final = "profile"
# What a version names for a service that does not report its version.
UNREPORTED: Final = "unreported"
# A second request for a condition joins its job in any of these states (B119.7).
JOINABLE: Final[tuple[JobStatus, ...]] = ("queued", "running", "paused")
WRITERS: Final = "writers"
MANIFEST: Final = "manifest.json"
RUN_NAME: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
CLIENT_TIMEOUT: Final = httpx.Timeout(600, connect=10)

Client = Callable[[], httpx.Client]


class BaselineError(Exception):
    """A request refused before anything is played or recorded (design note 119)."""


class ConditionMissingError(BaselineError):
    """B119.2: the pinned version's condition does not cover the tasks a run needs. It names
    the missing tasks, their episodes and their estimated cost; nothing was played and no
    condition was created or topped up."""

    def __init__(self, text: str, found: "ConditionRef") -> None:
        super().__init__(text)
        self.found = found
        self.coverage = found.coverage


def _digest(kind: str, body: object) -> str:
    return "sha256:" + sha256_hex(canonical_json({"kind": kind, "body": body}))


def _now() -> datetime:
    return datetime.now(UTC)


def _client() -> httpx.Client:
    return httpx.Client(timeout=CLIENT_TIMEOUT)


def _problems(problems: Problems | Problem) -> str:
    found = (problems,) if isinstance(problems, Problem) else problems
    return "; ".join(p.render() for p in found)


# --- The settings and the log ------------------------------------------------------------


def conditions_settings(settings: Settings) -> ConditionSettings:
    """`constitution/baseline-conditions.yaml`; its defaults, and no lineage, without one."""
    path = settings.root / settings.workspace.habitat.constitution / SETTINGS_FILE
    if not path.is_file():
        return ConditionSettings()
    found = condition_settings(yaml.safe_load(path.read_text(encoding="utf-8")))
    if isinstance(found, tuple):
        raise BaselineError(_problems(found))
    return found


def lineage_of(settings: Settings, name: str) -> tuple[ConditionSettings, LineageSettings]:
    """The settings and the named lineage's condition, or a refusal naming the file."""
    found = conditions_settings(settings)
    chosen = found.baselines.get(name)
    if chosen is None:
        raise BaselineError(
            f"no baseline {name!r} in constitution/{SETTINGS_FILE}: a person names its "
            "department, held-out source and draw there (design note 119)"
        )
    return found, chosen


def baselines_file(path: Path) -> EventStore:
    """A baselines log file: this stack's (`shell.stores.baselines_log`) or an export's. The
    one place a baselines log is opened: it stays a file on every store until note 150 §8
    step 2 moves it."""
    return JsonlEventStore(path, BASELINES_RUN)  # a named file, not the store


def baselines_store(settings: Settings) -> EventStore:
    """The workspace's baselines log, opened with `RunStarted` when new (design note 119),
    and, on the file store, this process marked as its writer as for any run."""
    store = baselines_file(baselines_path(settings.data_dir))
    started = run_started(settings.workspace, BASELINES_RUN, settings.profile, 0)
    store.append_due(lambda log: () if log else (started,), SYSTEM, _now())
    stores = stores_of(settings)
    if data_dir_of(stores) is not None:
        mark_running(stores, BASELINES_RUN)
    return store


def baselines_log(settings: Settings) -> Log:
    """The baselines log as recorded; empty, and nothing created, when there is none."""
    return baselines_file(baselines_path(settings.data_dir)).read()


def pinned_version(log: Log, name: str, number: int | None = None) -> BaselineVersion:
    """Version `number` of a baseline, or its current one (design note 119)."""
    found = lineage(log, name)
    if isinstance(found, tuple):
        raise BaselineError(_problems(found))
    if not found.versions:
        raise BaselineError(
            f"baseline {name!r} has no version yet: the first submission of an experiment "
            f"that names it generates and measures it (design note 134)"
        )
    if number is None:
        return found.versions[-1]
    chosen = next((v for v in found.versions if v.number == number), None)
    if chosen is None:
        raise BaselineError(f"baseline {name!r} has no version {number}")
    return chosen


# --- A version's content: the configuration and the scan ---------------------------------


class _Health(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    name: str
    version: str
    # Design note 130 §7: the digest of the code the service runs, where it reports one.
    code: str = ""


class _Listing(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    tasks: tuple[PoolTask, ...]


def _answer(response: httpx.Response, what: str) -> httpx.Response:
    if response.status_code in TRANSIENT_STATUS:
        raise TransientError(f"{what} failed ({response.status_code}); the service may be down")
    if response.status_code >= 400:
        raise BaselineError(f"{what} failed ({response.status_code}): {response.text[:300]}")
    return response


def _health(http: httpx.Client, services: Registry, name: str) -> _Health | None:
    """A service's health check, or none when it gives none."""
    found = services.services.get(name)
    if found is None:
        return None
    response = http.get(f"{found.url}/healthz")
    if response.status_code != 200:
        return None
    try:
        return _Health.model_validate(response.json())
    except (ValueError, ValidationError):
        return None


def service_version(http: httpx.Client, services: Registry, name: str) -> str:
    """A service's name, version and code digest from its health check; `unreported` when it
    gives none."""
    health = _health(http, services, name)
    if health is None:
        return UNREPORTED
    return " ".join(p for p in (health.name, health.version, health.code) if p)


def episode_code(http: httpx.Client, services: Registry) -> str | None:
    """The code on the episode path, the env runtime's and the rollout's digests, when both
    report one (design note 130 §7); none otherwise, so a scan without it keeps its ids."""
    codes = {name: _health(http, services, name) for name in ("env", "rollout")}
    if any(h is None or not h.code for h in codes.values()):
        return None
    return _digest("episode-code", {n: h.code for n, h in codes.items() if h is not None})


def _agent_setup(
    settings: Settings,
    services: Registry,
    http: httpx.Client,
    agent: AgentManifest,
    active: Callable[[str, Literal["context", "harness"]], str | None],
    harnesses: dict[str, HarnessInfo],
) -> AgentSetup:
    """An agent's active context and harness in the workspace's own run; before it has one,
    the seed it would be given (stored, not registered), so its id is the one an episode will
    register (B020.9, B040.6)."""

    def described() -> HarnessInfo:
        if agent.harness not in harnesses:
            harnesses[agent.harness] = harness_info(http, services, agent.harness)
        return harnesses[agent.harness]

    store = artefact_store(settings)
    context = active(agent.id, "context")
    if context is None:
        seed = seed_context(agent, described().modules)
        if isinstance(seed, Problem):
            raise BaselineError(seed.render())
        context = put_context(store, seed)
    harness = active(agent.id, "harness")
    if harness is None:
        harness = put_profile(store, seed_harness(agent, described().profile or HarnessSettings()))
    return AgentSetup(context=context, harness=harness, model=PROFILE_ROUTE)


def _file_digest(kind: str, path: Path) -> str:
    if not path.is_file():
        return "absent"
    return _digest(kind, json.loads(path.read_text(encoding="utf-8")))


def _customer_routes(settings: Settings) -> str:
    """The customer simulator's route on every profile, so the scan is the same whichever
    profile a condition is measured on; the fingerprint names the one a condition used."""
    return _routes(settings, "customer.", "customer-routes")


def _agent_routes(settings: Settings) -> str:
    """The agents' routes on every profile, all of each route (its reasoning effort, thinking
    budget and answer bound with its model), so a profile whose agents' route changes is a new
    scan (design note 130 §8)."""
    return _routes(settings, "agent.", "agent-routes")


def _routes(settings: Settings, prefix: str, kind: str) -> str:
    models = settings.workspace.models
    body: dict[str, dict[str, object]] = {}
    for profile in sorted(models.profiles):
        routes = resolve_routes(models, profile)
        if isinstance(routes, tuple):
            continue
        body[profile] = {
            role: models.profiles[profile][pattern].model_dump(mode="json")
            for role, pattern in sorted(routes.items())
            if role.startswith(prefix)
        }
    return _digest(kind, body)


def _catalogue(settings: Settings) -> str:
    """Every department's catalogue digest in the split lock, and the pools' declarations."""
    lock = split_lock(settings)
    pools = settings.root / settings.workspace.habitat.constitution / POOLS_FILE
    body = {
        "splits": {d: entry.catalogue for d, entry in sorted(lock.departments.items())}
        if lock is not None
        else None,
        "pools": yaml.safe_load(pools.read_text(encoding="utf-8")) if pools.is_file() else None,
    }
    return _digest("catalogue", body)


def _people(settings: Settings) -> dict[str, str]:
    """Each persona's digest without its route, which is the profile's (note 084)."""
    found = read_personas(settings.root, settings.workspace)
    if found is None:
        return {}
    if found.problems:
        raise BaselineError(_problems(found.problems))
    return {p.name: persona_digest(p, None) for p in found.personas}


def current_content(
    settings: Settings, services: Registry, client: Client | None = None
) -> BaselineContent:
    """The workspace's as-is content, which a person adopts as a version (design note 119).

    The configuration: every agent's active context and harness in the workspace's own run,
    the model choice (the profile's own routes), and the organisation. The scan: the pack as
    the environment runtime reports its departments, the catalogue (the split lock's
    catalogue digests and the pools), the tool lock, the personas, the customer simulator's
    routes, the grader's version and the reward basis. Nothing in it depends on the profile:
    a condition is one version's content measured on one profile."""
    workspace = settings.workspace
    found = registry(event_store(settings, workspace.habitat.name).read())

    def active(agent: str, layer: Literal["context", "harness"]) -> str | None:
        return active_artefact(found, agent, layer)

    harnesses: dict[str, HarnessInfo] = {}
    with (client or _client)() as http:
        agents = {
            a.id: _agent_setup(settings, services, http, a, active, harnesses)
            for a in sorted(workspace.agents, key=lambda a: a.id)
        }
        departments: object = _answer(
            http.get(f"{services.services['env'].url}/departments"), "listing the departments"
        ).json()
        grader = service_version(http, services, "grader")
        code = episode_code(http, services)
    constitution = settings.root / workspace.habitat.constitution
    return BaselineContent(
        configuration=Configuration(
            agents=agents,
            organisation=organisation_field(
                settings.root,
                workspace,
                _digest("organisation", workspace.org.model_dump(mode="json")),
            ),
        ),
        scan=Scan(
            pack=_digest("pack", departments),
            catalogue=_catalogue(settings),
            tools=_file_digest("tools", constitution / TOOL_LOCK_FILE),
            people=_people(settings),
            customer_route=_customer_routes(settings),
            grader=grader,
            reward_basis=_digest("reward", reward_handoffs(settings).model_dump(mode="json")),
            episode_code=code,
            agent_routes=_agent_routes(settings),
        ),
    )


def fingerprint(
    settings: Settings, services: Registry, content: BaselineContent, client: Client | None = None
) -> Fingerprint:
    """What reaches a condition's episodes on the settings' profile (design note 119): each
    agent and customer role's model, the customer's routes, the version's prompts and harness
    profiles, its tool, pack and catalogue digests, the code on the episode path (the env
    runtime and the rollout, which interprets the harness), the gateway settings that reach a
    call, the price table's date, the report code, the grader and the code's commit. The
    provider's returned model versions are the items' own (`recorded_fingerprint`)."""
    workspace = settings.workspace
    models = workspace.models
    routes = resolve_routes(models, settings.profile)
    if isinstance(routes, tuple):
        raise BaselineError(_problems(routes))
    table = models.profiles[settings.profile]
    reaching = {r: p for r, p in sorted(routes.items()) if r.startswith(("agent.", "customer."))}
    with (client or _client)() as http:
        code = {name: service_version(http, services, name) for name in ("env", "rollout")}
    agents = content.configuration.agents
    return Fingerprint(
        routes={role: table[pattern].model for role, pattern in reaching.items()},
        returned_models={},
        customer_route=_digest(
            "customer-route",
            {
                role: table[pattern].model_dump(mode="json")
                for role, pattern in reaching.items()
                if role.startswith("customer.")
            },
        ),
        prompts=_digest("prompts", {a: s.context for a, s in sorted(agents.items())}),
        harness=_digest("harness", {a: s.harness for a, s in sorted(agents.items())}),
        tools=content.scan.tools,
        pack=content.scan.pack,
        catalogue=content.scan.catalogue,
        episode_code=_digest("episode-code", code),
        gateway=_digest(
            "gateway",
            {
                "transport": settings.transport,
                "backends": {k: b.model_dump(mode="json") for k, b in models.backends.items()},
                "budgets": workspace.budgets.model_dump(mode="json"),
            },
        ),
        prices=workspace.prices.retrieved if workspace.prices is not None else "none",
        report_code=f"habitat-control {__version__}",
        grader=content.scan.grader,
        code_version=commit_of(settings.root) or "",
    )


# --- Adoption: a person moves the pointer ------------------------------------------------


def adopt(
    settings: Settings,
    services: Registry | None,
    name: str,
    reason: BaselineReason,
    *,
    actor: Actor,
    cites: Sequence[str] = (),
    to: int | None = None,
    note: str = "",
    client: Client | None = None,
) -> BaselineVersionAdopted:
    """A person adopts the next version of a baseline (B119.12): a new scan of the workspace,
    the workspace after a person took in an experiment's candidates (`incorporate`, citing
    the run), or an earlier version's content again (`rollback`, `to`), which reuses its
    condition (B119.17). Only a person's actor is recorded; the log refuses any other, an
    adoption without its reason's citations and a parent that is no longer current (B119.1).
    Nothing is played; only a scan needs the services."""
    lineage_of(settings, name)
    found = lineage(baselines_log(settings), name)
    if isinstance(found, tuple):
        raise BaselineError(_problems(found))
    if reason == "rollback":
        if to is None:
            raise BaselineError("a rollback names the version it adopts again (--to N)")
        event = rollback(found, to, note=note)
        if isinstance(event, BaselineVersionAdopted) and cites:
            event = event.model_copy(update={"cites": (*event.cites, *cites)})
    else:
        if to is not None:
            raise BaselineError("--to names the version a rollback adopts again")
        if reason == "incorporate" and not cites:
            raise BaselineError(
                "an incorporation cites the experiment run and the candidates it takes in "
                "(--cites; B119.1)"
            )
        if services is None:
            raise BaselineError("a scan reads the env runtime, the rollout and the grader")
        content = current_content(settings, services, client)
        scanned = _scanned(content) if reason == "new_scan" else ()
        event = adoption(found, content, reason, cites=(*cites, *scanned), note=note)
    if isinstance(event, tuple):
        raise BaselineError(_problems(event))
    try:
        baselines_store(settings).append(event, actor, _now())
    except StoreError as error:
        raise BaselineError(str(error)) from error
    return event


# --- Generated versions: what an experiment's submission records (design note 134) ------


def _scanned(content: BaselineContent) -> tuple[str, ...]:
    return (
        f"pack:{content.scan.pack}",
        f"catalogue:{content.scan.catalogue}",
        f"tools:{content.scan.tools}",
    )


def generate(
    settings: Settings,
    services: Registry,
    name: str,
    *,
    cites: Sequence[str] = (),
    record: bool = True,
    client: Client | None = None,
) -> BaselineVersionAdopted | None:
    """The version an experiment needs (B134.3, B134.5): the workspace scanned now, as the
    lineage's next version when it has none or the current one's content differs, recorded by
    the system as a generated new scan; none when the content is the current version's
    (B134.4). `record=False` answers what a submission would record and records nothing
    (B134.6)."""
    lineage_of(settings, name)
    found = lineage(baselines_log(settings), name)
    if isinstance(found, tuple):
        raise BaselineError(_problems(found))
    content = current_content(settings, services, client)
    if found.current is not None and found.current.content_id == content_id(content):
        return None
    event = adoption(
        found,
        content,
        "new_scan",
        cites=(*cites, *_scanned(content)),
        note="generated when an experiment needed it (design note 134)",
        source="generated",
    )
    if isinstance(event, tuple):
        raise BaselineError(_problems(event))
    if record:
        try:
            baselines_store(settings).append(event, SYSTEM, _now())
        except StoreError as error:
            raise BaselineError(str(error)) from error
    return event


@dataclass(frozen=True, slots=True)
class Prepared:
    """What an experiment's submission did to its baseline (design note 134): the version it
    generated (none when the current one holds), the measure job its lab jobs need (none
    when the condition is complete), and the condition's missing items."""

    baseline: str
    generated: BaselineVersionAdopted | None
    measure: "Submitted | None"
    missing: int


def experiment_baseline(
    settings: Settings,
    services: Registry,
    name: str,
    *,
    budget_eur: float,
    workspace: str,
    direct: bool,
    cites: Sequence[str] = (),
    client: Client | None = None,
) -> Prepared:
    """Bring an experiment's baseline up to date before its lab jobs (B134.3 to B134.5): a
    generated version when the workspace's content is not the current version's, then a
    measure job under the spec's budget when the condition lacks items on the profile,
    joining one already queued."""
    generated = generate(settings, services, name, cites=cites, client=client)
    found = condition_of(settings, services, name, client=client)
    covered = found.coverage.covered
    measure = submit_measure(
        settings, name, budget_eur=budget_eur, workspace=workspace, direct=direct,
        actor=SYSTEM, covered=covered,
    )  # fmt: skip
    return Prepared(
        baseline=name,
        generated=generated,
        measure=measure,
        missing=len(found.coverage.missing),
    )


# --- The tasks a condition holds, and the lookup before phase 2 --------------------------


def _pool_listing(
    settings: Settings, services: Registry | None, chosen: LineageSettings, client: Client
) -> tuple[PoolTask, ...]:
    """The pool's listing as the environment runtime reports it (note 104 §3)."""
    pool_name = chosen.held_out.pool or ""
    path = settings.root / settings.workspace.habitat.constitution / POOLS_FILE
    if not path.is_file():
        raise BaselineError(f"the held-out pool {pool_name!r} needs constitution/{POOLS_FILE}")
    departments = [d.id for d in settings.workspace.org.departments]
    pools = load_pools(yaml.safe_load(path.read_text(encoding="utf-8")), departments)
    if isinstance(pools, tuple):
        raise BaselineError(_problems(pools))
    pool = pools.pools.get(pool_name)
    if pool is None:
        raise BaselineError(f"no pool {pool_name!r} in constitution/{POOLS_FILE}")
    if pool.department != chosen.department:
        raise BaselineError(
            f"pool {pool_name!r} serves {pool.department}, not the baseline's {chosen.department}"
        )
    if services is None:
        raise BaselineError(f"the pool {pool_name!r} is listed by the env runtime: start it")
    url = f"{services.services['env'].url}/departments/{pool.department}/pools/{pool.task_set}"
    with client() as http:
        response = _answer(http.get(url), f"listing the pool {pool_name!r}")
    return _Listing.model_validate(response.json()).tasks


def _journey_listing(
    services: Registry | None, chosen: LineageSettings, client: Client
) -> tuple[PoolTask, ...]:
    """A journeys source's listing as the env runtime reports it (note 119 amendment of 21 Oct
    2026): the journeys, or one company's steps of them."""
    source = chosen.held_out.journeys
    assert source is not None
    if services is None:
        raise BaselineError("journeys are listed by the env runtime: start it")
    url = f"{services.services['env'].url}/departments/{source.department}/journeys/listing"
    params = {
        "form": source.form,
        **({"company": source.company} if source.company else {}),
        **({"layout": source.layout} if source.layout else {}),
    }
    with client() as http:
        response = _answer(http.get(url, params=params), f"listing {held_out_name(chosen)!r}")
    return _Listing.model_validate(response.json()).tasks


def condition_tasks(
    settings: Settings,
    services: Registry | None,
    chosen: LineageSettings,
    client: Client | None = None,
) -> tuple[PoolDraw, tuple[NeededTask, ...]]:
    """A lineage's held-out draw and every task its condition holds: the draw's, block by
    block, then the selection split's (design notes 104 and 119). A pool's listing comes from
    the env runtime; a department's evaluation split from the split lock."""
    lock = split_lock(settings)
    if lock is None:
        raise BaselineError("the workspace has no split lock: run habitat splits draw")
    listing = (
        _pool_listing(settings, services, chosen, client or _client)
        if chosen.held_out.pool is not None
        else _journey_listing(services, chosen, client or _client)
        if chosen.held_out.journeys is not None
        else None
    )
    drawn = held_out_draw(chosen, lock, listing)
    if isinstance(drawn, tuple):
        raise BaselineError(_problems(drawn))
    needed = condition_needs(chosen, lock, drawn)
    if isinstance(needed, Problem):
        raise BaselineError(needed.render())
    return drawn, needed


@dataclass(frozen=True, slots=True)
class ConditionRef:
    """One version's condition on the settings' profile, as an experiment reads it: its key
    and id, the lineage's draw and the tasks needed, its index, what it lacks of them, the
    fingerprint it was measured with (none before its first item) and its flags and waivers."""

    baseline: str
    version: BaselineVersion
    key: ConditionKey
    condition: str
    lineage: LineageSettings
    draw: PoolDraw
    needed: tuple[NeededTask, ...]
    index: ConditionIndex
    coverage: Coverage
    recorded: Fingerprint | None
    status: ConditionStatus
    repeats: int


def _recorded_costs(index: ConditionIndex) -> list[float]:
    return [
        entry.item.cost_usd
        for repeats in index.items.values()
        for entry in repeats.values()
        if entry.item.cost_usd is not None
    ]


def condition_of(
    settings: Settings,
    services: Registry | None,
    name: str,
    *,
    version: int | None = None,
    needed: Sequence[NeededTask] | None = None,
    client: Client | None = None,
) -> ConditionRef:
    """A version's condition on the settings' profile and its coverage of `needed` (every task
    the lineage's condition holds when none). Reads only: plays and records nothing, and
    creates no log. The estimate is the condition's mean recorded cost per item, else the
    lineage's prior."""
    conditions, chosen = lineage_of(settings, name)
    log = baselines_log(settings)
    found = pinned_version(log, name, version)
    key = ConditionKey(
        behaviour_id=found.behaviour_id,
        profile=settings.profile,
        customers=chosen.customers,
        team=chosen.team,
    )
    condition = condition_id(key.behaviour_id, key.profile, key.customers, key.team)
    drawn, holds = condition_tasks(settings, services, chosen, client)
    index = condition_index(log, condition)
    tasks = tuple(needed) if needed is not None else holds
    prior = None if _recorded_costs(index) else chosen.episode_usd
    return ConditionRef(
        baseline=name,
        version=found,
        key=key,
        condition=condition,
        lineage=chosen,
        draw=drawn,
        needed=tasks,
        index=index,
        coverage=coverage(index, tasks, lineage_repeats(conditions, chosen), usd_per_episode=prior),
        recorded=recorded_fingerprint(log, index),
        status=condition_status(log, key),
        repeats=lineage_repeats(conditions, chosen),
    )


def missing_text(found: ConditionRef) -> str:
    """What a condition lacks, for a refusal or a plan: the tasks, their episodes and the
    estimated cost (B119.2)."""
    missing = found.coverage.missing
    by_task: dict[tuple[str, str], list[MissingItem]] = {}
    for item in missing:
        by_task.setdefault((item.department, item.task_id), []).append(item)
    estimate = found.coverage.estimated_usd
    cost = "unknown" if estimate is None else f"${estimate:.2f}"
    basis = (
        "at its mean recorded cost per item"
        if _recorded_costs(found.index)
        else f"at the baseline's prior of ${found.lineage.episode_usd:.2f} an episode"
    )
    head = f"{len(by_task)} tasks, {len(missing)} episodes missing, estimated {cost} {basis}"
    lines = [
        f"  {department}/{task} ({items[0].part}"
        + (f", block {items[0].block}" if items[0].block is not None else "")
        + f"): repeat {', '.join(str(i.repeat) for i in items)}"
        for (department, task), items in by_task.items()
    ]
    return "\n".join((head, *lines))


def require_condition(
    settings: Settings,
    services: Registry | None,
    name: str,
    *,
    version: int | None = None,
    needed: Sequence[NeededTask] | None = None,
    client: Client | None = None,
) -> ConditionRef:
    """What a comparison calls before phase 2 (B119.2): the pinned version's condition on the
    run's profile, covering the tasks the run needs (every task the lineage's condition holds
    when `needed` is none). When it falls short, `ConditionMissingError` names the missing
    tasks, their episodes and their estimated cost; nothing is played, recorded or created,
    and only a person's `habitat baseline measure` tops it up. Fingerprint changes, flags and
    the sentinel are the caller's to read (`read_condition`, B119.3)."""
    found = condition_of(settings, services, name, version=version, needed=needed, client=client)
    if found.coverage.covered:
        return found
    raise ConditionMissingError(
        f"version {found.version.number} of baseline {name!r} has no condition covering "
        f"the run's tasks on profile {settings.profile!r} (condition {found.condition}): "
        f"{missing_text(found)}\nNothing was played. A person measures it with "
        f"`habitat baseline measure {name} --budget EUR` (design note 119).",
        found,
    )


# --- Measuring: the `measure` job --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Submitted:
    """A measure request: the job submitted, or the one it joined and that job's status."""

    job: Job
    joined: bool
    status: JobStatus


@contextmanager
def _locked(path: Path, wait: Callable[[], None] = lambda: None) -> Generator[None]:
    """The file's exclusive lock for the block; `wait` is told when another holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            wait()
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def submit_measure(
    settings: Settings,
    name: str,
    *,
    budget_eur: float | None,
    workspace: str,
    direct: bool,
    actor: Actor,
    version: int | None = None,
    covered: bool = False,
) -> Submitted | None:
    """A person's request to measure a version's condition, as a `measure` job (B119.7). A
    request for a condition whose job is queued, running or paused joins that job and submits
    nothing; a condition that is `covered` needs no job (none returned); otherwise the job is
    submitted under the request's budget, which it needs. The check and the submission hold
    one lock, so two requests at once submit one job."""
    _, chosen = lineage_of(settings, name)
    found = pinned_version(baselines_log(settings), name, version)
    condition = condition_id(found.behaviour_id, settings.profile, chosen.customers, chosen.team)
    store = job_store(settings.data_dir)
    with _locked(scheduler_dir(settings.data_dir) / "measure.lock"):
        joining = next(
            (
                view
                for view in fold_jobs(store.read()).jobs
                if isinstance(view.job.spec, MeasureJob)
                and view.job.spec.condition == condition
                and view.status in JOINABLE
            ),
            None,
        )
        if joining is not None:
            return Submitted(job=joining.job, joined=True, status=joining.status)
        if covered:
            return None
        if budget_eur is None:
            raise BaselineError(
                "a condition is measured under a budget of its own, set by the person who "
                "asks for it: pass --budget EUR (design note 119)"
            )
        spec = MeasureJob(
            baseline=name, version=found.number, condition=condition, budget_eur=budget_eur
        )
        job = make_job(
            spec,
            workspace=settings.workspace,
            workspace_path=workspace,
            profile=settings.profile,
            direct=direct,
            salt=f"{_now().isoformat()}-{condition}",
        )
        store.append(JobSubmitted(job=job), actor, _now())
    return Submitted(job=job, joined=False, status="queued")


@dataclass(frozen=True, slots=True)
class Measured:
    """What one measurement did: the items it played and recorded, what the condition still
    lacks, and why it stopped early: its budget (`stopped`) or a request to stop
    (`interrupted`). `meter` is the account's meter it was admitted on."""

    baseline: str
    version: int
    condition: str
    account: str
    played: int
    recorded: tuple[ConditionItemRecorded, ...]
    coverage: Coverage
    stopped: str | None = None
    interrupted: bool = False
    meter: RunMeter | None = None


def _measurable(path: str) -> bool:
    """A content field a measurement may differ from the workspace in: the task catalogue
    (its new tasks are measured), and the agents' contexts and harness profiles, which are
    played from the version itself."""
    return path == "scan.catalogue" or (
        path.startswith("configuration.agents.") and path.endswith((".context", ".harness"))
    )


def _refuse_drift(
    settings: Settings, services: Registry, name: str, found: BaselineVersion, client: Client
) -> None:
    """A condition is measured only on the content its version adopted: when the workspace
    has changed in any other field, a person adopts a new scan first (design note 119)."""
    changed = [
        p
        for p in version_diff(found.content, current_content(settings, services, client))
        if not _measurable(p)
    ]
    if changed:
        raise BaselineError(
            f"the workspace no longer matches version {found.number} of baseline {name!r} in "
            f"{', '.join(changed)}: its condition is measured only as adopted. A person adopts "
            f"a new scan first (habitat baseline adopt {name} --reason new_scan)"
        )


def _agent(settings: Settings, chosen: LineageSettings) -> str:
    if chosen.agent is not None:
        return chosen.agent
    found = next((a.id for a in settings.workspace.agents if chosen.department in a.badges), None)
    if found is None:
        raise BaselineError(f"no agent holds the {chosen.department} badge")
    return found


def frozen_artefacts(
    settings: Settings, content: BaselineContent, agent: str
) -> tuple[AgentContext, HarnessProfile]:
    """The version's own context and harness profile for the agent it measures."""
    setup = content.configuration.agents.get(agent)
    if setup is None:
        raise BaselineError(f"the version's configuration has no agent {agent!r}")
    store = artefact_store(settings)
    try:
        return get_context(store, setup.context), get_profile(store, setup.harness)
    except ArtefactError as error:
        raise BaselineError(f"{error}: the version's artefacts are not in this stack") from error


def _spent_before(index: ConditionIndex, account: str) -> float:
    return math.fsum(
        entry.item.cost_usd
        for repeats in index.items.values()
        for entry in repeats.values()
        if entry.item.run == account and entry.item.cost_usd is not None
    )


def condition_meter(
    settings: Settings,
    conditions: ConditionSettings,
    chosen: LineageSettings,
    account: str,
    budget_eur: float,
    index: ConditionIndex,
) -> RunMeter:
    """The condition's own account and cap (note 103 §8): every call is tagged with the
    account `baseline-<name>-v<n>`, and every episode is admitted against the one cap named
    `baseline`, never a run's or an experiment's. The cap is on all the account has spent, so
    a resumed job keeps its budget: from the usage stream's records when the stack mounts it,
    else from the costs of the account's recorded items (the meter is then partial)."""
    path = stream_path(settings.environ)
    refusal = stream_refusal(settings.profile, path)
    if refusal is not None:
        raise BaselineError(refusal)
    stream = path if path is not None and path.parent.is_dir() else None
    costs = _recorded_costs(index)
    cap = Cap(
        name=SCOPE,
        cap=budget_eur * conditions.usd_per_eur,
        headroom=HEADROOM,
        others=0.0 if stream is not None else _spent_before(index, account),
    )
    return RunMeter.open(
        settings.data_dir / account, account, stream, settings.workspace.prices,
        caps=(cap,), estimate_usd=math.fsum(costs) / len(costs) if costs else chosen.episode_usd,
        born=_born(stores_of(settings), account),
    )  # fmt: skip


def _born(stores: Stores, run: str) -> datetime | None:
    """When the run began: its log's first event (B103.11, amended 25 Oct 2026); none before
    its first event is written. `shell.meter.run_born` through the stores."""
    log = read_log(stores, run)
    return log[0].at if log else None


def _outcome(report: GradeReport) -> tuple[ItemOutcome, str]:
    match report.outcome:
        case "pass":
            return "pass", ""
        case "fail":
            return "fail", ""
        case "tamper":
            # The agent's own doing: a failure of the as-is system, named as what it was.
            return "fail", f"tamper alarm: {report.alarm.reason}" if report.alarm else "tamper"
        case "ungradable":
            return "ungradable", report.reason or "ungradable"


def _tokens(done: Finished) -> tuple[RoleTokens, ...]:
    usages: tuple[Usage, ...] = (
        *(done.summary.usage if done.summary else ()),
        *((done.record.customer_usage,) if done.record.customer_usage is not None else ()),
    )
    return tuple(
        RoleTokens(
            role=u.role,
            calls=u.calls,
            input_tokens=u.input_tokens,
            cached_input_tokens=u.cached_input_tokens,
            output_tokens=u.output_tokens,
            returned_models=u.returned_models,
        )
        for u in usages
    )


def _journey_agents(settings: Settings, chosen: LineageSettings) -> tuple[str, ...]:
    """B143.38: every agent a lineage's journeys can seat: its companies' agents, else its
    environment's, with each team's seats."""
    treatment = chosen.journey
    environment = process_environment(settings.workspace.org, chosen.department)
    agents = (dict(treatment.companies) if treatment is not None else {}) or (
        dict(environment.agents) if environment is not None else {}
    )
    teams = settings.workspace.org.teams
    seated = set(agents.values()) | {
        r.agent for company in agents if company in teams for r in teams[company].roles
    }
    return tuple(sorted(seated))


def _journey_tokens(played: JourneyFinished) -> tuple[RoleTokens, ...]:
    """Every visit's tokens of a journey, the company agent's and the customer's, in order
    (note 127 §6)."""
    return tuple(token for finished in played.steps for token in _tokens(finished))


def _item_event(
    found: BaselineVersion,
    profile: str,
    condition: str,
    account: str,
    item: MissingItem,
    done: Finished,
    cost: float | None,
) -> ConditionItemRecorded:
    """One played item as the baselines log records it: its verdict, its tokens by role and
    class with the model versions returned, its cost (agent and customer, none when a role
    has no price) and its seconds, beside the archive the process simulation replays."""
    outcome, reason = _outcome(done.report)
    return ConditionItemRecorded(
        condition=condition, baseline=found.baseline, version=found.number, profile=profile,
        part=item.part, department=item.department, task_id=item.task_id,
        task_digest=item.task_digest, repeat=item.repeat, block=item.block,
        episode_id=done.episode_id, run=account, trajectory=done.trajectory, outcome=outcome,
        reason=reason, tokens=_tokens(done), cost_usd=cost, seconds=done.seconds,
    )  # fmt: skip


def _holds(log: Log, condition: str, digest: str, repeat: int) -> bool:
    return any(
        isinstance(e.payload, ConditionItemRecorded)
        and (e.payload.condition, e.payload.task_digest, e.payload.repeat)
        == (condition, digest, repeat)
        for e in log
    )


def measure_condition(
    settings: Settings,
    services: Registry,
    name: str,
    *,
    budget_eur: float,
    version: int | None = None,
    client: Client | None = None,
    stopping: Callable[[], bool] = lambda: False,
    sleep: Callable[[float], None] = time.sleep,
    notify: Callable[[str], None] = lambda _: None,
) -> Measured:
    """Play every item a version's condition lacks on the settings' profile, and record each
    once (B119.7, B119.9, B119.15).

    - One process at a time measures a condition: a second waits for the first, then finds
      its items recorded. An item's episode id is the same in every run, and an item already
      recorded is never played again, whatever its outcome, so a run again, resumed or
      concurrent plays nothing twice; a task the baseline failed is never played again.
    - The fingerprint is recorded before the first item; the workspace must still match the
      version's content outside the task catalogue and the agents' artefacts, which are the
      version's own.
    - Episodes run in the run `baseline-<name>-v<n>` on the version's context and harness
      profile, held-out tasks as held-out (note 104), no judges, each admitted on the
      condition's own meter. An infrastructure failure is retried and never recorded; when it
      persists, `TransientError` stops the measurement, and it resumes later.
    - The cap stops it cleanly (`stopped`); `stopping` stops it between items
      (`interrupted`). A spent gateway budget or a defect raises, for a person.
    """
    conditions, chosen = lineage_of(settings, name)
    found = pinned_version(baselines_log(settings), name, version)
    condition = condition_id(found.behaviour_id, settings.profile, chosen.customers, chosen.team)
    account = condition_account(name, found.number)
    connect = client or _client
    writers = settings.data_dir / BASELINES_RUN / WRITERS / f"{condition[7:39]}.lock"
    with _locked(writers, lambda: notify(f"waiting: condition {condition} is being measured")):
        before = condition_of(settings, services, name, version=found.number, client=connect)
        if before.coverage.covered:
            return Measured(
                baseline=name, version=found.number, condition=condition, account=account,
                played=0, recorded=(), coverage=before.coverage,
            )  # fmt: skip
        _refuse_drift(settings, services, name, found, connect)
        store = baselines_store(settings)
        if not fingerprinted(store.read(), condition):
            measured_with = ConditionFingerprinted(
                condition=condition,
                fingerprint=fingerprint(settings, services, found.content, connect).model_dump(
                    mode="json"
                ),
            )
            store.append_due(
                lambda log: () if fingerprinted(log, condition) else (measured_with,),
                SYSTEM,
                _now(),
            )
        meter = condition_meter(settings, conditions, chosen, account, budget_eur, before.index)
        playing = replace(settings, meter=meter, judges=None)
        # A lineage over journeys has no agent of its own: each visit's company agent plays on
        # the version's artefacts (note 127 §6).
        agent = _agent(settings, chosen) if chosen.journey is None else ""
        context, profile = (
            frozen_artefacts(settings, found.content, agent) if agent else (None, None)
        )
        recorded: list[ConditionItemRecorded] = []
        known = _recorded_costs(before.index)

        def one(item: MissingItem) -> tuple[None, int, int]:
            if stopping():
                return None, 0, 0
            if chosen.journey is not None:
                return journey_item(item)
            done = retrying(
                lambda: run_episode(
                    playing, services, department=item.department, task_id=item.task_id,
                    agent=agent, seed=item.repeat, run_id=account, client=connect,
                    context=context, profile=profile, with_baselines=False, meter_work=WORK,
                    episode_id=item_episode_id(condition, item.task_digest, item.repeat),
                    # A journeys source's steps keep their own split (note 119 amendment).
                    held_out=item.part == "held_out" and chosen.held_out.journeys is None,
                    customer_member=condition_member(chosen.customers, item.repeat),
                    team=chosen.team,
                ),
                sleep=sleep,
                notify=notify,
            )  # fmt: skip
            cost = archive_witness(settings, done.summary, done.record)[0]
            event = _item_event(found, settings.profile, condition, account, item, done, cost)
            appended = store.append_due(
                lambda log: (
                    () if _holds(log, condition, item.task_digest, item.repeat) else (event,)
                ),
                SYSTEM,
                _now(),
            )
            if appended:
                recorded.append(event)
                notify(f"{item.department}/{item.task_id} repeat {item.repeat}: {event.outcome}")
                # Note 103 §5: the estimate admission decides on stays the mean recorded cost.
                costs = [*known, *(r.cost_usd for r in recorded if r.cost_usd is not None)]
                if costs:
                    meter.estimate_usd = math.fsum(costs) / len(costs)
            usage = done.summary.usage if done.summary else ()
            return None, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

        def journey_item(item: MissingItem) -> tuple[None, int, int]:
            """A journey lineage's item (B127.5): the journey played visit by visit on the
            version's own artefacts of every visited company's agent, recorded with the
            journey's outcome and every visit's tokens, cost and seconds."""
            treatment = chosen.journey
            assert treatment is not None
            environment = process_environment(settings.workspace.org, chosen.department)
            agents = dict(treatment.companies) or (
                dict(environment.agents) if environment is not None else {}
            )
            journey = fetch_journey(services, chosen.department, item.task_id, connect)
            # Design note 143: a store's team plays its visits, each seat on the version's own
            # artefacts too.
            teams = settings.workspace.org.teams
            players = set(agents.values()) | {
                r.agent for s in journey.steps if s.company in teams for r in teams[s.company].roles
            }
            frozen = {a: frozen_artefacts(settings, found.content, a) for a in sorted(players)}
            played = retrying(
                lambda: run_journey(
                    playing, services, journey, agents, run_id=account, seed=item.repeat,
                    client=connect, meter_work=WORK, frozen=frozen,
                    episode_id=item_episode_id(condition, item.task_digest, item.repeat),
                ),
                sleep=sleep,
                notify=notify,
            )  # fmt: skip
            costs = [archive_witness(settings, f.summary, f.record)[0] for f in played.steps]
            cost = math.fsum(c for c in costs if c is not None) if None not in costs else None
            first = played.steps[0]
            event = _item_event(found, settings.profile, condition, account, item, first, cost)
            failed = [
                f"{s.plan.department}: {s.report.outcome}"
                for s in played.steps
                if s.report.outcome != "pass"
            ]
            outcome: ItemOutcome = (
                "ungradable"
                if played.outcome == "ungradable"
                else ("pass" if played.outcome == "pass" else "fail")
            )
            event = event.model_copy(
                update={
                    "outcome": outcome,
                    "reason": "; ".join(failed),
                    "tokens": _journey_tokens(played),
                    "seconds": played.seconds,
                }
            )
            if store.append_due(
                lambda log: (
                    () if _holds(log, condition, item.task_digest, item.repeat) else (event,)
                ),
                SYSTEM,
                _now(),
            ):
                recorded.append(event)
                notify(f"{item.task_id} repeat {item.repeat}: {event.outcome}")
            usage = [u for f in played.steps if f.summary for u in f.summary.usage]
            return None, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

        stopped: str | None = None
        try:
            run_paced(
                before.coverage.missing,
                one,
                slot_pools(settings.workspace),
                lambda _: (
                    journey_claim(
                        settings.workspace, settings.profile, _journey_agents(settings, chosen)
                    )
                    if chosen.journey is not None
                    else episode_claim(settings.workspace, settings.profile, agent)
                ),
            )
        except MeterRefusedError as error:
            if error.admission.cause != "meter":
                raise
            stopped = error.admission.text
        after = condition_of(settings, services, name, version=found.number, client=connect)
    return Measured(
        baseline=name,
        version=found.number,
        condition=condition,
        account=account,
        played=len(recorded),
        recorded=tuple(recorded),
        coverage=after.coverage,
        stopped=stopped,
        interrupted=stopping() and not after.coverage.covered,
        meter=meter,
    )


# --- Export and import: conditions travel with the workspace (B119.14) -------------------


class _Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[0] = 0
    files: dict[str, str]


@dataclass(frozen=True, slots=True)
class Carried:
    """An export or an import: the log's envelopes, the items and the archives carried, and
    whether an import extended this stack's log."""

    envelopes: int
    items: int
    archives: int
    extended: bool = True


def _file_sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _log_at(path: Path) -> Log:
    """A baselines log file's complete lines with the log's checks (note 094); none when
    absent."""
    try:
        return baselines_file(path).read()
    except StoreError as error:
        raise BaselineError(str(error)) from error


def _archives(log: Log) -> dict[str, tuple[str, str]]:
    """Every archive the log's items name, by its path in an export: the run and the
    archive's digest. A run that is not a plain directory name is refused."""
    found: dict[str, tuple[str, str]] = {}
    for envelope in log:
        item = envelope.payload
        if not isinstance(item, ConditionItemRecorded):
            continue
        if not RUN_NAME.match(item.run) or item.run in (".", ".."):
            raise BaselineError(f"seq {envelope.seq}: {item.run!r} is not a run's name")
        digest = item.trajectory.removeprefix("sha256:")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise BaselineError(f"seq {envelope.seq}: {item.trajectory!r} is not an archive")
        found[f"{item.run}/{TRAJECTORIES}/{digest}.json"] = (item.run, item.trajectory)
    return found


def export_conditions(data_dir: Path, to: Path) -> Carried:
    """Write the baselines log and every archive its items name into `to`, an empty or new
    directory, with a manifest of each file's digest (B119.14). An archive that is missing or
    does not match its name refuses the export. The archives are read from the record's
    stores, whichever holds them; the export is a directory laid out as a data volume."""
    source = baselines_path(data_dir)
    if not source.is_file():
        raise BaselineError(f"no baselines log in {data_dir}: nothing to export")
    if to.exists() and any(to.iterdir()):
        raise BaselineError(f"{to} is not empty: export into a new directory")
    # One read: the log may grow meanwhile, and the export is the copy that was read.
    log_path = BASELINES_LOG.as_posix()
    (to / BASELINES_RUN).mkdir(parents=True, exist_ok=True)
    text = complete_lines(source.read_text(encoding="utf-8"))
    baselines_path(to).write_text(text, encoding="utf-8")
    stores = stores_at(data_dir)
    exported = file_stores(to)
    try:
        log = _log_at(baselines_path(to))
        archives = _archives(log)
        found = {
            path: run_archives(stores, run).read(digest) for path, (run, digest) in archives.items()
        }
        missing = next((path for path, archive in found.items() if archive is None), None)
        if missing is not None:
            raise BaselineError(f"{missing}: an item's archive is missing; nothing exported")
    except (BaselineError, StoreError) as error:
        shutil.rmtree(to / BASELINES_RUN, ignore_errors=True)
        raise BaselineError(str(error)) from error
    for path, (run, _) in archives.items():
        archive = found[path]
        if archive is not None:
            run_archives(exported, run).write(archive)
    files = {path: _file_sha(to / path) for path in (log_path, *sorted(archives))}
    (to / MANIFEST).write_text(
        _Manifest(files=files).model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    items = sum(1 for e in log if isinstance(e.payload, ConditionItemRecorded))
    return Carried(envelopes=len(log), items=items, archives=len(archives))


def _verified(source: Path, manifest: _Manifest, path: str) -> Path:
    found = source / path
    expected = manifest.files.get(path)
    if expected is None or not found.is_file():
        raise BaselineError(f"{path}: not in the export; nothing imported")
    if _file_sha(found) != expected:
        raise BaselineError(f"{path}: its digest does not match the manifest; nothing imported")
    return found


def _diverged(existing: Log, imported: Log) -> None:
    shared = min(len(existing), len(imported))
    seq = next((i for i in range(shared) if existing[i].hash != imported[i].hash), None)
    if seq is not None:
        raise BaselineError(
            f"this stack's baselines log and the export's differ from seq {seq}: they are two "
            "histories, and neither is imported over the other; nothing imported"
        )


def import_conditions(data_dir: Path, source: Path) -> Carried:
    """Bring an export's baselines log and archives into this stack's data (B119.14). Every
    file is checked against the manifest's digest, every archive against its name, and the
    log against this stack's before anything is written; archives are written first, then
    the log. A log this stack holds a part of is extended; one that diverges is refused."""
    try:
        manifest = _Manifest.model_validate_json((source / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValidationError) as error:
        raise BaselineError(f"{source}: not an export of baseline conditions ({error})") from error
    exported = _verified(source, manifest, BASELINES_LOG.as_posix())
    text = complete_lines(exported.read_text(encoding="utf-8"))
    imported = _log_at(exported)
    archives = _archives(imported)
    target = baselines_path(data_dir)
    _diverged(_log_at(target), imported)
    stores = stores_at(data_dir)
    export = file_stores(source)
    try:
        carried: list[tuple[str, str, EpisodeArchive]] = []
        for path, (run, digest) in archives.items():
            _verified(source, manifest, path)
            archive = run_archives(export, run).read(digest)
            if archive is None:
                raise BaselineError(f"{path}: not in the export; nothing imported")
            carried.append((run, digest, archive))
        for run, digest, archive in carried:
            here = run_archives(stores, run)
            if here.read(digest) is None:
                here.write(archive)
    except StoreError as error:
        raise BaselineError(str(error)) from error
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        # Every writer of the log takes this lock: what is read now is what is extended.
        existing = _log_at(target)
        _diverged(existing, imported)
        extended = len(imported) > len(existing)
        if extended:
            handle.seek(0)
            handle.truncate()
            handle.write(text)
            handle.flush()
    items = sum(1 for e in imported if isinstance(e.payload, ConditionItemRecorded))
    return Carried(envelopes=len(imported), items=items, archives=len(archives), extended=extended)
