"""Context and harness rounds (design notes 023, 042 and 048), which run only as steps of an
experiment (note 121).

Control serves the job API, starts the learner, and records what the learner proposed and
how every evaluated artefact scored, from its own ledger. Each round runs under the active
improver config of its kind (seeded the first time) and names it on every proposal and
evaluation. The active artefacts never change here: only the gate and a person change them.
"""

import dataclasses
import os
import secrets
import subprocess
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

import httpx
from habitat_core.context import AgentContext, context_id
from habitat_core.domain import ModelEndpoint, ToolSpec
from habitat_core.environment import variant_id
from habitat_core.episodes import Usage
from habitat_core.events import Actor, CandidateEvaluated
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_id
from habitat_core.improvers import (
    GepaConfig,
    OptimizeAnythingConfig,
    improver_config_id,
    scaled_budget,
)
from habitat_core.judging import (
    CalibrationReport,
    calibration_report,
)
from habitat_core.lab import round_minimum
from habitat_core.lab_learning import move_weights, ordered_components
from habitat_core.lab_types import RoundStop
from habitat_core.learning import (
    AttemptRequest,
    AttemptResult,
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    LearnTask,
    PlanRequest,
    PlanResult,
    ProposedHarness,
    SelectionLimits,
    context_components,
)
from habitat_core.plugins import Plugin, plugin_from_source, plugin_id, plugin_row
from habitat_core.reward import RewardPolicy
from habitat_core.workshop import Bundle

from habitat_control.core.judges import round_lines
from habitat_control.core.rounds import (
    candidate_context,
    evaluations,
    exposure,
    put_forward,
    recorded_parts,
    round_tasks,
    selection_limits,
)
from habitat_control.ports import EventStore
from habitat_control.shell import services as supervisor
from habitat_control.shell.contexts import propose, propose_profile
from habitat_control.shell.gate import agent_tasks, envelope_policy, gate_policy, reward_policy
from habitat_control.shell.improvers import check_round, resolve_config, store_config
from habitat_control.shell.jobs import LadderSetup, Ledger, create_jobs_app, jobs_host, serving
from habitat_control.shell.judges import read_rubrics
from habitat_control.shell.ladder import bundle_of
from habitat_control.shell.learners import RoundFailedError, RoundInterruptedError
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.offers import session_offers
from habitat_control.shell.pacing import backend_pacing, episode_claim
from habitat_control.shell.plugins import (
    all_suite_texts,
    load_plugins,
    propose_plugin,
    run_plugins,
)
from habitat_control.shell.round_record import RECORD, RoundRecord
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    archive_store,
    ensure_run,
    harness_optional,
    manifest,
    resolve,
    resolve_context,
    resolve_harness,
    tagged,
)
from habitat_control.shell.services import Registry

ContextLearner = Callable[[ContextRequest, str], ContextResult]
HarnessLearner = Callable[[HarnessRequest, str], HarnessResult]
Progress = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class Round:
    round_id: str
    active: str
    proposed: tuple[str, ...]
    best: str | None
    episodes: int
    # Design note 048: the improver config the round ran under.
    config: str | None = None
    # Design note 082: why the round put its candidate forward or not, with the gate's own
    # checks on validation, and the judges' agreement with people from the run's log.
    selection: tuple[str, ...] = ()
    calibration: CalibrationReport | None = None
    # Design note 072: episodes an earlier attempt ran that this one's learner did not ask
    # for again (spent, and counted in the evaluations).
    unreplayed: int = 0
    # Design note 100: what the learner's own models used, per role, as it reported.
    usage: tuple[Usage, ...] = ()
    # Design note 102: each curriculum variant's graded episodes, from control's ledger, and
    # why the round stopped before its budget's end, if it did.
    exposure: dict[str, int] = dataclasses.field(default_factory=dict[str, int])
    stopped: RoundStop | None = None


