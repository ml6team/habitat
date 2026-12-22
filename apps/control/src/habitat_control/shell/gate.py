"""`habitat gate`: evidence, the decision and a person's approval (notes 021 and 040).

Cheap evidence first: the envelope and the sealed-evaluation limit before any episode,
fresh validation pairs before the sealed set, and the sealed set from the grader only. The
gate is generic over layers: the two arms differ only in the gated layer, and every other
layer stays at the agent's active artefact.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

import httpx
import yaml
from habitat_core.context import AgentContext
from habitat_core.domain import ModelEndpoint
from habitat_core.envelope import (
    ENVELOPE_FILE,
    EnvelopePolicy,
    context_envelope_problems,
    harness_envelope_problems,
    is_strict,
)
from habitat_core.episodes import EpisodeArchive, EpisodeRecord, EpisodeSummary, recorded_usage
from habitat_core.events import (
    Actor,
    ArtefactPromoted,
    EvaluationScored,
    ExperimentStarted,
    GateDecided,
    Layer,
    Log,
    SealedMeasurementEnded,
    SealedMeasurementStarted,
)
from habitat_core.gate import (
    AutonomyEvidence,
    Decision,
    EpisodeCeiling,
    Evidence,
    GateMode,
    GatePolicy,
    GateRule,
    GatingRun,
    SealedEvidence,
    decide,
    validation_evidence,
)
from habitat_core.harness import HarnessProfile
from habitat_core.judging import COMPLETION, QUALITY
from habitat_core.people import PeopleRouting
from habitat_core.prices import priced_usd
from habitat_core.problems import Problem
from habitat_core.registry import Registry as RegistryState
from habitat_core.registry import active_artefact, registry, sealed_evaluations
from habitat_core.reward import RewardPolicy, record_handed_off
from habitat_core.scorecard import autonomy_evidence
from habitat_core.workspace import AgentManifest
from pydantic import BaseModel, ValidationError

from habitat_control.core.episode import plan_episode
from habitat_control.core.registry import fit_problems, profile_fit_problems
from habitat_control.core.resume import (
    gate_prefix,
    graded_by_prefix,
    last_decision,
    planned_prefix,
)
from habitat_control.ports import ArtefactStore, EventStore
from habitat_control.shell.artefacts import get_context, get_profile
from habitat_control.shell.judges import completion_calibration, sealed_judges
from habitat_control.shell.meter import episode_tag
from habitat_control.shell.offers import Offers, offers_for
from habitat_control.shell.pacing import (
    agent_backends,
    episode_claim,
    narrowest,
    run_paced,
    slot_pools,
)
from habitat_control.shell.people import RoutingError, decide_now, load_routing, raise_due
from habitat_control.shell.runner import (
    BudgetSpentError,
    EpisodeError,
    Finished,
    Settings,
    agent_models,
    archive_store,
    artefact_store,
    customer_endpoint,
    ensure_run,
    manifest,
    resolve,
    run_episode,
    store_context,
    store_profile,
    tagged,
    tool_route,
)
from habitat_control.shell.services import Registry

GATE = Actor(kind="system", id="gate")
SEALED_TIMEOUT = httpx.Timeout(connect=10, read=48 * 3600, write=60, pool=10)
GATE_FILE = "gate.yaml"
REWARD_FILE = "reward.yaml"

# What a person says about a decision: promote (True), decline (False), or not yet (None).
Approve = Callable[[Decision], bool | None]


class GateRefusedError(Exception):
    """The gate will not decide: nothing to compare against, or the limit is spent."""


@dataclass(frozen=True, slots=True)
class GateRun:
    decision: Decision
    seq: int
    evidence: Evidence
    promoted: bool
    declined: bool


def _constitution[M: BaseModel](settings: Settings, name: str, model: type[M], default: M) -> M:
    path = settings.root / settings.workspace.habitat.constitution / name
    if not path.is_file():
        return default
    try:
        return model.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError) as error:
        raise GateRefusedError(f"{name}: {error}") from error


def gate_policy(settings: Settings) -> GatePolicy:
    return _constitution(settings, GATE_FILE, GatePolicy, GatePolicy(version=0))


def reward_policy(settings: Settings) -> RewardPolicy:
    return _constitution(settings, REWARD_FILE, RewardPolicy, RewardPolicy(version=0))


def envelope_policy(settings: Settings) -> EnvelopePolicy:
    """`constitution/envelope.yaml`, or the defaults when the file is absent (note 040)."""
    return _constitution(settings, ENVELOPE_FILE, EnvelopePolicy, EnvelopePolicy(version=0))


def throttling(done: Finished) -> tuple[int, int]:
    """The agent's model calls in an episode and how many answers were throttled (note 069)."""
    usage = done.summary.usage if done.summary else ()
    return sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)


