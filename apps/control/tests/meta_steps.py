"""Shared context and scripted learners for the Phase 7 control features (notes 048 to 050).

Offline: fake services behind every job API; scripted learners call the job APIs over HTTP
as the real ones do. The context learner proposes the instruction the fake rollout passes
(`BETTER`) only when its request's minibatch is at least 5, so a `gepa` config's minibatch
decides what a probe round gains.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import yaml
from habitat_core.context import AgentContext, context_id
from habitat_core.episodes import Outcome
from habitat_core.events import Actor, ArtefactPromoted, CandidateProposed, GateDecided, Log
from habitat_core.gate import ArmSummary, GatePolicy, PairedSummary, Reason, SeedPair
from habitat_core.improvers import (
    GepaConfig,
    ImproverConfig,
    MetaConfig,
    improver_config_id,
    seed_config,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.learning import (
    ContextRequest,
    ContextResult,
    HarnessRequest,
    HarnessResult,
    JobResult,
    MetaEvaluationResult,
    MetaRequest,
    MetaResult,
    ProposedConfig,
    ProposedContext,
    ProposedHarness,
)
from habitat_core.meta import decide_improver, meta_evidence

from habitat_control.shell.contexts import operator
from habitat_control.shell.improvers import propose_config, resolve_config
from habitat_control.shell.meta import Learners
from habitat_control.shell.runner import Settings, ensure_run, run_episode, store_context

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REGISTRY,
    FakeServices,
    copy_reference,
    settings_for,
)

RUN = "commerce-demo"
SEED_CONTEXT = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
BETTER = "Follow the policy. Quote order ids with their #."
WORSE = "Follow the policy loosely."
ASKS = "Prefer a larger minibatch."
GATE = Actor(kind="system", id="gate")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.fakes.behaviour = passes_better
        self.context_requests: list[ContextRequest] = []
        self.harness_requests: list[HarnessRequest] = []
        self.meta_requests: list[MetaRequest] = []
        self.finds_better = True
        self.response: Any = None
        self.error: Exception | None = None
        self.result: Any = None
        self.promoted = ""
        self.meta_learner = plain_meta_learner(self)

    def settings(self) -> Settings:
        return settings_for(self.root, self.data)

    def log(self, run: str = RUN) -> Log:
        found = load((self.data / run / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found.log

    def learners(self) -> Learners:
        return Learners(
            context=scripted_context_learner(self),
            harness=scripted_harness_learner(self),
            meta=self.meta_learner,
        )

    def probe_runs(self) -> list[str]:
        if not self.data.is_dir():
            return []
        return sorted(p.name for p in self.data.iterdir() if p.name.startswith("meta"))

    def edit_constitution(self, name: str, change: dict[str, Any]) -> None:
        path = self.root / "constitution" / name
        data = yaml.safe_load(path.read_text())
        data.update(change)
        path.write_text(yaml.safe_dump(data))


def passes_better(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return ("pass" if resolve == BETTER else "fail"), False


def seed_active(ctx: Ctx, agent: str = "ava") -> None:
    run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id="1", agent=agent, seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


def _post(url: str, token: str, path: str, body: dict[str, Any]) -> httpx.Response:
    with httpx.Client(base_url=url, timeout=600) as http:
        return http.post(path, json=body, headers={"authorization": f"Bearer {token}"})


def scripted_context_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    """Evaluates the start and one candidate on validation task 7: `BETTER` when the request's
    minibatch is at least 5 and the context finds better at all, else `WORSE`."""

    def learner(request: ContextRequest, token: str) -> ContextResult:
        ctx.context_requests.append(request)
        better = ctx.finds_better and request.minibatch >= 5
        text = BETTER if better else WORSE
        candidate = request.active.model_copy(
            update={"instructions": {**request.active.instructions, "resolve": text}}
        )
        scores: list[float] = []
        for context in (request.active, candidate):
            body = {
                "department": "retail",
                "task_id": "7",
                "context": context.model_dump(mode="json"),
            }
            response = _post(request.jobs_url, token, "/jobs/episodes", body)
            assert response.status_code == 200, response.text
            scores.append(JobResult.model_validate(response.json()).reward.score)
        return ContextResult(
            candidates=(
                ProposedContext(
                    instructions={"resolve": request.active.instructions["resolve"]},
                    parents=(),
                    validation=scores[0],
                ),
                ProposedContext(instructions={"resolve": text}, parents=(0,), validation=scores[1]),
            ),
            best=1 if scores[1] > scores[0] else 0,
            episodes=2,
        )

    return learner


def scripted_harness_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    """Records its request and evaluates the active profile once on validation task 7."""

    def learner(request: HarnessRequest, token: str) -> HarnessResult:
        ctx.harness_requests.append(request)
        body = {
            "department": "retail",
            "task_id": "7",
            "context": None,
            "profile": request.active.model_dump(mode="json"),
        }
        response = _post(request.jobs_url, token, "/jobs/episodes", body)
        assert response.status_code == 200, response.text
        return HarnessResult(
            candidates=(ProposedHarness(settings=request.active.settings, parents=()),),
            best=0,
            episodes=1,
        )

    return learner


def _evaluate(request: MetaRequest, token: str, config: ImproverConfig) -> list[float]:
    scores: list[float] = []
    for seed in request.seeds:
        body = {"config": config.model_dump(mode="json"), "seed": seed}
        response = _post(request.jobs_url, token, "/jobs/meta-evaluations", body)
        assert response.status_code == 200, response.text
        scores.append(MetaEvaluationResult.model_validate(response.json()).score)
    return scores


def _meta_result(
    target: ImproverConfig, candidate: ImproverConfig, scores: list[list[float]]
) -> MetaResult:
    means = [sum(s) / len(s) for s in scores]
    return MetaResult(
        candidates=(
            ProposedConfig(config=target, parents=(), validation=means[0]),
            ProposedConfig(config=candidate, parents=(0,), validation=means[1]),
        ),
        best=1 if means[1] > means[0] else 0,
        evaluations=sum(len(s) for s in scores),
    )


def candidate_for(request: MetaRequest, layered: bool) -> ImproverConfig:
    """The scripted reflection: a meta config asking for a larger minibatch at level 2; at
    level 1 a minibatch of 5, or, layered, only when the round's meta config asks for it."""
    if isinstance(request.target, MetaConfig):
        return request.target.model_copy(update={"objective_addition": ASKS})
    assert isinstance(request.target, GepaConfig)
    if not layered or request.meta.objective_addition == ASKS:
        return request.target.model_copy(update={"minibatch": 5})
    return request.target.model_copy(update={"selection": "current_best"})


