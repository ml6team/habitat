"""The model frontier over the services (design note 106): a role at a time, in the spec's
order, its arms play batches of fresh selection tasks, the rule drops what it drops, and the
utility people own picks; everything is recorded in the experiment's quarantined run.

The runner reads the run's log before every batch and asks `habitat_core.frontier_spec` what
to do next, so a resumed run plays no recorded batch again and reuses the episodes an
interrupted batch already graded under their names (note 069). Each arm plays a batch's tasks
through `run_episode` with its model choice per module: earlier roles on their picks, the
searched role on the arm, later roles on the profile's route (B106.10). Every episode is tagged
and admitted on the run's meter under the model layer's work, which is discovery (B106.11).

Before a batch the meter admits the batch's estimate, its episodes times the measured spend per
episode (else the spec's prior); when it cannot, the search stops for its budget, picks among
the arms that survived, and no later role is searched (B106.3). An episode the meter refuses
inside a batch stops the run the same way; the tasks every surviving arm finished are recorded
as the batch.

An episode's model cost counts the agent's roles only (note 106, decision 4): the meter's
records of it when the run reads the usage stream and they cover it, else its archive's priced
usage. A batch's spend counts every role and attempt: the meter's for its episodes with the
stream, else their archives', as a partial meter reads them.
"""

import dataclasses
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NoReturn

import httpx
import yaml
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.episodes import EpisodeArchive, recorded_usage
from habitat_core.events import Actor, ExperimentStarted, FrontierBatchPlayed, Payload
from habitat_core.frontier import Elimination
from habitat_core.frontier_spec import (
    BASELINE,
    FRONTIER_ARM,
    FRONTIER_WORK,
    STOP_TEXT,
    FrontierSpec,
    RoleRun,
    StopWhy,
    arms_of,
    choose,
    draw_digest,
    drop_events,
    episode_estimate,
    frontier_problems,
    frontier_roles,
    frontier_run_name,
    last_elimination,
    load_frontier_spec,
    model_choice,
    next_stop,
    plan_lines,
    render_frontier,
    role_runs,
    selection_order,
)
from habitat_core.lab_types import SpendTotal
from habitat_core.meter import Metered, role_family, tag_part
from habitat_core.model_arms import resolve_choices
from habitat_core.prices import RolePrice, role_prices
from habitat_core.problems import Problem, Problems
from habitat_core.reward import RewardPolicy, record_handed_off
from habitat_core.splits import LOCK_FILE, lock_digest, open_tasks
from habitat_core.study_types import FrontierOutcome
from habitat_core.utility import UTILITY_FILE, UtilityManifest, load_utility
from habitat_core.workspace import AgentManifest, ModelsManifest

from habitat_control.core.resume import graded_by_prefix, planned_prefix
from habitat_control.ports import EventStore
from habitat_control.shell.meter import Cap, RunMeter, Units
from habitat_control.shell.pacing import episode_claim, run_paced, slot_pools
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    BudgetSpentError,
    MeterRefusedError,
    Settings,
    archive_store,
    archive_witness,
    ensure_run,
    reward_handoffs,
    run_episode,
    split_lock,
    stores_of,
)
from habitat_control.shell.services import Registry

FRONTIER: Final = Actor(kind="system", id="frontier")
EXPERIMENTS: Final = "experiments"
Progress = Callable[[str], None]


def _silent(_: str) -> None:
    return None


class FrontierRefusedError(Exception):
    """The run does not start (B106.1, B106.2): the spec, the workspace or the profile refuses
    it, or the workspace holds no utility file, no split lock or no selection task. Nothing is
    recorded."""


class FrontierStoppedError(Exception):
    """The meter stopped the run for a reason other than its budget (note 103): a key past its
    gateway budget, a stream losing records, an answered untagged call. A person looks; the run
    resumes from its log."""


# --- The spec against the workspace --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class LoadedFrontier:
    name: str
    spec: FrontierSpec
    digest: str