class RoundRefusedError(EpisodeError):
    """A round too small to propose anything (design note 102): refused before any learner
    starts."""


def weighted(
    items: tuple[LearnTask, ...], evidence: Mapping[tuple[str, str], tuple[int, int]] | None
) -> tuple[LearnTask, ...]:
    """Design note 137 (B137.12): with the run's train evidence, every base train item weighs
    how much its outcome varies, so the round's minibatches favour tasks that move; without
    evidence the items are as given, and GEPA samples as before."""
    if not evidence:
        return items
    weights = move_weights(
        [(t.department, t.task_id) for t in items if t.variant is None], evidence
    )
    return tuple(
        t
        if t.variant is not None
        else t.model_copy(update={"weight": weights[(t.department, t.task_id)]})
        for t in items
    )


def checked_size(spent: int, minibatch: int, validation: int) -> None:
    """B102.2: the round's allowance pays for the seed's validation and one whole
    iteration, or no learner starts."""
    least = round_minimum(minibatch, validation)
    if spent < least:
        raise RoundRefusedError(
            f"a round of {spent} episodes cannot propose anything: with a minibatch of "
            f"{minibatch} and {validation} validation tasks it needs at least {least} episodes "
            "(design note 102)"
        )


def base_train(train: Sequence[tuple[str, str]]) -> tuple[LearnTask, ...]:
    """The base train tasks: a curriculum reaches a round only in its caller's items (note
    102)."""
    return tuple(LearnTask(department=d, task_id=t, split="train") for d, t in train)


def variants_of(items: tuple[LearnTask, ...]) -> tuple[str, ...]:
    return tuple(variant_id(t.variant) for t in items if t.variant is not None)


def _silent(_: str) -> None:
    return None


def round_name(prefix: str) -> str:
    return f"{prefix}-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"


def round_limits(settings: Settings, limits: SelectionLimits | None) -> SelectionLimits:
    """The gate's limits the round's validation is held to (note 082): given, or the gate's."""
    return limits if limits is not None else selection_limits(gate_policy(settings))


def judges_report(settings: Settings, run_id: str) -> CalibrationReport | None:
    """The judges' agreement with people from the run's log, when the workspace has rubrics."""
    rubrics = read_rubrics(settings.root, settings.workspace)
    if rubrics is None or isinstance(rubrics, tuple):
        return None
    return calibration_report(ensure_run(settings, run_id).read(), rubrics)


def round_parallel(settings: Settings, agent: str, model_option: str | None) -> int:
    """How many of a round's batch episodes may play at once (design note 130 §9): the fewest
    slots of the backends an episode of the agent calls; one where any is unpaced (an Ollama
    slot), as before."""
    claim = episode_claim(settings.workspace, settings.profile, agent, option=model_option)
    pacing = backend_pacing(settings.workspace)
    slots = [found.slots if (found := pacing.get(b)) is not None else 1 for b in claim.backends]
    return min(slots, default=1)


def finish_round(
    settings: Settings,
    run_id: str,
    found: Round,
    limits: SelectionLimits,
    progress: "Progress",
) -> Round:
    """What the round puts forward under the gate's checks, and the judges' agreement."""
    log = ensure_run(settings, run_id).read()
    evaluated = [
        e.payload
        for e in log
        if isinstance(e.payload, CandidateEvaluated) and e.payload.round == found.round_id
    ]
    selection = put_forward(evaluated, active=found.active, best=found.best, limits=limits)
    report = judges_report(settings, run_id)
    for line in (*selection.lines, *(round_lines(report) if report else ())):
        progress(line)
    return dataclasses.replace(
        found, best=selection.best, selection=selection.lines, calibration=report
    )