def judged_scores(log: Log, episode_id: str) -> dict[str, float]:
    """The judges' scores the log holds for one episode, by rubric (design note 079)."""
    return {
        e.payload.rubric: e.payload.score
        for e in log
        if isinstance(e.payload, EvaluationScored) and e.payload.episode_id == episode_id
    }


def episode_spend(
    settings: Settings | None, summary: EpisodeSummary | None, record: EpisodeRecord
) -> float | None:
    """Every model an episode used, the agent's roles and the customer simulator, priced with
    the run's profile (design note 100); none without settings, or when any is unpriced."""
    if settings is None:
        return None
    return priced_usd(settings.workspace, settings.profile, recorded_usage(summary, record))


def archived_run(
    archive: EpisodeArchive,
    department: str,
    task_id: str,
    arm: str,
    reward: RewardPolicy,
    scores: Mapping[str, float],
    settings: Settings | None = None,
) -> GatingRun:
    """A validation episode a gate stopped part-way already ran (note 069), as `gating_run`
    sees a finished one (note 059): from its archive and the judges' scores in the log; its
    spend priced under `settings`' profile (note 100)."""
    usage = archive.summary.usage if archive.summary else ()
    return GatingRun.model_validate(
        {
            "department": department,
            "task_id": task_id,
            "arm": arm,
            "outcome": archive.grade.outcome,
            "handed_off": record_handed_off(archive.record, reward),
            "tokens": sum(u.input_tokens + u.output_tokens for u in usage),
            "input_tokens": sum(u.input_tokens for u in usage),
            "cached_input_tokens": sum(u.cached_input_tokens for u in usage),
            "output_tokens": sum(u.output_tokens for u in usage),
            "seconds": archive.seconds or 0.0,
            "handoff_warranted": archive.grade.handoff_warranted,
            "termination": archive.record.termination,
            "completion": scores.get(COMPLETION),
            "quality": scores.get(QUALITY),
            "spend_usd": episode_spend(settings, archive.summary, archive.record),
        }
    )


def gating_run(
    done: Finished, arm: str, reward: RewardPolicy, settings: Settings | None = None
) -> GatingRun:
    """One validation episode as the gate needs it: since note 059 with its seconds (when the
    episode measured them), the grader's warrant for a handoff, tokens apart and how it ended;
    since note 100 its spend, priced under `settings`' profile."""
    usage = done.summary.usage if done.summary else ()
    # Design note 079: the judges' scores on the episode, none when unscored or judges are off.
    scores = {s.rubric: s.score for s in done.judged}
    return GatingRun.model_validate(
        {
            "department": done.plan.department,
            "task_id": done.plan.task_id,
            "arm": arm,
            "outcome": done.report.outcome,
            "handed_off": record_handed_off(done.record, reward),
            "tokens": sum(u.input_tokens + u.output_tokens for u in usage),
            "input_tokens": sum(u.input_tokens for u in usage),
            "cached_input_tokens": sum(u.cached_input_tokens for u in usage),
            "output_tokens": sum(u.output_tokens for u in usage),
            "seconds": done.seconds or 0.0,
            "handoff_warranted": done.report.handoff_warranted,
            "termination": done.record.termination,
            "completion": scores.get(COMPLETION),
            "quality": scores.get(QUALITY),
            "spend_usd": episode_spend(settings, done.summary, done.record),
        }
    )