def spec_path(settings: Settings, name: str) -> Path:
    return settings.root / settings.workspace.habitat.constitution / EXPERIMENTS / f"{name}.yaml"


def load_frontier(
    path: Path, name: str, *, models: ModelsManifest, profile: str | None
) -> LoadedFrontier | Problems:
    """The spec file's models and reasoning levels resolved on the run's profile (note 123,
    B123.1, B123.2), then its structure checked (B106.1 checks the rest)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    resolved = resolve_choices(data, models, profile, f"{EXPERIMENTS}/{name}.yaml")
    if isinstance(resolved, tuple):
        return resolved
    data = resolved.data
    found = load_frontier_spec(data, f"{EXPERIMENTS}/{name}.yaml")
    if isinstance(found, tuple):
        return found
    digest = "sha256:" + sha256_hex(canonical_json(found.model_dump(mode="json")))
    return LoadedFrontier(name=name, spec=found, digest=digest)


@dataclass(frozen=True, slots=True)
class Prepared:
    """What a run needs from the workspace before its first batch."""

    agent: AgentManifest
    utility: UtilityManifest
    lock: str
    tasks: tuple[str, ...]


def _unpriced(settings: Settings, spec: FrontierSpec, agent: AgentManifest) -> tuple[str, ...]:
    """The roles the run calls without a price; an option or a module the spec should not name
    is the problem of its own, not this one."""
    options = settings.workspace.models.options.get(settings.profile, {})
    rows = role_prices(settings.workspace, settings.profile)
    priced = {r.role for r in rows if isinstance(r, RolePrice) and r.price is not None}

    def checked(role: str) -> bool:
        base, _, option = role.partition("@")
        return not option or (option in options and base.rsplit(".", 1)[-1] in agent.modules)

    return tuple(r for r in frontier_roles(spec, agent) if checked(r) and r not in priced)


def _utility(settings: Settings) -> UtilityManifest | Problems:
    path = settings.root / settings.workspace.habitat.constitution / UTILITY_FILE
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else None
    return load_utility(data, UTILITY_FILE)


def prepare(settings: Settings, loaded: LoadedFrontier) -> Prepared | Problems:
    """B106.1 and B106.2 against the workspace and the run's profile: the agent, its modules
    and badge, the profile's options and prices, the utility people own, the split lock and
    the department's selection tasks."""
    spec = loaded.spec
    workspace = settings.workspace
    agent = next((a for a in workspace.agents if a.id == spec.agent), None)
    found = frontier_problems(
        spec,
        f"{EXPERIMENTS}/{loaded.name}.yaml",
        agent=agent,
        options=tuple(workspace.models.options.get(settings.profile, {})),
        unpriced=_unpriced(settings, spec, agent) if agent is not None else (),
    )
    utility = _utility(settings)
    lock = split_lock(settings)
    tasks = open_tasks(lock, spec.department, "validation") if lock is not None else ()
    missing = (
        Problem(
            code="missing_file",
            message=f"missing {LOCK_FILE}: a frontier plays the selection split (note 104)",
            file=LOCK_FILE,
        )
        if lock is None
        else Problem(
            code="invalid_experiment",
            message=f"{spec.department} holds no selection task in {LOCK_FILE}",
            file=f"{EXPERIMENTS}/{loaded.name}.yaml",
            path="department",
        )
        if not tasks
        else None
    )
    problems = (
        *found,
        *(utility if isinstance(utility, tuple) else ()),
        *((missing,) if missing is not None else ()),
    )
    if problems or agent is None or isinstance(utility, tuple) or lock is None:
        return problems
    return Prepared(agent=agent, utility=utility, lock=lock_digest(lock), tasks=tasks)