@dataclass(frozen=True)
class SearchedContext:
    """What a context round searches beyond instructions (design note 107 §7): its components
    in GEPA's order, the tools the agent's departments offer, its departments, and the harness's
    default instructions for the optional modules."""

    components: tuple[str, ...]
    tools: tuple[ToolSpec, ...]
    departments: tuple[str, ...]
    defaults: dict[str, str]

    def request_fields(self) -> dict[str, object]:
        return {
            "components": self.components,
            "tools": [t.model_dump(mode="json") for t in self.tools],
            "departments": self.departments,
            "defaults": self.defaults,
        }


def department_offers(
    http: httpx.Client, services: Registry, departments: Sequence[str] | None
) -> tuple[tuple[ToolSpec, ...], bool]:
    """The agent-side tools the departments offer (one per name; none: every department) and
    whether any of them has processes, from the environment runtime's listing (notes 044 and
    107)."""
    response = http.get(f"{services.services['env'].url}/departments")
    if response.status_code >= 400:
        raise EpisodeError(f"listing departments failed: {response.text[:200]}")
    tools: dict[str, ToolSpec] = {}
    processes = False
    for found in response.json():
        if departments is not None and str(found["id"]) not in departments:
            continue
        processes = processes or bool(found.get("processes"))
        for raw in found.get("tools", []):
            tool = ToolSpec.model_validate(raw)
            if tool.side == "agent":
                tools.setdefault(tool.name, tool)
    return tuple(tools[name] for name in sorted(tools)), processes


def searched_context(
    settings: Settings,
    services: Registry,
    store: EventStore,
    agent: str,
    modules: Sequence[str],
    departments: Sequence[str],
    http: httpx.Client,
) -> SearchedContext:
    """The context round's search for this agent: every module that runs and every section a
    learner writes (B107.15)."""
    profile = resolve_harness(settings, services, store, agent, http)
    sub_agents = profile.settings.sub_agents if profile is not None else ()
    tools, processes = department_offers(http, services, departments)
    active = resolve_context(settings, services, store, agent, http)
    harness = active.harness if active is not None else ""
    return SearchedContext(
        components=context_components(modules, processes, sub_agents),
        tools=tools,
        departments=tuple(departments),
        defaults=harness_optional(http, services, harness) if harness else {},
    )


