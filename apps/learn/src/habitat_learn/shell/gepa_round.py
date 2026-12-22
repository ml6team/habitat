# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""A context round: GEPA core over episodes run by control's job API (design note 023).

GEPA proposes instruction texts per optimised module; the adapter evaluates a candidate by
asking control to run one episode per task with that context, scores it with the training
reward control returns, and builds the reflective dataset from train episodes only.

Design note 102: the round never starts an iteration it cannot finish, keeps an equal but
cheaper child when its config sets a tie saving, plays a curriculum's variants when its train
items hold any, reflects even when a minibatch passes, names the cheapest of tied candidates
its best, and returns its finished iterations when control refuses an episode.

Design note 103: control admits every reflection call first; a refused one, or one the gateway
refuses for its key's budget, stops the round the same way.

Design note 107 §7: the round's components are the modules that run and the sections a learner
writes (the playbook, the exemplars, the tool guides), walked round-robin in the request's
order. The adapter owns proposals, one kind per component (`shell/proposals.py`), and keeps the
round's passing train demonstrations. Acceptance is wrapped by the paired ledger, which counts
the playbook's item versions from the parent's and the child's minibatch replays.
"""

import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from gepa.api import optimize
from gepa.core.adapter import EvaluationBatch
from gepa.core.result import GEPAResult
from gepa.strategies.acceptance import StrictImprovementAcceptance
from habitat_core.canonical import canonical_json
from habitat_core.context import AgentContext, Exemplar, PlaybookItem
from habitat_core.lab_types import RoundStop
from habitat_core.learning import (
    STOPS,
    ContextRequest,
    ContextResult,
    JobResult,
    LearnTask,
)
from habitat_core.playbook import ItemCount, paired_counts

from habitat_learn.core.acceptance import best_by_cost
from habitat_learn.core.ledger import paired_outcomes, pending_counts, summed_counts
from habitat_learn.core.reflective import records
from habitat_learn.core.scorecard import objective_scores
from habitat_learn.core.sections import (
    candidate_context,
    demonstration_of,
    playbook_of,
    proposed_context,
    seed_candidate,
)
from habitat_learn.shell.jobs import JobClient, JobError, RoundStopped
from habitat_learn.shell.models import Models, text_model
from habitat_learn.shell.proposals import Proposals, reflection_template
from habitat_learn.shell.round_budget import (
    CostAcceptance,
    CostLedger,
    ReservingStopper,
    episode_cost,
    recovered,
    task_key,
)
from habitat_learn.shell.sampler import exposure_sampler

__all__ = ["EpisodeAdapter", "PairedLedger", "candidate_key", "reflection_template", "run_round"]

Log = Callable[[str], None]


def _stderr(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def candidate_key(candidate: dict[str, str]) -> str:
    return canonical_json(candidate)


class EpisodeAdapter:
    """GEPA's adapter: a candidate is the round's components, the modules' instructions and the
    searched sections (notes 023 and 107). Every evaluation's cost goes in the round's ledger
    (note 102); every passing train episode's demonstration goes in the round's pool (note 107
    §5). `proposals` owns GEPA's proposal seam; a caller that only evaluates passes none."""

    def __init__(
        self,
        active: AgentContext,
        jobs: JobClient,
        log: Log = _stderr,
        ledger: CostLedger | None = None,
        proposals: Proposals | None = None,
        parallel: int = 1,
    ) -> None:
        self.active = active
        self.jobs = jobs
        self.log = log
        self.ledger = ledger if ledger is not None else CostLedger()
        self.proposals = proposals
        # Design note 130 §9: how many of a batch's episodes may play at once.
        self.parallel = parallel
        self.episodes = 0
        self.pool: list[Exemplar] = []

    def context(self, candidate: Mapping[str, str]) -> AgentContext:
        return candidate_context(self.active, candidate)

    def _play(self, batch: list[LearnTask], context: AgentContext) -> list[JobResult | JobError]:
        """The batch's episodes in its order, up to `parallel` of them at once; the books are
        kept by the caller, in the batch's order, whatever order they finished in."""

        def one(task: LearnTask) -> JobResult | JobError:
            try:
                return self.jobs.episode(task, context)
            except JobError as error:
                return error

        if self.parallel <= 1 or len(batch) <= 1:
            return [one(task) for task in batch]
        with ThreadPoolExecutor(max_workers=min(self.parallel, len(batch))) as pool:
            return list(pool.map(one, batch))

    def evaluate(
        self, batch: list[LearnTask], candidate: dict[str, str], capture_traces: bool = False
    ) -> EvaluationBatch[JobResult | None, JobResult | None]:
        context = self.context(candidate)
        key = candidate_key(candidate)
        outputs: list[JobResult | None] = []
        scores: list[float] = []
        objectives: list[dict[str, float]] = []
        for task, played in zip(batch, self._play(batch, context), strict=True):
            if isinstance(played, JobError):
                error = played
                # An invalid candidate (422): its own fault, scored 0 (note 102).
                self.log(f"episode {task.department} {task.task_id} refused: {error}")
                outputs.append(None)
                scores.append(0.0)
                objectives.append({"success": 0.0})
                self.ledger.record(key, task, episode_cost(0.0, None))
                continue
            result = played
            self.episodes += 1
            self.ledger.record(key, task, episode_cost(result.reward.score, result))
            self.log(
                f"episode {self.episodes}: {task.split} {task.department} {task.task_id} "
                f"{result.outcome}, reward {result.reward.score:g}"
            )
            outputs.append(result)
            scores.append(result.reward.score)
            objectives.append(objective_scores(result))
            if (found := demonstration_of(result)) is not None:
                self.pool.append(found)
        # Design note 082: GEPA climbs the training reward; the judges' scores are objectives
        # its Pareto front keeps beside it.
        return EvaluationBatch(
            outputs=outputs,
            scores=scores,
            trajectories=outputs if capture_traces else None,
            objective_scores=objectives,
        )

    def make_reflective_dataset(
        self,
        candidate: dict[str, str],  # noqa: ARG002 (GEPA's adapter protocol)
        eval_batch: EvaluationBatch[JobResult | None, JobResult | None],
        components_to_update: list[str],
    ) -> Mapping[str, Sequence[Mapping[str, Any]]]:
        found = [r for r in (eval_batch.trajectories or []) if r is not None]
        return {component: records(found, component) for component in components_to_update}

    def propose_new_texts(
        self,
        candidate: dict[str, str],
        reflective_dataset: Mapping[str, Sequence[Mapping[str, Any]]],
        components_to_update: list[str],
    ) -> dict[str, str]:
        """GEPA's proposal seam (design note 107 §7): each component its own proposal."""
        if self.proposals is None:
            raise RuntimeError("this adapter evaluates only; it was given no proposals")
        return self.proposals.propose(
            candidate, reflective_dataset, components_to_update, self.pool
        )