def frontier_plan(settings: Settings, loaded: LoadedFrontier) -> tuple[str, ...]:
    """`--plan`: each role's arms and their models, the batch, an estimate per batch and the
    budget, from the workspace and the spec's prior; spends nothing."""
    spec = loaded.spec
    rows = role_prices(settings.workspace, settings.profile)
    model_of = {r.role: r.model for r in rows if isinstance(r, RolePrice)}

    def route(role: str, arm: str) -> str:
        return f"agent.{spec.agent}.{role}" + ("" if arm == BASELINE else f"@{arm}")

    models = {
        role.role: {arm: model_of.get(route(role.role, arm), "?") for arm in arms_of(role)}
        for role in spec.roles
    }
    lock = split_lock(settings)
    tasks = len(open_tasks(lock, spec.department, "validation")) if lock is not None else 0
    return plan_lines(spec, loaded.name, profile=settings.profile, models=models, tasks=tasks)


def frontier_report(settings: Settings, loaded: LoadedFrontier, seed: int) -> str | None:
    """`--report`: a recorded run's frontier, read from its log; none when there is no run."""
    utility = _utility(settings)
    store = stores_of(settings).runs.log(frontier_run_name(loaded.name, seed))
    if isinstance(utility, tuple) or store is None:
        return None
    found = role_runs(store.read())
    if not found:
        return None
    return render_frontier(loaded.spec, found, utility, seed=seed)


# --- The run ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RoleResult:
    """How one role's search ended: its pick (none when no batch was played), why it stopped
    (none when an earlier attempt recorded the pick), and the batches it played."""

    role: str
    pick: str | None
    stopped: StopWhy | None
    batches: int


@dataclass(frozen=True, slots=True)
class FrontierResult:
    run: str
    roles: tuple[RoleResult, ...]
    report: str


@dataclass(frozen=True, slots=True)
class _Run:
    """What every batch of one seed's run needs."""

    settings: Settings
    services: Registry
    store: EventStore
    spec: FrontierSpec
    seed: int
    run_id: str
    prepared: Prepared
    order: tuple[str, ...]
    draw: str
    meter: RunMeter
    policy: RewardPolicy
    client: Callable[[], httpx.Client] | None
    progress: Progress

    def append(self, payload: Payload) -> None:
        self.store.append(payload, FRONTIER, datetime.now(UTC))

    def runs(self) -> dict[str, RoleRun]:
        return role_runs(self.store.read())


def _refuse(problems: Problems) -> NoReturn:
    raise FrontierRefusedError("\n".join(p.render() for p in problems))


def run_frontier(
    settings: Settings,
    services: Registry,
    loaded: LoadedFrontier,
    seed: int,
    *,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
) -> FrontierResult:
    """One seed's frontier run in its quarantined run `exp-<name>-frontier-s<seed>`, resumed
    from its log. The settings' meter is the run's when it carries one (`lab_cli.run_meter`),
    else the run reads its episodes' archives (a partial meter)."""
    prepared = prepare(settings, loaded)
    if isinstance(prepared, tuple):
        _refuse(prepared)
    spec = loaded.spec
    run_id = frontier_run_name(loaded.name, seed)
    meter = (
        settings.meter
        if settings.meter is not None and settings.meter.account == run_id
        else RunMeter.open(settings.data_dir / run_id, run_id, None, settings.workspace.prices)
    )
    # Note 098's decision 6 holds here too: judges are off; the meter counts every role.
    settings = dataclasses.replace(settings, judges=None, meter=meter)
    order = selection_order(prepared.tasks, seed=seed, department=spec.department)
    run = _Run(
        settings=settings, services=services, store=ensure_run(settings, run_id, seed), spec=spec,
        seed=seed, run_id=run_id, prepared=prepared, order=order,
        draw=draw_digest(
            order, lock=prepared.lock, department=spec.department, seed=seed, batch=spec.batch
        ),
        meter=meter, policy=reward_handoffs(settings), client=client, progress=progress,
    )  # fmt: skip
    _start(run, loaded)
    results: list[RoleResult] = []
    for index in range(len(spec.roles)):
        found = _search(run, index)
        results.append(found)
        if found.stopped == "budget":
            results.extend(
                RoleResult(role=later.role, pick=None, stopped="budget", batches=0)
                for later in spec.roles[index + 1 :]
            )
            break
    stops: dict[str, StopWhy] = {r.role: r.stopped for r in results if r.stopped is not None}
    report = render_frontier(spec, run.runs(), prepared.utility, seed=seed, stops=stops)
    return FrontierResult(run=run_id, roles=tuple(results), report=report)