def improve_context(
    settings: Settings,
    services: Registry,
    *,
    agent: str,
    run_id: str,
    learner: ContextLearner,
    budget: int,
    validation_limit: int | None = None,
    modules: tuple[str, ...] = ("resolve",),
    seed: int = 0,
    selection: str | None = None,
    reward: RewardPolicy | None = None,
    round_id: str | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
    train_items: tuple[LearnTask, ...] | None = None,
    config: GepaConfig | None = None,
    limits: SelectionLimits | None = None,
    closing: threading.Event | None = None,
    model_option: str | None = None,
    search: Literal["modules", "context"] = "modules",
    components: tuple[str, ...] = (),
    validation_split: Literal["validation", "train"] = "validation",
    evidence: Mapping[tuple[str, str], tuple[int, int]] | None = None,
    departments: tuple[str, ...] | None = None,
) -> Round:
    """`departments` keeps the round's train and selection tasks to those of the agent's
    departments (design note 145: a comparison measures one department, so its round learns
    and selects on that one); none: every department the agent holds a badge for, as before.
    `search="context"` searches what design note 107 §7 names: every module that runs for
    the agent's profile and departments, and the sections a learner writes; `"modules"` searches
    `modules`' instructions only, as before note 107. `train_items` replaces the base train
    tasks: a curriculum reaches the round only here (notes 028 and 102). The round runs under
    `config`, else the run's active `gepa` config (note 048); an explicit `selection` or
    `validation_limit` wins over the config's. A round run again under the
    same `round_id` replays the episodes its earlier attempts ran (note 072); `closing` makes
    its job API refuse new episodes, so the learner stops. `model_option` runs every episode
    the learner asks for on that model option of the profile (note 099). `components` names
    the context components the round searches, in order (design note 131); a named one that
    does not run is left out and said, and a round left with none is refused."""
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    owner = manifest(settings, agent)
    store = ensure_run(settings, run_id)
    named = round_id or round_name("context")
    unknown = sorted(set(modules) - set(owner.modules))
    if unknown:
        raise EpisodeError(f"{agent} has no module {', '.join(unknown)}")
    chosen = gepa_config(settings, store, config)
    spent = scaled_budget(budget, chosen.budget_share)
    check_round(settings, "gepa", spent)
    with connect() as http:
        active = resolve_context(settings, services, store, agent, http)
        assert active is not None
        train = agent_tasks(http, services, owner, "train")
        validation = agent_tasks(http, services, owner, "validation")
        if departments is not None:
            train = tuple(t for t in train if t[0] in departments)
            validation = tuple(t for t in validation if t[0] in departments)
        searched = (
            searched_context(settings, services, store, owner.id, owner.modules, owner.badges, http)
            if search == "context"
            else None
        )
    if searched is not None and components:
        ordered, left_out = ordered_components(searched.components, components)
        if left_out:
            progress(f"not searched, as they do not run for {agent}: {', '.join(left_out)}")
        if not ordered:
            raise RoundRefusedError(
                f"none of the components {', '.join(components)} runs for {agent} (note 131)"
            )
        searched = dataclasses.replace(searched, components=ordered)
    items, selected = round_tasks(
        train,
        validation,
        train_items if train_items is not None else base_train(train),
        validation_limit if validation_limit is not None else chosen.validation_limit,
        seed,
        split=validation_split,
    )
    items = weighted(items, evidence)
    checked_size(spent, chosen.minibatch, len(selected))
    record = round_record(settings, run_id, named)
    ledger = Ledger.from_record(record)
    token = secrets.token_urlsafe(24)
    held_to = round_limits(settings, limits)
    app = create_jobs_app(
        settings,
        services,
        run_id=run_id,
        agent=owner,
        token=token,
        reward=reward or reward_policy(settings),
        ledger=ledger,
        client=client,
        record=record,
        closing=closing,
        round_id=named,
        model_option=model_option,
        allowance=spent,
        start=active if searched is not None else None,
        offered_tools=frozenset(t.name for t in searched.tools) if searched is not None else None,
    )
    request = ContextRequest.model_validate(
        {
            "parallel": round_parallel(settings, agent, model_option),
            "agent": agent,
            "round": named,
            "active": active,
            "modules": modules,
            "train": items,
            "validation": selected,
            "budget": spent,
            "minibatch": chosen.minibatch,
            "seed": seed,
            "selection": selection or chosen.selection,
            # Design note 103: reflection is the round's work, paid by the run.
            "reflection": tagged(resolve(settings, "reflect.gepa"), episode_tag(run_id, named)),
            "jobs_url": "http://unset",
            "run_dir": str(settings.data_dir / run_id / "rounds" / named),
            "reflection_preamble": chosen.reflection_preamble,
            "limits": held_to,
            "tie_saving": chosen.tie_saving,
            **(searched.request_fields() if searched is not None else {}),
        }
    )
    with serving(app, host=jobs_host(settings.environ)) as url:
        progress(f"job API at {url}; learner started")
        result = learner(request.model_copy(update={"jobs_url": url}), token)
    found = record_round(
        settings, run_id, agent, active, result, named, ledger, improver_config_id(chosen)
    )
    finished = finish_round(settings, run_id, found, held_to, progress)
    return replace(
        finished,
        unreplayed=record.unreplayed(),
        exposure=exposure([j.environment for j in ledger.jobs()], variants_of(items)),
        stopped=result.stopped,
    )


def round_record(settings: Settings, run_id: str, round_id: str) -> RoundRecord:
    """The round's record of its episodes, in the run's folder (note 072)."""
    return RoundRecord(
        settings.data_dir / run_id / "rounds" / round_id / RECORD,
        archive_store(settings, run_id),
    )


