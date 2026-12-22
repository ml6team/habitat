# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
# pyright: reportPrivateUsage=false
"""A harness round: GEPA's `optimize_anything` over a profile's settings (design note 042).

The candidate is one JSON text. The evaluator checks it against the schema and the envelope
before anything runs, then asks control's job API for one episode per task with that
profile; the score is the training reward control returns. A refused candidate scores 0
with the reason as side information and never reaches the job API.

Design note 102: as the context round, the harness round reserves a whole iteration, keeps an
equal but cheaper child under a tie saving, plays a curriculum's variants, names the
cheapest of tied candidates its best and returns its finished iterations when refused.
Design note 103: so it does when control refuses a reflection call, or the gateway refuses one
for its key's budget.

Design note 109: with a coding endpoint (`request.coding`) the round searches configuration and
code together. The candidate becomes two texts, `bundle` (the profile's version 2 plugins) and
`settings`, walked round-robin, `bundle` first. The coding agent proposes bundles at GEPA's
`reflection_strategy` seam and GEPA's own reflection the settings. A bundle child is refused
locally by the workshop's rules or climbs the ladder through the job API before any episode; a
child that fails scores 0 with the reasons as side information, one that passes runs with its
registered plugins. A bundle child GEPA's criterion accepts is admitted only on a second
minibatch. The result lists every mined cluster with its surface, carries each candidate's
bundle, and retires from the best the plugins that never fired in its selection episodes.
Without a coding endpoint the round is exactly as before.
"""

import sys
import threading
from collections.abc import Callable, Sequence
from typing import Any, Protocol, runtime_checkable

from gepa.core.result import GEPAResult
from gepa.optimize_anything import (
    EngineConfig,
    GEPAConfig,
    ReflectionConfig,
    _build_reflection_prompt_template,
    optimize_anything,
)
from gepa.proposer.reflective_mutation.reflection_lm import StatelessReflectionLM
from gepa.strategies.acceptance import StrictImprovementAcceptance
from habitat_core.canonical import canonical_json
from habitat_core.context import AgentContext
from habitat_core.harness import HarnessProfile, settings_text
from habitat_core.lab_types import RoundStop
from habitat_core.learning import (
    STOPS,
    HarnessRequest,
    HarnessResult,
    JobResult,
    LadderRequest,
    LadderResult,
    LearnTask,
)
from habitat_core.problems import Problem

from habitat_learn.core.allowance import WITH_ADMISSION
from habitat_learn.core.bundles import retirement
from habitat_learn.core.harness import (
    SideInfo,
    background,
    bundle_refused_info,
    check_candidate,
    episode_info,
    harness_result,
    objective,
    refused_info,
    valid_indices,
)
from habitat_learn.shell.coding_agent import BUNDLE, CodingAgent
from habitat_learn.shell.jobs import JobError, RoundStopped
from habitat_learn.shell.models import Models, TextModel, text_model
from habitat_learn.shell.round_budget import (
    CostAcceptance,
    CostLedger,
    ReservingStopper,
    SecondMinibatch,
    episode_cost,
    recovered,
    saved_lineage,
)
from habitat_learn.shell.sampler import exposure_sampler
from habitat_learn.shell.workshop import Workshop

Log = Callable[[str], None]
# GEPA's key for a plain-text candidate (`optimize_anything`'s str mode).
TEXT_KEY = "current_candidate"
# Design note 109 §1: the two components of a round that searches code, in GEPA's order.
SETTINGS = "settings"


def component_order(named: Sequence[str]) -> tuple[str, ...]:
    """B131.8: the order a round that searches code walks its components: the request's,
    else note 109's, bundle first."""
    return tuple(named) if named else (BUNDLE, SETTINGS)


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def text_of(candidate: dict[str, str]) -> str:
    """The candidate's text: `optimize_anything` keeps a plain text under one key."""
    return candidate.get(TEXT_KEY, "")


def candidate_key(candidate: dict[str, str]) -> str:
    """A two-component candidate's key in the round's ledgers."""
    return canonical_json(candidate)


class ProfileJobs(Protocol):
    def episode(
        self,
        task: LearnTask,
        context: AgentContext | None = None,
        seed: int = 0,
        profile: HarnessProfile | None = None,
    ) -> JobResult: ...