def _start(run: _Run, loaded: LoadedFrontier) -> None:
    """The run is an experiment's arm (note 025), and the meter holds its cap (note 103): a
    partial meter reads this attempt's episodes only, so it counts the spend the run recorded
    before as the cap's `others`."""
    if not any(isinstance(e.payload, ExperimentStarted) for e in run.store.read()):
        run.append(
            ExperimentStarted(
                experiment=loaded.name,
                arm=FRONTIER_ARM,
                seed=run.seed,
                spec=loaded.digest,
                overrides={"budget": run.spec.budget.model_dump(mode="json")},
            )
        )
    budget = run.spec.budget
    earlier = (
        sum(b.spend.usd for found in run.runs().values() for b in found.batches)
        if run.meter.partial
        else 0.0
    )
    cap = Cap(name="run", cap=budget.usd, headroom=budget.headroom, others=round(earlier, 9))
    run.meter.caps = (*(c for c in run.meter.caps if c.name != "run"), cap)


def _search(run: _Run, index: int) -> RoleResult:
    """One role's search (note 106 §2), from where its log stands."""
    spec = run.spec
    role = spec.roles[index]
    arms = arms_of(role)
    cut = False
    while True:
        runs = run.runs()
        mine = runs.get(role.role, RoleRun(role=role.role))
        if mine.chosen is not None:
            return RoleResult(
                role=role.role, pick=mine.chosen.pick, stopped=None, batches=len(mine.batches)
            )
        last = last_elimination(mine, seed=run.seed, samples=spec.samples)
        if last is not None:
            # The drops of the last batch, recorded once even when an attempt stopped between
            # the batch and its drops.
            pending = [
                d
                for d in drop_events(role.role, mine.batches[-1].batch, last)
                if d.arm not in mine.dropped
            ]
            if pending:
                for drop in pending:
                    run.progress(f"{role.role}: {drop.arm} dropped ({drop.reason})")
                    run.append(drop)
                continue
        survivors = tuple(arm for arm in arms if arm not in mine.dropped)
        played = set(mine.played())
        tasks = tuple(t for t in run.order if t not in played)[: spec.batch]
        why: StopWhy | None = (
            "budget"
            if cut
            else next_stop(survivors=len(survivors), last=last, remaining=len(tasks))
        )
        if why is None:
            why = _admit(run, runs, role.role, len(mine.batches), len(survivors) * len(tasks))
        if why is not None:
            return _choose(run, mine, survivors, last, why)
        picks = {name: found.chosen.pick for name, found in runs.items() if found.chosen}
        cut = _play(run, index, len(mine.batches), survivors, tasks, picks)


def _admit(
    run: _Run, runs: Mapping[str, RoleRun], role: str, batch: int, episodes: int
) -> StopWhy | None:
    """B106.3: the next batch plays only when the meter admits its estimate."""
    per_episode = episode_estimate(runs.values(), run.spec.priors.episode_usd)
    estimate = per_episode * episodes
    run.meter.estimate_usd = round(per_episode, 9)
    admission = run.meter.admit(FRONTIER_WORK, None, estimate)
    if admission.admitted:
        run.progress(
            f"{role} batch {batch}: {episodes} episodes, estimated ${estimate:.4f} "
            f"(${per_episode:.4f} each)"
        )
        return None
    if admission.cause == "meter":
        run.progress(f"{role}: stops for its budget before batch {batch}: {admission.text}")
        return "budget"
    raise FrontierStoppedError(admission.text)


