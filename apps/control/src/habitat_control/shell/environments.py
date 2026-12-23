"""The environment search inside an experiment, and `habitat environment` (design note 027).

Control serves the job API, starts the search in the envsearch app's own environment, and
records what it proposed and how every variant scored, from its own ledger. The adopted
curriculum changes only when a person adopts one, or the system inside an experiment run.
In control's image the envsearch app has an environment of its own, which
`HABITAT_ENVSEARCH_PYTHON` names (design note 100); natively the search runs through uv.
"""

import os
import secrets
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from habitat_core.domain import ToolSpec
from habitat_core.environment import BAND, EnvVariant
from habitat_core.environment_view import environments
from habitat_core.episodes import Usage
from habitat_core.events import Actor
from habitat_core.learning import ArmResult, SearchBudget, SearchPolicy, SearchRequest, SearchResult
from habitat_core.reward import RewardPolicy
from pydantic import BaseModel, ConfigDict

from habitat_control.core.environment import Verdict, adoption, round_events
from habitat_control.shell import services as supervisor
from habitat_control.shell.gate import agent_tasks, reward_policy
from habitat_control.shell.jobs import Ledger, create_jobs_app, serving
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    artefact_store,
    ensure_run,
    manifest,
    resolve,
    resolve_context,
    store_variant,
    tagged,
)
from habitat_control.shell.services import Registry
from habitat_control.shell.store import StoreError
from habitat_control.shell.variants import get_variant

Searcher = Callable[[SearchRequest, str], SearchResult]
Progress = Callable[[str], None]
LEARNER = Actor(kind="learner", id="envsearch")
DESIGN_ROLE = "design.envsearch"
# Design note 100: the interpreter of the envsearch app's own environment in control's image.
ENVSEARCH_PYTHON = "HABITAT_ENVSEARCH_PYTHON"


@dataclass(frozen=True, slots=True)
class EnvironmentRound:
    round_id: str
    arms: tuple[ArmResult, ...]
    rollouts: int
    checks: int
    # Design note 100: what the designer's model used, as the search reported.
    usage: tuple[Usage, ...] = ()


