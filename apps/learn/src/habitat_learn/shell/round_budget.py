# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportUnknownArgumentType=false, reportMissingTypeStubs=false
"""What both rounds share at GEPA's seams (design note 102): the reserving stopper, the costs
acceptance reads, the acceptance criterion itself, and the result a stopped round returns.

GEPA saves its state at the start of every iteration. A round refused mid-iteration rebuilds
its result from that saved state, so the interrupted iteration's candidate is never in it.

Design note 109 §7: a round that searches code wraps acceptance once more. A bundle child that
the round's criterion accepts is played, with its parent, on a second train minibatch of the
same size, disjoint from the first and from its cluster's tasks, and admitted only when it holds
there; the stopper then reserves four minibatches per iteration.
"""

import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from gepa.core.result import GEPAResult
from gepa.core.state import GEPAState
from habitat_core.environment import variant_id
from habitat_core.learning import JobResult, LearnTask
from habitat_core.workshop import admits, second_minibatch

from habitat_learn.core.acceptance import EpisodeCost, accepts
from habitat_learn.core.allowance import MINIBATCHES, iteration_fits
from habitat_learn.core.bundles import Admission, batch_costs

STATE_FILE = "gepa_state.bin"


def task_key(task: LearnTask) -> str:
    variant = variant_id(task.variant) if task.variant is not None else "base"
    return f"{task.split}/{task.department}/{task.task_id}/{variant}"


def episode_cost(score: float, result: JobResult | None) -> EpisodeCost:
    """What an evaluation cost: the agent's priced spend and tokens, or unmeasured."""
    if result is None:
        return EpisodeCost(score=score, measured=False)
    return EpisodeCost(score=score, usd=result.archive.cost_usd, tokens=result.tokens)


@dataclass
class CostLedger:
    """Every evaluation's cost, by candidate and task: the latest one counts."""

    costs: dict[tuple[str, str], EpisodeCost] = field(
        default_factory=dict[tuple[str, str], EpisodeCost]
    )

    def record(self, candidate: str, task: LearnTask, cost: EpisodeCost) -> None:
        self.costs[(candidate, task_key(task))] = cost

    def of(self, candidate: str, tasks: Sequence[LearnTask]) -> tuple[EpisodeCost, ...]:
        """The candidate's costs on these tasks; unmeasured where none was recorded."""
        return tuple(
            self.costs.get((candidate, task_key(t)), EpisodeCost(score=0.0, measured=False))
            for t in tasks
        )


@dataclass
class ReservingStopper:
    """GEPA's stopper (B102.8): stop before an iteration whose worst case does not fit."""

    allowance: int
    minibatch: int
    validation: int
    # Design note 109 §7: four when a bundle child plays a second minibatch with its parent.
    minibatches: int = MINIBATCHES
    finished: int = 0

    def __call__(self, gepa_state: Any) -> bool:
        self.finished = int(gepa_state.i) + 1
        return not iteration_fits(
            int(gepa_state.total_num_evals),
            self.minibatch,
            self.validation,
            self.allowance,
            self.minibatches,
        )


@dataclass
class CostAcceptance:
    """GEPA's acceptance criterion (B102.9): `accepts` over the minibatch's scores, as GEPA
    reports them, and the costs the round recorded for both candidates."""

    tie_saving: float
    ledger: CostLedger
    trainset: Sequence[LearnTask]
    key: Callable[[dict[str, str]], str]

    def should_accept(self, proposal: Any, state: Any) -> bool:
        tasks = [self.trainset[int(i)] for i in proposal.subsample_indices or ()]
        parent = state.program_candidates[proposal.parent_program_ids[0]]
        before = self.ledger.of(self.key(parent), tasks)
        after = self.ledger.of(self.key(proposal.candidate), tasks)
        scored_before = tuple(
            c.model_copy(update={"score": s})
            for c, s in zip(before, proposal.subsample_scores_before or (), strict=True)
        )
        scored_after = tuple(
            c.model_copy(update={"score": s})
            for c, s in zip(after, proposal.subsample_scores_after or (), strict=True)
        )
        return accepts(scored_before, scored_after, self.tie_saving)