@runtime_checkable
class WorkshopJobs(ProfileJobs, Protocol):
    """The job API of a round that searches code: episodes and the ladder (note 109 §6)."""

    def ladder(self, request: LadderRequest) -> LadderResult: ...


class HarnessEvaluator:
    """`optimize_anything`'s evaluator: (candidate, task) -> (score, side information). The
    candidate is the settings' text, or, in a round that searches code, the two components;
    then the `workshop` decides which plugins its profile runs with, or refuses it."""

    def __init__(
        self,
        request: HarnessRequest,
        jobs: ProfileJobs,
        log: Log = _stderr,
        ledger: CostLedger | None = None,
        workshop: Workshop | None = None,
    ) -> None:
        self.request = request
        self.jobs = jobs
        self.log = log
        self.ledger = ledger if ledger is not None else CostLedger()
        self.workshop = workshop
        self.episodes = 0
        self.refused = 0
        # Design note 130 §9: GEPA may call the evaluator from several threads at once.
        self.books = threading.Lock()

    def __call__(
        self, candidate: str | dict[str, str], example: LearnTask
    ) -> tuple[float, SideInfo]:
        text = candidate if isinstance(candidate, str) else candidate.get(SETTINGS, "")
        key = candidate if isinstance(candidate, str) else candidate_key(candidate)
        found = check_candidate(
            text, self.request.active, self.request.envelope, self.request.sessions
        )
        if isinstance(found, Problem):
            with self.books:
                self.refused += 1
                self.log(f"candidate refused before any episode: {found.message}")
                self.ledger.record(key, example, episode_cost(0.0, None))
            return 0.0, refused_info(found.message)
        if not isinstance(candidate, str) and self.workshop is not None:
            with self.books:
                ran = self.workshop.profile(found, candidate.get(BUNDLE, self.workshop.seed))
                if isinstance(ran, tuple):
                    self.refused += 1
                    self.ledger.record(key, example, episode_cost(0.0, None))
            if isinstance(ran, tuple):
                return 0.0, bundle_refused_info(ran)
            found = ran
        try:
            result = self.jobs.episode(example, None, 0, found)
        except JobError as error:
            with self.books:
                self.log(f"episode {example.department} {example.task_id} refused: {error}")
                self.ledger.record(key, example, episode_cost(0.0, None))
            return 0.0, {
                "Task": f"{example.department} task {example.task_id}",
                "Error": str(error),
            }
        with self.books:
            self.episodes += 1
            self.ledger.record(key, example, episode_cost(result.reward.score, result))
            if self.workshop is not None:
                self.workshop.seen(key, result)
            self.log(
                f"episode {self.episodes}: {example.split} {example.department} "
                f"{example.task_id} {result.outcome}, reward {result.reward.score:g}"
            )
        return result.reward.score, episode_info(result)