def episode_ceiling(settings: Settings, policy: GatePolicy) -> EpisodeCeiling | None:
    """`budgets.yaml`'s per-episode ceiling, when the policy reads it (note 059)."""
    if policy.cost.ceiling_from is None:
        return None
    return settings.workspace.budgets.episode


def people_routing(settings: Settings) -> PeopleRouting:
    try:
        return load_routing(settings.root / settings.workspace.habitat.constitution)
    except RoutingError as error:
        raise GateRefusedError(str(error)) from error


def autonomy_of(
    log: Log, policy: GatePolicy, agent: str, mode: GateMode
) -> AutonomyEvidence | None:
    """People's checking of the agent's recent work, when the gate decides autonomously under a
    policy with the precondition (B059.8); counted before the gate's own episodes. An
    experiment arm's run is quarantined (note 025): its promotions never reach the workspace's
    agents, so the precondition does not apply there."""
    if mode != "autonomous" or policy.autonomy is None:
        return None
    if any(isinstance(e.payload, ExperimentStarted) for e in log):
        return None
    return autonomy_evidence(log, agent, policy.autonomy.window)


def answer_now(
    store: EventStore,
    decided: tuple[str, Layer, int],
    answer: bool | None,
    person: Actor,
    routing: PeopleRouting,
) -> tuple[bool, bool]:
    """A person's immediate answer to a decision (promoted, declined), through the request
    it raised (note 061); none leaves the decision waiting with its request open."""
    if answer is None:
        return False, False
    agent, layer, seq = decided
    result = decide_now(
        store, agent, layer, seq, approve=answer, reason="approved" if answer else "declined",
        person=person, routing=routing,
    )  # fmt: skip
    if isinstance(result, str):
        raise GateRefusedError(result)
    return answer, not answer


class _Tasks(BaseModel):
    tasks: tuple[dict[str, str], ...]


def agent_tasks(
    client: httpx.Client, services: Registry, agent: AgentManifest, split: str
) -> tuple[tuple[str, str], ...]:
    """The agent's tasks of one open split, from the env runtime (never the sealed set)."""
    found: list[tuple[str, str]] = []
    for department in agent.badges:
        url = f"{services.services['env'].url}/departments/{department}/tasks"
        response = client.get(url, params={"split": split})
        if response.status_code >= 400:
            raise EpisodeError(f"listing {department} tasks failed: {response.text[:200]}")
        found.extend((department, t["id"]) for t in _Tasks.model_validate(response.json()).tasks)
    return tuple(found)


def _arm(
    settings: Settings,
    context: AgentContext,
    profile: HarnessProfile | None,
    models: Mapping[str, ModelEndpoint] | None = None,
) -> dict[str, object]:
    """One arm's configuration; the plugins its profile names only when there are any, so a
    grader from before Phase 8 reads every request without them (note 053); the arm's own
    model endpoints per module only when given (notes 040 and 099)."""
    from habitat_control.shell.plugins import load_plugins  # it imports this module

    plugins = load_plugins(settings, profile)
    return {
        "context": context.model_dump(mode="json"),
        "harness": profile.model_dump(mode="json") if profile else None,
        **({"plugins": [p.model_dump(mode="json") for p in plugins]} if plugins else {}),
        **(
            {"models": {m: e.model_dump(mode="json") for m, e in models.items()}}
            if models is not None
            else {}
        ),
    }