@dataclass
class SecondMinibatch:
    """B109.7: GEPA's acceptance criterion for a round that searches code. A child whose
    `component` equals its parent's is decided by `criterion` alone, as before. A child with a
    new bundle that `criterion` accepts is played, with its parent, on a second train minibatch
    of the first's size, disjoint from it and from the tasks of the cluster the child cites
    (`excluded`), drawn with the round's seed; it is admitted only when `admits` holds there.
    Its episodes count on GEPA's state, so the reserving stopper sees them. With no train task
    left to draw, nothing shows the child holds out of its minibatch, and it is not admitted."""

    criterion: Any
    evaluate: Callable[[dict[str, str], LearnTask], float]
    trainset: Sequence[LearnTask]
    ledger: CostLedger
    key: Callable[[dict[str, str]], str]
    tie_saving: float | None
    seed: int
    excluded: Callable[[str, str], Sequence[str]]
    decided: Callable[[str, Admission], None]
    component: str = "bundle"

    def should_accept(self, proposal: Any, state: Any) -> bool:
        if not self.criterion.should_accept(proposal, state):
            return False
        parent: dict[str, str] = state.program_candidates[proposal.parent_program_ids[0]]
        child: dict[str, str] = proposal.candidate
        before, after = parent.get(self.component, ""), child.get(self.component, "")
        if before == after:
            return True
        keys = [task_key(t) for t in self.trainset]
        first = [keys[int(i)] for i in proposal.subsample_indices or ()]
        cluster = set(self.excluded(after, before))
        excluded = [
            k for k, t in zip(keys, self.trainset, strict=True)
            if f"{t.department}/{t.task_id}" in cluster
        ]  # fmt: skip
        second = second_minibatch(keys, first, excluded, len(first), self.seed)
        tasks = [self.trainset[keys.index(k)] for k in second]
        parent_scores = tuple(self.evaluate(parent, t) for t in tasks)
        child_scores = tuple(self.evaluate(child, t) for t in tasks)
        state.increment_evals(2 * len(tasks))
        costs = batch_costs(
            self.ledger.of(self.key(parent), tasks), self.ledger.of(self.key(child), tasks)
        )
        admitted = bool(tasks) and admits(parent_scores, child_scores, *costs, self.tie_saving)
        self.decided(
            after,
            Admission(
                first=tuple(first),
                second=second,
                excluded=tuple(excluded),
                parent=parent_scores,
                child=child_scores,
                admitted=admitted,
            ),
        )
        return admitted


def saved_lineage(run_dir: str | None, component: str) -> dict[str, str]:
    """A resumed round's lineage of `component` from the state GEPA saved: each candidate's
    text, by the text of the parent it came from, where they differ."""
    if run_dir is None or not os.path.isfile(os.path.join(run_dir, STATE_FILE)):
        return {}
    state = GEPAState.load(run_dir)
    found: dict[str, str] = {}
    candidates: list[dict[str, str]] = list(state.program_candidates)
    for index, candidate in enumerate(candidates):
        parents = [p for p in state.parent_program_for_candidate[index] if p is not None]
        if not parents:
            continue
        child, parent = candidate.get(component), candidates[parents[0]].get(component)
        if child is not None and parent is not None and child != parent:
            found.setdefault(child, parent)
    return found


def recovered(
    run_dir: str | None, str_candidate_key: str | None = None
) -> tuple[GEPAResult[Any, Any], int] | None:
    """The result GEPA saved at the start of the interrupted iteration, and the iterations
    finished before it; none when the round keeps no state on disk."""
    if run_dir is None or not os.path.isfile(os.path.join(run_dir, STATE_FILE)):
        return None
    state = GEPAState.load(run_dir)
    return GEPAResult.from_state(state, run_dir, None, str_candidate_key), int(state.i) + 1