def run_harness_round(
    request: HarnessRequest,
    jobs: ProfileJobs,
    *,
    reflection: Any = None,
    log: Log = _stderr,
    models: Models | None = None,
    coding: TextModel | None = None,
    workshop: Workshop | None = None,
) -> HarnessResult:
    """`reflection` replaces the reflection model (tests); `models` builds it, reports what it
    used (design note 100) and asks the job API to admit its calls (design note 103). With a
    coding endpoint the round searches code too (design note 109): `coding` replaces the coding
    model, and `workshop` is the round's workshop (tests read it)."""
    if request.coding is not None:
        return _code_round(
            request, jobs, reflection=reflection, log=log, models=models, coding=coding,
            workshop=workshop,
        )  # fmt: skip
    built = models if models is not None else Models()
    ledger = CostLedger()
    evaluator = HarnessEvaluator(request, jobs, log, ledger)
    train = list(request.train)
    stopper = ReservingStopper(request.budget, request.minibatch, len(request.validation))
    config = GEPAConfig(
        engine=EngineConfig(
            run_dir=request.run_dir,
            seed=request.seed,
            display_progress_bar=False,
            raise_on_exception=False,
            candidate_selection_strategy=request.selection,
            # Design note 102: an equal child is kept when cheaper by the config's margin.
            acceptance_criterion=(
                CostAcceptance(request.tie_saving, ledger, train, text_of)
                if request.tie_saving is not None
                else "strict_improvement"
            ),
            # Design note 130 §9: as many episodes at once as the request allows (one on an
            # Ollama slot, note 037).
            parallel=request.parallel > 1,
            max_workers=request.parallel,
        ),
        reflection=ReflectionConfig(
            reflection_lm=reflection or built.reflection(request.reflection, text_model),
            reflection_minibatch_size=request.minibatch,
            module_selector="round_robin",
            batch_sampler=exposure_sampler(train, request.minibatch, request.seed),
            skip_perfect_score=False,
        ),
        merge=None,
        refiner=None,
        # Design note 102: the whole iteration is reserved before it starts.
        stop_callbacks=[stopper],
    )
    stopped: RoundStop | None = None
    try:
        found: GEPAResult[Any, Any] = optimize_anything(
            seed_candidate=settings_text(request.active.settings),
            evaluator=evaluator,
            dataset=train,
            valset=list(request.validation),
            objective=objective(request.objective_addition, request.limits),
            background=background(request.envelope, request.background_addition, request.sessions),
            config=config,
        )
        iterations = stopper.finished
    except RoundStopped as stop:  # control's 409, or the gateway's budget (note 103)
        stopped = STOPS[stop.refused.cause]
        log(f"round stopped: {stop.refused.text}")
        saved = recovered(request.run_dir, TEXT_KEY)
        if saved is None:
            seed = [settings_text(request.active.settings)]
            return _harness_result(
                request, seed, [[None]], [0.0], evaluator, built, ledger, 0, stopped
            )
        found, iterations = saved
    texts = [text_of(candidate) for candidate in found.candidates]
    log(
        f"round {request.round}: {len(texts)} candidates, {evaluator.episodes} episodes, "
        f"{evaluator.refused} refused proposals"
    )
    return _harness_result(
        request, texts, found.parents, found.val_aggregate_scores, evaluator, built, ledger,
        iterations, stopped,
    )  # fmt: skip


def _harness_result(
    request: HarnessRequest,
    texts: list[str],
    parents: Any,
    scores: list[float],
    evaluator: HarnessEvaluator,
    built: Models,
    ledger: CostLedger,
    iterations: int,
    stopped: RoundStop | None,
) -> HarnessResult:
    validation = list(request.validation)
    result = harness_result(
        texts, parents, scores, request.active, request.envelope, evaluator.episodes,
        request.sessions, costs=[ledger.of(text, validation) for text in texts],
    )  # fmt: skip
    return result.model_copy(
        update={"usage": built.usage(), "iterations": iterations, "stopped": stopped}
    )


# --- The round that searches code too (design note 109) ---------------------------------------