def _choose(
    run: _Run,
    mine: RoleRun,
    survivors: Sequence[str],
    last: Elimination | None,
    why: StopWhy,
) -> RoleResult:
    if not mine.batches:
        run.progress(f"{mine.role}: no batch played ({STOP_TEXT[why]}); the profile's route stays")
        return RoleResult(role=mine.role, pick=None, stopped=why, batches=0)
    chosen = choose(
        mine, survivors, run.prepared.utility, usd_per_eur=run.spec.budget.usd_per_eur,
        last=last, lock=run.prepared.lock, draw=run.draw, stopped=why,
    )  # fmt: skip
    run.append(chosen)
    run.progress(f"{mine.role}: pick {chosen.pick} ({STOP_TEXT[why]})")
    return RoleResult(role=mine.role, pick=chosen.pick, stopped=why, batches=len(mine.batches))


def _prefix(
    role: str, batch: int, arm: str, choice: Mapping[str, str], tasks: Sequence[str]
) -> str:
    """The name every episode of one arm's batch shares (note 069), so an attempt run again
    reuses what an interrupted one graded."""
    body = canonical_json([role, batch, arm, sorted(choice.items()), list(tasks)])
    return "frontier-" + sha256_hex(body)[:16]


def _play(
    run: _Run,
    index: int,
    batch: int,
    survivors: Sequence[str],
    tasks: Sequence[str],
    picks: Mapping[str, str],
) -> bool:
    """Every surviving arm on every task of the batch, in the backends' slots, then the batch
    recorded; true when the meter refused an episode for the budget (B106.3)."""
    settings, spec = run.settings, run.spec
    role = spec.roles[index].role
    choices = {arm: model_choice(spec, index, arm, picks) for arm in survivors}
    prefixes = {arm: _prefix(role, batch, arm, choices[arm], tasks) for arm in survivors}
    trajectories = archive_store(settings, run.run_id)
    archives: dict[tuple[str, int], EpisodeArchive] = {}
    log = run.store.read()
    for arm in survivors:
        for position, digest in graded_by_prefix(log, prefixes[arm]).items():
            found = trajectories.read(digest) if position < len(tasks) else None
            if found is not None:
                archives[(arm, position)] = found
    if archives:
        run.progress(f"{role} batch {batch}: {len(archives)} episodes already ran; reusing them")
    items = [(a, p) for p in range(len(tasks)) for a in survivors if (a, p) not in archives]

    def one(item: tuple[str, int]) -> tuple[EpisodeArchive, int, int]:
        arm, position = item
        done = retrying(
            lambda: run_episode(
                settings, run.services, department=spec.department, task_id=tasks[position],
                agent=spec.agent, seed=run.seed, run_id=run.run_id, client=run.client,
                model_options=choices[arm], meter_work=FRONTIER_WORK, with_baselines=False,
                episode_id=planned_prefix(prefixes[arm], position) + uuid.uuid4().hex[:8],
            ),
            notify=run.progress,
        )  # fmt: skip
        archive = trajectories.read(done.trajectory)
        assert archive is not None, "the runner archived the episode"
        archives[item] = archive
        usage = done.summary.usage if done.summary else ()
        return archive, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

    cut = False
    pools = slot_pools(settings.workspace)
    claims = {
        arm: episode_claim(settings.workspace, settings.profile, spec.agent, options=choices[arm])
        for arm in survivors
    }
    try:
        run_paced(items, one, pools, lambda item: claims[item[0]])
    except MeterRefusedError as refused:
        if refused.admission.cause != "meter":
            raise FrontierStoppedError(str(refused)) from refused
        run.progress(f"{role} batch {batch}: an episode did not fit the budget: {refused}")
        cut = True
    except BudgetSpentError as spent:
        raise FrontierStoppedError(str(spent)) from spent
    complete = [p for p in range(len(tasks)) if all((a, p) in archives for a in survivors)]
    if not complete:
        return cut
    spend = _spend(run, tuple(prefixes.values()), tuple(archives.values()))
    metered = own_costs(run.settings, run.meter)
    outcomes = tuple(
        _outcome(run, arm, tasks[p], archives[(arm, p)], metered)
        for arm in survivors
        for p in complete
    )
    run.append(FrontierBatchPlayed(role=role, batch=batch, outcomes=outcomes, spend=spend))
    passed = {arm: sum(o.passed for o in outcomes if o.arm == arm) for arm in survivors}
    run.progress(
        f"{role} batch {batch}: "
        + ", ".join(f"{arm} {n}/{len(complete)}" for arm, n in passed.items())
        + f"; ${spend.usd:.4f}"
    )
    return cut