def sealed_request(
    settings: Settings,
    services: Registry,
    agent: AgentManifest,
    candidate: AgentContext,
    incumbent: AgentContext,
    purpose: str,
    *,
    candidate_profile: HarnessProfile | None = None,
    incumbent_profile: HarnessProfile | None = None,
    candidate_models: Mapping[str, ModelEndpoint] | None = None,
    incumbent_models: Mapping[str, ModelEndpoint] | None = None,
    meter: str | None = None,
) -> dict[str, object]:
    """The grader's request: one configuration per arm (note 040); none for a profile runs
    the harness's defaults, as every sealed run before Phase 5 did. `candidate_models` and
    `incumbent_models` are an arm's own endpoints per module, such as a model option's (note
    099); none, the request's shared models. With a judge host, the
    judges the grader runs on sealed episodes in its own zone (note 079), only when there are
    any, so a grader from before reads every request without them. `meter` is the request's
    meter tag (`<account>/measure/-`, design note 103 §7): every endpoint sends it, and the
    grader returns the aggregate of the calls that carried it."""
    judges = sealed_judges(settings.judges, lambda role: tagged(resolve(settings, role), meter))
    candidate_models = (
        {m: tagged(e, meter) for m, e in candidate_models.items()} if candidate_models else None
    )
    incumbent_models = (
        {m: tagged(e, meter) for m, e in incumbent_models.items()} if incumbent_models else None
    )
    tools: dict[str, object] = {}
    for department in agent.badges:
        plan = plan_episode(settings.workspace, department, "sealed", agent.id)
        if isinstance(plan, Problem):
            raise EpisodeError(plan.render())
        tools[department] = tool_route(settings, services, plan)
    customers = {d: customer_endpoint(settings, d, meter) for d in agent.badges}
    # Design notes 069 and 071: the grader's slots, and the profile it prices archives with.
    pacing = narrowest(
        settings.workspace, agent_backends(settings.workspace, settings.profile, agent.id)
    )
    return {
        **({"pacing": pacing.model_dump(mode="json")} if pacing is not None else {}),
        "profile": settings.profile,
        "purpose": purpose,
        "agent": {
            "id": agent.id,
            "name": agent.name,
            "role_card": agent.role_card,
            "harness": agent.harness,
            "modules": list(agent.modules),
        },
        "arms": {
            "candidate": _arm(settings, candidate, candidate_profile, candidate_models),
            "incumbent": _arm(settings, incumbent, incumbent_profile, incumbent_models),
        },
        "models": {
            m: e.model_dump(mode="json")
            for m, e in agent_models(settings, agent.id, agent.modules, tag=meter).items()
        },
        "customers": {d: e.model_dump(mode="json") if e else None for d, e in customers.items()},
        "tools": tools,
        "env_url": services.services["env"].url,
        "rollout_url": services.services["rollout"].url,
        **({"judges": judges.model_dump(mode="json")} if judges is not None else {}),
        **({"meter": meter} if meter is not None else {}),
    }


def request_sealed(
    client: httpx.Client,
    services: Registry,
    body: dict[str, object],
    store: EventStore | None = None,
) -> SealedEvidence:
    """The grader's sealed evidence; a judge's call that met a key past its gateway budget
    stops the request (409 `gateway_budget: ...`, design note 103 §6). With the run's `store`,
    the measurement is recorded as started before the call and as ended after it, so the page
    shows it under seal while it runs (design note 128 §4)."""
    if store is None:
        return _sealed_call(client, services, body)
    agent = str(cast(dict[str, object], body.get("agent", {})).get("id", ""))
    store.append(
        SealedMeasurementStarted(
            agent=agent,
            purpose=str(body.get("purpose", "")),
            departments=tuple(cast(dict[str, object], body.get("tools", {}))),
        ),
        GATE,
        datetime.now(UTC),
    )
    outcome: Literal["measured", "failed"] = "failed"
    try:
        found = _sealed_call(client, services, body)
        outcome = "measured"
        return found
    finally:
        store.append(SealedMeasurementEnded(agent=agent, outcome=outcome), GATE, datetime.now(UTC))