def gepa_config(settings: Settings, store: EventStore, config: GepaConfig | None) -> GepaConfig:
    """The given config, registered in the run, or the run's active `gepa` config."""
    if config is not None:
        store_config(settings, store, config)
        return config
    found = resolve_config(settings, store, "gepa")
    assert isinstance(found, GepaConfig)
    return found


def record_round(
    settings: Settings,
    run_id: str,
    agent: str,
    active: AgentContext,
    result: ContextResult,
    round_id: str,
    ledger: Ledger,
    improver_config: str | None = None,
) -> Round:
    contexts = [candidate_context(active, c.instructions, c) for c in result.candidates]
    ids = [context_id(c) for c in contexts]
    learner = Actor(kind="learner", id="gepa")
    store = ensure_run(settings, run_id)
    # Note 072 (B072.8): a round recorded before its job stopped records nothing twice.
    already, evaluated = recorded_parts(store.read(), round_id)
    proposed: list[str] = []
    # Design note 107 §7: the seed may hold the harness's defaults for modules the active
    # context lacks; it is the active context's behaviour, never a candidate.
    unchanged = {ids[0], context_id(active)}
    for index, (candidate, found) in enumerate(zip(contexts, result.candidates, strict=True)):
        if index == 0 or ids[index] in unchanged:
            continue
        if ids[index] in already:
            proposed.append(ids[index])
            continue
        parent = ids[found.parents[0]] if found.parents else ids[0]
        proposed.append(
            propose(
                settings,
                run_id,
                agent,
                candidate,
                parent=parent,
                improver="gepa",
                round_id=round_id,
                actor=learner,
                improver_config=improver_config,
            )
        )
    for event in evaluations(ledger.jobs(), agent, round_id, improver_config):
        if (event.candidate, event.split) not in evaluated:
            store.append(event, learner, datetime.now(UTC))
    best = ids[result.best]
    return Round(
        round_id=round_id,
        active=context_id(active),
        proposed=tuple(proposed),
        best=best if best not in unchanged else None,
        episodes=len(ledger.jobs()),
        config=improver_config,
        usage=result.usage,
    )


# --- Harness rounds (design note 042) -------------------------------------------------------

HARNESS_IMPROVER = "optimize_anything"
EX_TEMPFAIL = 75


def reflection_endpoint(settings: Settings) -> ModelEndpoint:
    """`reflect.harness` when the workspace declares it, else the context learner's role."""
    try:
        return resolve(settings, "reflect.harness")
    except EpisodeError:
        return resolve(settings, "reflect.gepa")


def searches_code(coding: bool, components: Sequence[str]) -> bool:
    """B131.8: a harness round searches code when the caller asks for it and the components,
    when named, include the bundle."""
    return coding and (not components or "bundle" in components)