class _Department(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    id: str
    tools: tuple[ToolSpec, ...]
    policy: str = ""


def _silent(_: str) -> None:
    return None


def department_agent(settings: Settings, department: str, agent: str | None) -> str:
    """The frozen agent the search measures: the one named, or the first with the badge."""
    if agent is not None:
        return agent
    for found in sorted(settings.workspace.agents, key=lambda a: a.id):
        if department in found.badges:
            return found.id
    raise EpisodeError(f"no agent has a {department} badge")


def improve_environment(
    settings: Settings,
    services: Registry,
    *,
    department: str,
    run_id: str,
    searcher: Searcher,
    arms: tuple[SearchPolicy, ...],
    budget: SearchBudget,
    agent: str | None = None,
    tasks: tuple[str, ...] = (),
    seed: int = 0,
    band: tuple[float, float] = BAND,
    keep: int = 1,
    verdict: Verdict = "replay",
    pool: tuple[EnvVariant, ...] = (),
    component_writes: str = "refuse",
    reward: RewardPolicy | None = None,
    round_id: str | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
    model_option: str | None = None,
    nearest_outside_band: bool = False,
) -> EnvironmentRound:
    """`model_option` runs every rollout the search asks for on that model option of the
    profile (note 099); the designer's model stays the profile's own. `nearest_outside_band`:
    without a variant in the band, the search keeps its usable variant nearest it (design
    note 144, B144.32)."""
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    owner = manifest(settings, department_agent(settings, department, agent))
    if department not in owner.badges:
        raise EpisodeError(f"{owner.id} has no {department} badge")
    store = ensure_run(settings, run_id, seed)
    named = round_id or f"environment-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"
    env = services.services["env"].url
    with connect() as http:
        context = resolve_context(settings, services, store, owner.id, http)
        assert context is not None
        train = tuple(t for d, t in agent_tasks(http, services, owner, "train") if d == department)
        listed = http.get(f"{env}/departments")
        if listed.status_code >= 400:
            raise EpisodeError(f"listing departments failed: {listed.text[:200]}")
        info = next(
            (_Department.model_validate(d) for d in listed.json() if d["id"] == department), None
        )
        if info is None:
            raise EpisodeError(f"the env runtime has no department {department!r}")
        targets = tasks or train
        unknown = sorted(set(targets) - set(train))
        if unknown:
            raise EpisodeError(f"not train tasks of {department}: {', '.join(unknown)}")
        if not targets:
            raise EpisodeError(f"{department} has no train tasks")
        shape = http.get(f"{env}/departments/{department}/schema", params={"task_id": targets[0]})
    ledger = Ledger()
    token = secrets.token_urlsafe(24)
    app = create_jobs_app(
        settings,
        services,
        run_id=run_id,
        agent=owner,
        token=token,
        reward=reward or reward_policy(settings),
        ledger=ledger,
        client=client,
        component_writes=component_writes,
        model_option=model_option,
        # Design note 103: the search's rollouts and the designer's calls are its work.
        meter_work=named,
    )
    designer = (
        tagged(resolve(settings, DESIGN_ROLE), episode_tag(run_id, named))
        if any(a != "bandit" for a in arms)
        else None
    )
    request = SearchRequest(
        department=department,
        round=named,
        arms=arms,
        seed=seed,
        agent=owner.id,
        context=context,
        tasks=targets,
        budget=budget,
        band=band,
        keep=keep,
        verdict=verdict,
        policy=info.policy,
        tools=info.tools,
        state_schema=shape.json().get("shape", "") if shape.status_code == 200 else "",
        designer=designer,
        pool=pool,
        jobs_url="http://unset",
        nearest_outside_band=nearest_outside_band,
    )
    with serving(app) as url:
        progress(f"job API at {url}; search started ({', '.join(arms)})")
        result = searcher(request.model_copy(update={"jobs_url": url}), token)
    return record_search(settings, run_id, named, seed, result, ledger, pool, verdict, department)


def record_search(
    settings: Settings,
    run_id: str,
    round_id: str,
    seed: int,
    result: SearchResult,
    ledger: Ledger,
    pool: tuple[EnvVariant, ...],
    verdict: Verdict,
    department: str,
) -> EnvironmentRound:
    """Register every proposal with its parent, then the round's events (B027.9)."""
    store = ensure_run(settings, run_id)
    for variant in pool:
        store_variant(settings, store, variant)
    for arm in result.arms:
        for proposal in arm.proposals:
            parents = (proposal.parent,) if proposal.parent else ()
            store_variant(settings, store, proposal.variant, parents)
    # Score every variant the ledger saw, whether or not the search reported it.
    seen = {j.variant for j in ledger.entries() if j.variant} | {c.variant for c in ledger.checks()}
    used = tuple(get_variant(artefact_store(settings), found) for found in sorted(seen))
    events = round_events(
        department=department,
        round_id=round_id,
        seed=seed,
        result=result,
        jobs=ledger.entries(),
        checks=ledger.checks(),
        pool=(*pool, *used),
        verdict=verdict,
    )
    for event in events:
        store.append(event, LEARNER, datetime.now(UTC))
    return EnvironmentRound(
        round_id=round_id,
        arms=result.arms,
        rollouts=sum(1 for j in ledger.entries() if j.variant is not None),
        checks=len(ledger.checks()),
        usage=result.usage,
    )


def adopt(
    settings: Settings,
    run_id: str,
    department: str,
    variants: tuple[str, ...],
    actor: Actor,
    reason: str,
) -> None:
    """B027.6: the log refuses an adoption by the system outside an experiment run, and any
    variant that was not scored solvable for the department. B102.14: a curriculum already
    in place is not adopted again."""
    store = ensure_run(settings, run_id)
    if environments(store.read()).curricula.get(department, ()) == variants:
        return
    try:
        store.append(adoption(store.read(), department, variants, reason), actor, datetime.now(UTC))
    except StoreError as error:
        raise EpisodeError(str(error)) from error


def search_command(environ: Mapping[str, str], root: Callable[[], Path]) -> tuple[str, ...]:
    """How the search is started: in control's image, the interpreter of the envsearch app's
    own environment that `HABITAT_ENVSEARCH_PYTHON` names (design note 100, as evalsync in
    note 097); natively, `uv run` in the checkout's project, as before (note 027)."""
    python = environ.get(ENVSEARCH_PYTHON)
    if python:
        return (python, "-I", "-m", "habitat_envsearch", "search")
    return (
        "uv", "run", "--frozen", "--project", str(root() / "apps" / "envsearch"),
        "python", "-m", "habitat_envsearch", "search",
    )  # fmt: skip


def subprocess_searcher() -> Searcher:
    """The envsearch app in its own environment; the request (with a model key) on stdin."""

    def run(request: SearchRequest, token: str) -> SearchResult:
        env = {
            **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
            "PYTHON_DOTENV_DISABLED": "1",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "HABITAT_JOBS_TOKEN": token,
        }
        argv = search_command(os.environ, supervisor.repo_root)
        finished = subprocess.run(
            argv,
            input=request.model_dump_json(),
            stdout=subprocess.PIPE,
            text=True,
            env=env,
            check=False,
        )
        if finished.returncode != 0:
            raise EpisodeError(f"the environment search exited with {finished.returncode}")
        lines = [line for line in finished.stdout.splitlines() if line.strip()]
        if not lines:
            raise EpisodeError("the environment search wrote no result")
        return SearchResult.model_validate_json(lines[-1])

    return run