def _code_round(
    request: HarnessRequest,
    jobs: ProfileJobs,
    *,
    reflection: Any,
    log: Log,
    models: Models | None,
    coding: TextModel | None,
    workshop: Workshop | None,
) -> HarnessResult:
    assert request.coding is not None
    built = models if models is not None else Models()
    ledger = CostLedger()
    ladder = jobs if isinstance(jobs, WorkshopJobs) else None
    shop = workshop if workshop is not None else Workshop(request, ladder, log)
    # A resumed round climbs its bundles against the parents they came from.
    shop.parents.update(saved_lineage(request.run_dir, BUNDLE))
    evaluator = HarnessEvaluator(request, jobs, log, ledger, shop)
    train = list(request.train)
    # Design note 109 §7: an iteration may play the second minibatch too.
    stopper = ReservingStopper(
        request.budget, request.minibatch, len(request.validation), WITH_ADMISSION
    )
    goal = objective(request.objective_addition, request.limits)
    domain = background(request.envelope, request.background_addition, request.sessions)
    # GEPA's own reflection for the settings, with the template `optimize_anything` builds.
    settings = StatelessReflectionLM(
        reflection or built.reflection(request.reflection, text_model),
        _build_reflection_prompt_template(objective=goal, background=domain),
    )
    agent = CodingAgent(shop, coding or built.reflection(request.coding, text_model), settings, log)
    inner: Any = (
        CostAcceptance(request.tie_saving, ledger, train, candidate_key)
        if request.tie_saving is not None
        else StrictImprovementAcceptance()
    )
    admission = SecondMinibatch(
        criterion=inner,
        evaluate=lambda candidate, task: evaluator(candidate, task)[0],
        trainset=train,
        ledger=ledger,
        key=candidate_key,
        tie_saving=request.tie_saving,
        seed=request.seed,
        excluded=shop.cluster_tasks,
        decided=shop.admitted,
        component=BUNDLE,
    )
    config = GEPAConfig(
        engine=EngineConfig(
            run_dir=request.run_dir,
            seed=request.seed,
            display_progress_bar=False,
            raise_on_exception=False,
            candidate_selection_strategy=request.selection,
            acceptance_criterion=admission,
            parallel=request.parallel > 1,
            max_workers=request.parallel,
        ),
        reflection=ReflectionConfig(
            # The coding agent owns every reflection call (design note 109 §5).
            reflection_lm=None,
            reflection_strategy=agent,
            reflection_minibatch_size=request.minibatch,
            module_selector="round_robin",
            batch_sampler=exposure_sampler(train, request.minibatch, request.seed),
            skip_perfect_score=False,
        ),
        merge=None,
        refiner=None,
        stop_callbacks=[stopper],
    )
    texts = {BUNDLE: shop.seed, SETTINGS: settings_text(request.active.settings)}
    # Design note 131: the request's order is the order GEPA's round-robin walks.
    seed = {c: texts[c] for c in component_order(request.components)}
    stopped: RoundStop | None = None
    try:
        found: GEPAResult[Any, Any] = optimize_anything(
            seed_candidate=seed,
            evaluator=evaluator,
            dataset=train,
            valset=list(request.validation),
            objective=goal,
            background=domain,
            config=config,
        )
        iterations = stopper.finished
    except RoundStopped as stop:  # control's 409, or the gateway's budget (note 103)
        stopped = STOPS[stop.refused.cause]
        log(f"round stopped: {stop.refused.text}")
        saved = recovered(request.run_dir)
        if saved is None:
            return _code_result(
                request, [seed], [[None]], [0.0], evaluator, built, ledger, 0, stopped, shop
            )
        found, iterations = saved
    candidates = [dict(candidate) for candidate in found.candidates]
    log(
        f"round {request.round}: {len(candidates)} candidates, {evaluator.episodes} episodes, "
        f"{evaluator.refused} refused proposals, {len(shop.order)} bundles proposed"
    )
    return _code_result(
        request, candidates, found.parents, found.val_aggregate_scores, evaluator, built,
        ledger, iterations, stopped, shop,
    )  # fmt: skip


def _code_result(
    request: HarnessRequest,
    candidates: list[dict[str, str]],
    parents: Any,
    scores: list[float],
    evaluator: HarnessEvaluator,
    built: Models,
    ledger: CostLedger,
    iterations: int,
    stopped: RoundStop | None,
    shop: Workshop,
) -> HarnessResult:
    validation = list(request.validation)
    texts = [c.get(SETTINGS, "") for c in candidates]
    bundles = [shop.candidate_bundle(c.get(BUNDLE, shop.seed)) for c in candidates]
    result = harness_result(
        texts, parents, scores, request.active, request.envelope, evaluator.episodes,
        request.sessions, costs=[ledger.of(candidate_key(c), validation) for c in candidates],
        bundles=bundles,
    )  # fmt: skip
    found = list(result.candidates)
    retired: tuple[str, ...] = ()
    if result.best != 0:
        checked = [
            check_candidate(t, request.active, request.envelope, request.sessions) for t in texts
        ]
        index = valid_indices(checked, bundles)[result.best]
        selection = shop.selection(candidate_key(candidates[index]))
        found[result.best], retired = retirement(
            found[result.best], selection, frozenset(request.approved)
        )
        if retired:
            shop.log(f"retired from the best, never fired: {', '.join(retired)}")
    return result.model_copy(
        update={
            "candidates": tuple(found),
            "usage": built.usage(),
            "iterations": iterations,
            "stopped": stopped,
            "clusters": shop.clusters(),
            "retired": retired,
        }
    )