def _played(evaluation: Any) -> list[JobResult | None]:
    """A minibatch evaluation's episodes, as GEPA hands them to acceptance."""
    if evaluation is None:
        return []
    found = evaluation.trajectories if evaluation.trajectories is not None else evaluation.outputs
    return list(found or [])


@dataclass
class PairedLedger:
    """The round's acceptance criterion (design note 107 §4, B107.11): on every decision it reads
    the parent's and the child's minibatch episodes, counts the playbook's item versions only one
    side holds, and then decides exactly as the criterion it wraps. A playbook absorbs the counts
    of the decisions since its lineage last did, at its next delta (`pending`, `absorb`)."""

    criterion: Any
    trainset: Sequence[LearnTask]
    start: AgentContext
    batches: list[tuple[ItemCount, ...]] = field(
        default_factory=lambda: list[tuple[ItemCount, ...]]()
    )
    absorbed: dict[str, int] = field(default_factory=dict[str, int])

    def _items(self, candidate: Mapping[str, str]) -> tuple[PlaybookItem, ...]:
        text = candidate.get("playbook")
        return playbook_of(text) if text is not None else self.start.playbook

    def should_accept(self, proposal: Any, state: Any) -> bool:
        parent = state.program_candidates[proposal.parent_program_ids[0]]
        tasks = [task_key(self.trainset[int(i)]) for i in proposal.subsample_indices or ()]
        before, after = _played(proposal.eval_before), _played(proposal.eval_after)
        if len(before) == len(after) == len(tasks):
            outcomes = paired_outcomes(tasks, before, after)
            self.batches.append(
                paired_counts(self._items(parent), self._items(proposal.candidate), outcomes)
            )
        return bool(self.criterion.should_accept(proposal, state))

    def pending(self, playbook: str) -> tuple[ItemCount, ...]:
        """The counts a playbook has not absorbed: every decision's, for the seed's."""
        return pending_counts(self.batches, self.absorbed.get(playbook, 0))

    def absorb(self, playbook: str) -> None:
        """A playbook a delta just made holds every count gathered so far."""
        self.absorbed.setdefault(playbook, len(self.batches))

    def counts(self) -> tuple[ItemCount, ...]:
        return summed_counts(c for batch in self.batches for c in batch)