def _sealed_call(
    client: httpx.Client, services: Registry, body: dict[str, object]
) -> SealedEvidence:
    url = f"{services.services['grader'].url}/gate/sealed"
    response = client.post(url, json=body, timeout=SEALED_TIMEOUT)
    if response.status_code == 409 and _detail(response).startswith("gateway_budget"):
        raise BudgetSpentError(f"the sealed measurement: {_detail(response)}")
    if response.status_code >= 400:
        raise EpisodeError(
            f"sealed evidence failed ({response.status_code}): {response.text[:300]}"
        )
    return SealedEvidence.model_validate(response.json())


def _detail(response: httpx.Response) -> str:
    try:
        found: object = response.json()
    except ValueError:
        return response.text
    detail = cast(dict[str, object], found).get("detail") if isinstance(found, dict) else None
    return str(detail) if detail is not None else response.text


def _validation_rejects(decision: Decision) -> bool:
    return any(r.rule == "validation" and r.verdict == "reject" for r in decision.reasons)


@dataclass(frozen=True, slots=True)
class Arms:
    """What each arm runs: the gated layer from candidate and incumbent, the rest active."""

    candidate: tuple[AgentContext, HarnessProfile | None]
    incumbent: tuple[AgentContext, HarnessProfile | None]
    envelope: tuple[str, ...]


def _active_context(store: ArtefactStore, found: RegistryState, agent: str) -> AgentContext:
    current = active_artefact(found, agent, "context")
    if current is None:
        raise GateRefusedError(f"{agent} has no active context yet: run one episode to seed it")
    return get_context(store, current)


def _active_profile(
    store: ArtefactStore, found: RegistryState, agent: str
) -> HarnessProfile | None:
    current = active_artefact(found, agent, "harness")
    return get_profile(store, current) if current is not None else None


def gate_arms(
    settings: Settings,
    found: RegistryState,
    owner: AgentManifest,
    layer: Layer,
    candidate: str,
    incumbent: str,
    run_id: str = "",
    offers: Offers | None = None,
) -> Arms:
    """The two arms of a gate on `layer` (B040.5) and the envelope's problems (B040.1); with
    `offers`, a harness candidate's tool names and retrieval are checked too (note 065)."""
    store = artefact_store(settings)
    envelope = envelope_policy(settings)
    if layer == "context":
        tried, live = get_context(store, candidate), get_context(store, incumbent)
        profile = _active_profile(store, found, owner.id)
        return Arms(
            candidate=(tried, profile),
            incumbent=(live, profile),
            envelope=tuple(
                dict.fromkeys(
                    (*fit_problems(tried, owner), *context_envelope_problems(tried, live, envelope))
                )
            ),
        )
    if layer == "harness":
        from habitat_control.shell.plugins import plugin_standings  # it imports this module

        tried_profile, live_profile = get_profile(store, candidate), get_profile(store, incumbent)
        context = _active_context(store, found, owner.id)
        # Note 053: outside a round, a plugin the candidate adds must be approved by a person.
        cleared = plugin_standings(ensure_run(settings, run_id or settings.workspace.habitat.name))
        return Arms(
            candidate=(context, tried_profile),
            incumbent=(context, live_profile),
            envelope=tuple(
                dict.fromkeys(
                    (
                        *profile_fit_problems(tried_profile, owner),
                        *harness_envelope_problems(
                            tried_profile,
                            live_profile,
                            envelope,
                            cleared,
                            sessions=offers(tried_profile) if offers else None,
                        ),
                    )
                )
            ),
        )
    raise GateRefusedError(f"the {layer} layer has no gate here (note 121 removed the model layer)")