def scripted_meta_learner(ctx: Ctx, layered: bool):  # type: ignore[no-untyped-def]
    def learner(request: MetaRequest, token: str) -> MetaResult:
        ctx.meta_requests.append(request)
        candidate = candidate_for(request, layered)
        scores = [_evaluate(request, token, request.target), _evaluate(request, token, candidate)]
        return _meta_result(request.target, candidate, scores)

    return learner


def plain_meta_learner(ctx: Ctx):  # type: ignore[no-untyped-def]
    return scripted_meta_learner(ctx, layered=False)


def activate_config(ctx: Ctx, config: ImproverConfig) -> str:
    """Propose a config by a person and promote it on a recorded meta gate decision, as a
    passed meta gate and a person's approval would."""
    settings = ctx.settings()
    seed = seed_config(config.kind)
    store = ensure_run(settings, RUN)
    resolve_config(settings, store, config.kind)
    found = propose_config(
        settings, RUN, config, parent=improver_config_id(seed), improver="person",
        round_id="person-test", actor=operator(),
    )  # fmt: skip
    evidence = meta_evidence(
        (
            SeedPair(
                seed=7,
                candidate_gain=0.5,
                candidate_rollouts=2,
                incumbent_gain=0.0,
                incumbent_rollouts=2,
            ),
            SeedPair(
                seed=8,
                candidate_gain=0.5,
                candidate_rollouts=2,
                incumbent_gain=0.0,
                incumbent_rollouts=2,
            ),
        ),
        0.95,
    )
    decision = decide_improver(GatePolicy(version=0), evidence, ())
    seq = store.append(
        GateDecided(
            agent=config.kind,
            layer="improver",
            candidate=found,
            incumbent=improver_config_id(seed),
            outcome=decision.outcome,
            mode="supervised",
            reasons=decision.reasons,
            validation=None,
            sealed=None,
            meta=evidence,
        ),
        GATE,
        datetime.now(UTC),
    ).seq
    store.append(
        ArtefactPromoted(
            agent=config.kind,
            layer="improver",
            artefact=found,
            previous=improver_config_id(seed),
            gate=seq,
            reason="approved",
        ),
        operator(),
        datetime.now(UTC),
    )
    return found


def activate_context(ctx: Ctx, text: str) -> str:
    """Promote a context candidate in the workspace run, as a gate and a person would."""
    settings = ctx.settings()
    store = ensure_run(settings, RUN)
    candidate = SEED_CONTEXT.model_copy(
        update={"instructions": {**SEED_CONTEXT.instructions, "resolve": text}}
    )
    store_context(settings, store, candidate, (context_id(SEED_CONTEXT),))
    found = context_id(candidate)
    store.append(
        CandidateProposed(
            agent="ava", layer="context", candidate=found, parent=context_id(SEED_CONTEXT),
            improver="person", round="person-test",
        ),
        operator(),
        datetime.now(UTC),
    )  # fmt: skip
    arm = ArmSummary(rate=0.5, handoff_rate=0.0, tokens=100, episodes=2, alarms=0)
    held = arm.model_copy(update={"rate": 0.0})
    summary = PairedSummary(
        n=2, repeats=1, confidence=0.95, candidate=arm, incumbent=held, diff=0.5, low=-1.0,
        high=1.0, excluded=0,
    )  # fmt: skip
    seq = store.append(
        GateDecided(
            agent="ava", layer="context", candidate=found, incumbent=context_id(SEED_CONTEXT),
            outcome="promote", mode="supervised",
            reasons=(Reason(rule="validation", verdict="pass", text="validation"),),
            validation=summary, sealed=None,
        ),
        GATE,
        datetime.now(UTC),
    ).seq  # fmt: skip
    store.append(
        ArtefactPromoted(
            agent="ava", layer="context", artefact=found, previous=context_id(SEED_CONTEXT),
            gate=seq, reason="approved",
        ),
        operator(),
        datetime.now(UTC),
    )  # fmt: skip
    return found