def improve_harness(
    settings: Settings,
    services: Registry,
    *,
    agent: str,
    run_id: str,
    learner: HarnessLearner,
    budget: int,
    validation_limit: int | None = None,
    seed: int = 0,
    selection: str | None = None,
    reward: RewardPolicy | None = None,
    round_id: str | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
    config: OptimizeAnythingConfig | None = None,
    limits: SelectionLimits | None = None,
    closing: threading.Event | None = None,
    model_option: str | None = None,
    train_items: tuple[LearnTask, ...] | None = None,
    coding: bool = False,
    components: tuple[str, ...] = (),
    validation_split: Literal["validation", "train"] = "validation",
    evidence: Mapping[tuple[str, str], tuple[int, int]] | None = None,
) -> Round:
    """A harness round: `optimize_anything` over the agent's profile, the context held at
    its active one; proposes candidates, changes nothing live (B042.3). With `coding` and a
    `reflect.code` role in the workspace, it searches code too (note 109): the profile's version
    2 plugins as a bundle the coding agent proposes for, each proposal climbing the ladder
    through the job API. It runs under
    `config`, else the run's active `optimize_anything` config (note 048), and resumes as a
    context round does (note 072). `model_option` runs every episode the learner asks for on
    that model option of the profile (note 099). `components` (design note 131) is the order
    a round that searches code walks settings and bundle; `("settings",)` searches no code."""
    coding = searches_code(coding, components)
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    owner = manifest(settings, agent)
    store = ensure_run(settings, run_id)
    named = round_id or round_name("harness")
    chosen = harness_config(settings, store, config)
    spent = scaled_budget(budget, chosen.budget_share)
    check_round(settings, "optimize_anything", spent)
    with connect() as http:
        resolve_context(settings, services, store, agent, http)
        active = resolve_harness(settings, services, store, agent, http)
        assert active is not None
        train = agent_tasks(http, services, owner, "train")
        validation = agent_tasks(http, services, owner, "validation")
        # Design note 065: the learner refuses names and retrievals the sessions cannot hold.
        sessions = session_offers(http, services, settings, owner)
        workshop = (
            workshop_of(settings, store, active, owner.badges, http, services, run_id, named)
            if coding
            else None
        )
    items, selected = round_tasks(
        train,
        validation,
        train_items if train_items is not None else base_train(train),
        validation_limit if validation_limit is not None else chosen.validation_limit,
        seed,
        split=validation_split,
    )
    items = weighted(items, evidence)
    checked_size(spent, chosen.minibatch, len(selected))
    record = round_record(settings, run_id, named)
    ledger = Ledger.from_record(record)
    token = secrets.token_urlsafe(24)
    held_to = round_limits(settings, limits)
    app = create_jobs_app(
        settings,
        services,
        run_id=run_id,
        agent=owner,
        token=token,
        reward=reward or reward_policy(settings),
        ledger=ledger,
        client=client,
        record=record,
        closing=closing,
        round_id=named,
        model_option=model_option,
        allowance=spent,
        ladder=workshop.ladder if workshop is not None else None,
    )
    request = HarnessRequest.model_validate(
        {
            "parallel": round_parallel(settings, agent, model_option),
            "agent": agent,
            "round": named,
            "active": active,
            "envelope": envelope_policy(settings).harness,
            "train": items,
            "validation": selected,
            "budget": spent,
            "minibatch": chosen.minibatch,
            "seed": seed,
            "selection": selection or chosen.selection,
            "reflection": tagged(reflection_endpoint(settings), episode_tag(run_id, named)),
            "jobs_url": "http://unset",
            "run_dir": str(settings.data_dir / run_id / "rounds" / named),
            "objective_addition": chosen.objective_addition,
            "background_addition": chosen.background_addition,
            "sessions": sessions,
            "limits": held_to,
            "tie_saving": chosen.tie_saving,
            **(workshop.request_fields() if workshop is not None else {}),
            **({"components": components} if workshop is not None and components else {}),
        }
    )
    with serving(app, host=jobs_host(settings.environ)) as url:
        progress(f"job API at {url}; harness learner started")
        result = learner(request.model_copy(update={"jobs_url": url}), token)
    found = record_harness_round(
        settings, run_id, agent, active, result, named, ledger, improver_config_id(chosen)
    )
    for routed in result.clusters:
        progress(
            f"cluster {routed.cluster.id}: {routed.cluster.support} episodes, {routed.surface}"
        )
    for name in result.retired:
        progress(f"retired from the best: {name} (it never fired in its selection episodes)")
    finished = finish_round(settings, run_id, found, held_to, progress)
    return replace(
        finished,
        unreplayed=record.unreplayed(),
        exposure=exposure([j.environment for j in ledger.jobs()], variants_of(items)),
        stopped=result.stopped,
    )


def harness_config(
    settings: Settings, store: EventStore, config: OptimizeAnythingConfig | None
) -> OptimizeAnythingConfig:
    """The given config, registered in the run, or the run's active `optimize_anything` one."""
    if config is not None:
        store_config(settings, store, config)
        return config
    found = resolve_config(settings, store, "optimize_anything")
    assert isinstance(found, OptimizeAnythingConfig)
    return found