def run_round(
    request: ContextRequest,
    jobs: JobClient,
    *,
    reflection: Any = None,
    log: Log = _stderr,
    models: Models | None = None,
) -> ContextResult:
    """`reflection` replaces the reflection model (tests); `models` builds it, reports what it
    used (design note 100) and asks the job API to admit its calls (design note 103)."""
    built = models if models is not None else Models()
    ledger = CostLedger()
    train = list(request.train)
    paired = PairedLedger(
        CostAcceptance(request.tie_saving, ledger, train, candidate_key)
        if request.tie_saving is not None
        else StrictImprovementAcceptance(),
        train,
        request.active,
    )
    reflect = reflection or built.reflection(request.reflection, text_model)
    proposals = Proposals(request, reflect, paired, log)
    adapter = EpisodeAdapter(request.active, jobs, log, ledger, proposals, request.parallel)
    seed = seed_candidate(request)
    stopper = ReservingStopper(request.budget, request.minibatch, len(request.validation))
    sampler = exposure_sampler(train, request.minibatch, request.seed)
    stopped: RoundStop | None = None
    try:
        result = optimize(
            seed_candidate=seed,
            trainset=train,
            valset=list(request.validation),
            adapter=adapter,  # type: ignore[arg-type]
            # Design note 107 §7: the adapter owns proposals and calls the reflection model
            # itself, with the config's template for a module, as GEPA's default did.
            reflection_lm=None,
            candidate_selection_strategy=request.selection,
            # GEPA's own sampler takes the minibatch's size; the exposure sampler its own.
            batch_sampler=sampler,
            reflection_minibatch_size=request.minibatch if sampler == "epoch_shuffled" else None,
            module_selector="round_robin",
            # Design note 082: instance and objective fronts, as `optimize_anything` keeps.
            frontier_type="hybrid",
            use_merge=False,
            # Design note 102: no paid iteration is skipped, the whole iteration is reserved,
            # and an equal child is kept when it is cheaper by the config's margin.
            skip_perfect_score=False,
            stop_callbacks=[stopper],
            acceptance_criterion=paired,
            run_dir=request.run_dir,
            seed=request.seed,
            raise_on_exception=False,
            display_progress_bar=False,
        )
        iterations = stopper.finished
    except RoundStopped as stop:  # control's 409, or the gateway's budget (note 103)
        stopped = STOPS[stop.refused.cause]
        log(f"round stopped: {stop.refused.text}")
        found = recovered(request.run_dir)
        if found is None:
            return _seed_only(request, adapter, built, paired, stopped)
        result, iterations = found
    return _context_result(request, result, adapter, built, ledger, paired, iterations, stopped)


def _seed_only(
    request: ContextRequest,
    adapter: EpisodeAdapter,
    built: Models,
    paired: PairedLedger,
    stopped: RoundStop,
) -> ContextResult:
    """A round stopped before GEPA saved any state: the active context alone."""
    return ContextResult(
        candidates=(proposed_context(seed_candidate(request), ()),),
        best=0,
        episodes=adapter.episodes,
        usage=built.usage(),
        stopped=stopped,
        counts=paired.counts(),
    )


def _context_result(
    request: ContextRequest,
    result: GEPAResult[Any, Any],
    adapter: EpisodeAdapter,
    built: Models,
    ledger: CostLedger,
    paired: PairedLedger,
    iterations: int,
    stopped: RoundStop | None,
) -> ContextResult:
    parents = [tuple(p for p in found if p is not None) for found in result.parents]
    validation = list(request.validation)
    best = best_by_cost(
        result.val_aggregate_scores,
        [ledger.of(candidate_key(c), validation) for c in result.candidates],
    )
    candidates = tuple(
        proposed_context(candidate, parents[index], result.val_aggregate_scores[index])
        for index, candidate in enumerate(result.candidates)
    )
    return ContextResult(
        candidates=candidates,
        best=best,
        episodes=adapter.episodes,
        usage=built.usage(),
        iterations=iterations,
        stopped=stopped,
        counts=paired.counts(),
    )