def run_gate(
    settings: Settings,
    services: Registry,
    *,
    agent: str,
    candidate: str,
    run_id: str,
    approve: Approve,
    person: Actor,
    layer: Layer = "context",
    full: bool = False,
    rule: GateRule = "as_specified",
    mode: GateMode | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Callable[[str], None] = lambda _: None,
) -> GateRun:
    if layer == "model":
        raise GateRefusedError("the model layer was removed with owned model training (note 121)")
    if layer == "improver":
        # Design note 050: its evidence is probe rounds for a probe agent, in its own module.
        raise GateRefusedError(
            "improver configs go through the meta gate: "
            "habitat gate --layer improver --kind K --probe-agent A"
        )
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    store = ensure_run(settings, run_id)
    found = registry(store.read())
    owner = manifest(settings, agent)
    incumbent_id = active_artefact(found, agent, layer)
    if incumbent_id is None:
        raise GateRefusedError(f"{agent} has no active {layer} yet: run one episode to seed it")
    if not any(
        (c.agent, c.layer, c.candidate) == (agent, layer, candidate) for c in found.candidates
    ):
        raise GateRefusedError(f"{candidate} was not proposed for {agent} ({layer})")
    policy = gate_policy(settings)
    reward = reward_policy(settings)
    routing = people_routing(settings)
    strict = is_strict(envelope_policy(settings), layer)
    chosen_mode = mode or policy.mode
    arms = gate_arms(
        settings, found, owner, layer, candidate, incumbent_id, run_id,
        offers_for(settings, owner, services, connect),
    )  # fmt: skip
    ceiling = episode_ceiling(settings, policy)
    autonomy = autonomy_of(store.read(), policy, agent, chosen_mode)

    def record(decision: Decision, evidence: Evidence) -> int:
        event = GateDecided(
            agent=agent,
            layer=layer,
            candidate=candidate,
            incumbent=incumbent_id,
            outcome=decision.outcome,
            mode=chosen_mode,
            reasons=decision.reasons,
            validation=evidence.validation,
            sealed=evidence.sealed,
        )
        seq = store.append(event, GATE, datetime.now(UTC)).seq
        # Note 061: a recommendation or a hold raises its request before anyone answers.
        raise_due(store, routing)
        return seq

    if arms.envelope:
        evidence = Evidence(validation=None, sealed=None)
        decision = decide(policy, evidence, arms.envelope, rule, strict=strict)
        return GateRun(decision, record(decision, evidence), evidence, False, False)
    limit = policy.limits.sealed_evaluations_per_agent
    # Design note 040: looks on any layer count against the agent's one limit.
    if rule == "as_specified" and sealed_evaluations(found, agent) >= limit:
        raise GateRefusedError(
            f"{agent} has used its {limit} sealed evaluations in this run: "
            "a person raises limits.sealed_evaluations_per_agent in gate.yaml"
        )
    with connect() as http:
        tasks = agent_tasks(http, services, owner, "validation")
    prefix = gate_prefix(
        agent, layer, candidate, incumbent_id, settings.profile,
        last_decision(store.read(), agent, layer, candidate),
    )  # fmt: skip
    runs = validation_runs(
        settings, services, store, owner=owner, arms=arms, tasks=tasks,
        repeats=policy.validation.repeats, reward=reward, run_id=run_id, prefix=prefix,
        client=client, progress=progress,
    )  # fmt: skip
    validation = validation_evidence(runs, policy)
    sealed: SealedEvidence | None = None
    early = decide(policy, Evidence(validation=validation, sealed=None), (), rule)
    if rule == "as_specified" and (full or not _validation_rejects(early)):
        progress("sealed evidence from the grader")
        body = sealed_request(
            settings, services, owner, arms.candidate[0], arms.incumbent[0], "gate",
            candidate_profile=arms.candidate[1], incumbent_profile=arms.incumbent[1],
            meter=episode_tag(run_id, "gate-sealed"),
        )  # fmt: skip
        with connect() as http:
            sealed = request_sealed(http, services, body, store)
    evidence = Evidence(validation=validation, sealed=sealed)
    # Note 081, amended 10 Oct 2026: the completion guard reads the judge's agreement with
    # real people in this run's log, as it stands when the gate decides.
    calibration = completion_calibration(settings, store.read())
    decision = decide(
        policy, evidence, (), rule, strict=strict, calibration=calibration, ceiling=ceiling,
        autonomy=autonomy,
    )  # fmt: skip
    seq = record(decision, evidence)
    promoted = declined = False
    if decision.outcome == "promote" and chosen_mode == "autonomous":
        promoted = _promote(
            store, agent, layer, candidate, incumbent_id, seq, GATE, "autonomous gate"
        )
        # Note 061: an autonomous promotion goes to a person for review, on the loop.
        raise_due(store, routing)
    elif decision.outcome in ("promote", "hold"):
        promoted, declined = answer_now(
            store, (agent, layer, seq), approve(decision), person, routing
        )
    return GateRun(decision, seq, evidence, promoted, declined)