def record_harness_round(
    settings: Settings,
    run_id: str,
    agent: str,
    active: HarnessProfile,
    result: HarnessResult,
    round_id: str,
    ledger: Ledger,
    improver_config: str | None = None,
) -> Round:
    """Proposals from the learner's result, evaluations from control's own ledger (B042.4). A
    candidate with a bundle names its version 2 plugins by artefact id (note 109); each new
    plugin is proposed with the coding agent as its improver."""
    store = ensure_run(settings, run_id)
    learner = Actor(kind="learner", id=HARNESS_IMPROVER)
    profiles = [
        active.model_copy(
            update={"settings": with_bundle(settings, store, active, c, agent, round_id)}
        )
        for c in result.candidates
    ]
    ids = [profile_id(p) for p in profiles]
    already, evaluated = recorded_parts(store.read(), round_id)
    proposed: list[str] = []
    for index, (candidate, found) in enumerate(zip(profiles, result.candidates, strict=True)):
        if index == 0 or ids[index] == profile_id(active):
            continue
        if ids[index] in already:
            proposed.append(ids[index])
            continue
        parent = ids[found.parents[0]] if found.parents else ids[0]
        proposed.append(
            propose_profile(
                settings,
                run_id,
                agent,
                candidate,
                parent=parent,
                improver=HARNESS_IMPROVER,
                round_id=round_id,
                actor=learner,
                improver_config=improver_config,
            )
        )
    for event in evaluations(ledger.jobs(), agent, round_id, improver_config):
        if (event.candidate, event.split) not in evaluated:
            store.append(event, learner, datetime.now(UTC))
    best = ids[result.best]
    return Round(
        round_id=round_id,
        active=profile_id(active),
        proposed=tuple(proposed),
        best=best if best != profile_id(active) else None,
        episodes=len(ledger.jobs()),
        config=improver_config,
        usage=result.usage,
    )


CODING_IMPROVER = "coding_agent"


def with_bundle(
    settings: Settings,
    store: EventStore,
    active: HarnessProfile,
    candidate: ProposedHarness,
    agent: str,
    round_id: str,
) -> HarnessSettings:
    """A candidate's settings with its bundle's plugins named by artefact id: the active
    profile's version 1 plugins stay, its version 2 ones are the bundle's (note 109)."""
    if candidate.bundle is None:
        return candidate.settings
    active_v2 = {p.name for p in load_plugins(settings, active) if p.version == 2}
    named: dict[str, str] = {
        n: i for n, i in candidate.settings.plugins.items() if n not in active_v2
    }
    registry = run_plugins(store)
    for name, found in sorted(candidate.bundle.items()):
        plugin = plugin_from_source(name, found.source, found.manifest)
        if not isinstance(plugin, Plugin):
            raise EpisodeError(f"the round returned a plugin that is not one: {plugin.render()}")
        artefact = plugin_id(plugin)
        row = plugin_row(registry, artefact)
        if row is None or not row.improver:
            parent = active.settings.plugins.get(name)
            propose_plugin(
                settings, store, plugin, parent=parent if parent != artefact else None,
                improver=CODING_IMPROVER, round_id=round_id,
                actor=Actor(kind="learner", id=CODING_IMPROVER), agent=agent,
            )  # fmt: skip
        named[name] = artefact
    return candidate.settings.model_copy(update={"plugins": named})


@dataclass(frozen=True)
class Workshop:
    """What a code round sends the learner and its job API (note 109): the parent's bundle,
    the coding agent's endpoint, the tools, the people's suites and the approved plugins."""

    bundle: Bundle
    coding: ModelEndpoint
    tools: tuple[ToolSpec, ...]
    suites: dict[str, str]
    approved: frozenset[str]

    @property
    def ladder(self) -> LadderSetup:
        return LadderSetup(tools={t.name: t for t in self.tools}, approved=self.approved)

    def request_fields(self) -> dict[str, object]:
        return {
            "bundle": {n: p.model_dump(mode="json") for n, p in self.bundle.plugins.items()},
            "coding": self.coding.model_dump(mode="json"),
            "tools": [t.model_dump(mode="json") for t in self.tools],
            "suites": self.suites,
            "approved": sorted(self.approved),
        }