def _spend(run: _Run, prefixes: tuple[str, ...], archives: Sequence[EpisodeArchive]) -> SpendTotal:
    """A batch's spend, every role and attempt: the meter's with the stream; else its
    episodes' archives, priced as the meter's witness prices them (note 103 §4)."""
    if not run.meter.partial:
        return run.meter.spend(Units(prefixes=prefixes))
    settings = run.settings
    priced = [archive_witness(settings, a.summary, a.record)[0] for a in archives]
    usd = round(sum(p or 0.0 for p in priced), 6)
    tokens = [
        (sum(u.input_tokens + u.output_tokens for u in recorded_usage(a.summary, a.record)), p)
        for a, p in zip(archives, priced, strict=True)
    ]
    return SpendTotal(
        usd=usd,
        tokens=sum(n for n, _ in tokens),
        unpriced_tokens=sum(n for n, p in tokens if p is None),
        by_family={"episodes": usd} if usd > 0 else {},
        by_purpose={"discovery": usd} if usd > 0 else {},
    )


def _agent_usd(account: str, archive: EpisodeArchive, metered: Metered | None) -> float | None:
    """An episode's model cost, the agent's roles only: the meter's records when they cover
    the archive's calls, else the archive's priced usage."""
    if metered is not None:
        rows = [
            r
            for r in metered.select(account=tag_part(account), episode=tag_part(archive.episode_id))
            if role_family(r.role) == "agent"
        ]
        calls = sum(u.calls for u in archive.summary.usage) if archive.summary else 0
        if (
            rows
            and sum(r.answered for r in rows) >= calls
            and all(r.totals.usd is not None for r in rows)
        ):
            return round(sum(r.totals.usd or 0.0 for r in rows), 9)
    return archive.cost_usd


def own_costs(settings: Settings, meter: RunMeter) -> Metered | None:
    """The meter's records for an episode's own cost, folded at the workspace's own prices;
    none on a partial meter, whose archive is the reading. On a cost axis the meter prices a
    local model's tokens as hosted for its budgets (design note 145, B145.1), and an episode's
    own cost never is: so an outcome's cost, and the pick the utility makes of it, are the same
    whether or not the usage stream is mounted."""
    return meter.metered_at(settings.workspace.prices) if not meter.partial else None


def episode_own_usd(
    settings: Settings, meter: RunMeter, account: str, archive: EpisodeArchive
) -> float | None:
    """One episode's own model cost as the frontier records it on its outcome."""
    return _agent_usd(account, archive, own_costs(settings, meter))


def _outcome(
    run: _Run, arm: str, task: str, archive: EpisodeArchive, metered: Metered | None
) -> FrontierOutcome:
    return FrontierOutcome(
        arm=arm,
        task_id=task,
        episode_id=archive.episode_id,
        passed=archive.grade.outcome == "pass",
        cost_usd=_agent_usd(run.run_id, archive, metered),
        handoffs=int(record_handed_off(archive.record, run.policy)),
    )