Planned = tuple[str, str, int, str]  # department, task, seed (the repeat), arm


def validation_runs(
    settings: Settings,
    services: Registry,
    store: EventStore,
    *,
    owner: AgentManifest,
    arms: Arms,
    tasks: tuple[tuple[str, str], ...],
    repeats: int,
    reward: RewardPolicy,
    run_id: str,
    prefix: str,
    client: Callable[[], httpx.Client] | None,
    progress: Callable[[str], None],
) -> list[GatingRun]:
    """The validation pairs, in the backends' slots (design note 069). The plan is fixed
    first and runs are kept by their place in it, so the evidence is the same whatever order
    episodes finish in. Each planned episode is named under `prefix`; episodes the log
    already graded under their names (a gate stopped part-way) are reused, not run again."""
    configured = {"incumbent": arms.incumbent, "candidate": arms.candidate}
    plan: list[Planned] = [
        (department, task_id, repeat, arm)
        for department, task_id in tasks
        for repeat in range(repeats)
        for arm in ("incumbent", "candidate")
    ]
    # Register both arms before any episode runs: the pool's threads then only read.
    for context, profile in configured.values():
        store_context(settings, store, context)
        if profile is not None:
            store_profile(settings, store, profile)
    trajectories = archive_store(settings, run_id)
    reused: dict[int, GatingRun] = {}
    log = store.read()
    for index, digest in graded_by_prefix(log, prefix).items():
        archive = trajectories.read(digest) if index < len(plan) else None
        if archive is None:
            continue
        department, task_id, _, arm = plan[index]
        reused[index] = archived_run(
            archive, department, task_id, arm, reward, judged_scores(log, archive.episode_id),
            settings,
        )  # fmt: skip
    if reused:
        progress(f"validation: {len(reused)} of {len(plan)} episodes already ran; reusing them")

    def one(index: int) -> tuple[GatingRun, int, int]:
        from habitat_control.shell.retry import retrying  # it imports the runner

        department, task_id, repeat, arm = plan[index]
        context, profile = configured[arm]
        progress(f"validation {department} {task_id} ({arm}, seed {repeat})")
        # Note 036: a transient failure (a dropped connection, a model that stayed
        # throttled) runs the episode again, under a new id; it is never graded.
        done = retrying(
            lambda: run_episode(
                settings, services, department=department, task_id=task_id, agent=owner.id,
                seed=repeat, run_id=run_id, client=client, context=context, profile=profile,
                episode_id=planned_prefix(prefix, index) + uuid.uuid4().hex[:8],
                with_baselines=False,
            ),
            notify=progress,
        )  # fmt: skip
        return (gating_run(done, arm, reward, settings), *throttling(done))

    missing = [i for i in range(len(plan)) if i not in reused]
    pools = slot_pools(settings.workspace)
    claim = episode_claim(settings.workspace, settings.profile, owner.id)
    ran = dict(zip(missing, run_paced(missing, one, pools, lambda _: claim), strict=True))
    return [reused[i] if i in reused else ran[i] for i in range(len(plan))]


def _promote(
    store: EventStore,
    agent: str,
    layer: Layer,
    candidate: str,
    previous: str,
    seq: int,
    actor: Actor,
    reason: str,
) -> bool:
    store.append(
        ArtefactPromoted(
            agent=agent,
            layer=layer,
            artefact=candidate,
            previous=previous,
            gate=seq,
            reason=reason,
        ),
        actor,
        datetime.now(UTC),
    )
    return True