def workshop_of(
    settings: Settings,
    store: EventStore,
    active: HarnessProfile,
    departments: Sequence[str],
    http: httpx.Client,
    services: Registry,
    run_id: str,
    round_id: str,
) -> Workshop | None:
    """The round's workshop, or none when the workspace declares no `reflect.code` role."""
    try:
        coding = resolve(settings, "reflect.code")
    except EpisodeError:
        return None
    tools, _ = department_offers(http, services, departments)
    approved = frozenset(
        row.name for row in run_plugins(store).plugins if row.standing == "approved"
    )
    return Workshop(
        bundle=bundle_of(load_plugins(settings, active)),
        coding=tagged(coding, episode_tag(run_id, round_id)),
        tools=tools,
        suites=all_suite_texts(settings),
        approved=approved,
    )


def subprocess_harness() -> HarnessLearner:
    """`python -m habitat_learn harness` in the learn app's environment (note 042)."""

    def run(request: HarnessRequest, token: str) -> HarnessResult:
        output = learn_subprocess(
            "harness", request.model_dump_json(), {"HABITAT_JOBS_TOKEN": token}
        )
        return HarnessResult.model_validate_json(output)

    return run


def subprocess_plan() -> Callable[[PlanRequest, str], PlanResult]:
    """Design note 138 §3: a loop's planner as `python -m habitat_learn plan`."""

    def run(request: PlanRequest, token: str) -> PlanResult:
        output = learn_subprocess("plan", request.model_dump_json(), {"HABITAT_JOBS_TOKEN": token})
        return PlanResult.model_validate_json(output)

    return run


def subprocess_attempt() -> Callable[[AttemptRequest, str], AttemptResult]:
    """Design note 138 §4: a phase's attempt as `python -m habitat_learn attempt`."""

    def run(request: AttemptRequest, token: str) -> AttemptResult:
        output = learn_subprocess(
            "attempt", request.model_dump_json(), {"HABITAT_JOBS_TOKEN": token}
        )
        return AttemptResult.model_validate_json(output)

    return run


def subprocess_learner(command: str = "context") -> ContextLearner:
    """The learn app in its own environment; the request (with a model key) goes on stdin."""

    def run(request: ContextRequest, token: str) -> ContextResult:
        output = learn_subprocess(command, request.model_dump_json(), {"HABITAT_JOBS_TOKEN": token})
        return ContextResult.model_validate_json(output)

    return run


def learn_subprocess(command: str, stdin: str, extra: dict[str, str]) -> str:
    """`python -m habitat_learn <command>` with `stdin`; the last line of stdout is its result."""
    root = supervisor.repo_root()
    env = {
        **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
        "PYTHON_DOTENV_DISABLED": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        **extra,
    }
    argv = [
        "uv", "run", "--frozen", "--project", str(root / "apps" / "learn"),
        "python", "-m", "habitat_learn", command,
    ]  # fmt: skip
    finished = subprocess.run(
        argv, input=stdin, stdout=subprocess.PIPE, text=True, env=env, check=False
    )
    if finished.returncode == EX_TEMPFAIL:
        raise RoundInterruptedError("the learner stopped: its job API stopped answering")
    if finished.returncode != 0:
        # Design note 102: 70 is a defect control reported; any other exit is the learner's.
        raise RoundFailedError(f"the learner exited with {finished.returncode}")
    lines = [line for line in finished.stdout.splitlines() if line.strip()]
    if not lines:
        raise EpisodeError("the learner wrote no result")
    return lines[-1]
