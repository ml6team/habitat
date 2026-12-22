# pyright: reportMissingTypeStubs=false, reportUnknownMemberType=false
# pyright: reportUnknownVariableType=false, reportUnknownArgumentType=false
"""The three arms, each searching one task within its budget (design note 027).

All arms share the operators (the designer's write and revise) and the evaluation (the
grader's solvability check, then K rollouts of the frozen agent). They differ only in how
they choose what to try next.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import treequest as tq
from habitat_core.environment import EnvVariant, in_band, variant_id

from habitat_envsearch.core.search import Budget, Node, Operator, Rollouts, bandit_pick, node
from habitat_envsearch.shell.ports import Designer, Evaluator, TaskView

Progress = Callable[[str], None]


@dataclass
class TaskSearch:
    """One arm's work on one task: nodes in the order they were made, and the budget."""

    task: TaskView
    arm: str
    budget: Budget
    k: int
    evaluator: Evaluator
    nodes: list[Node] = field(default_factory=list[Node])
    progress: Progress = lambda _: None

    def _known(self, variant: EnvVariant) -> Node | None:
        found = variant_id(variant)
        return next((n for n in self.nodes if n.id == found and n.verdict is not None), None)

    def evaluate(self, variant: EnvVariant, parent: Node | None, operator: Operator) -> Node:
        """Check first, then K rollouts if solvable and affordable. A variant already
        evaluated in this search is not run again."""
        made = node(variant, parent, operator, len(self.nodes))
        known = self._known(variant)
        if known is not None:
            made = made.model_copy(update={"verdict": known.verdict, "rollouts": known.rollouts})
            self.nodes.append(made)
            return made
        verdict = self.evaluator.check(variant, self.arm)
        made = made.model_copy(update={"verdict": verdict})
        if verdict.solvable and self.budget.can_roll(self.k):
            rolled = self.evaluator.rollouts(self.task.task_id, variant, self.k, self.arm)
            made = made.model_copy(update={"rollouts": rolled})
            self.budget = self.budget.rolled(self.k)
        self.nodes.append(made)
        self.progress(
            f"{self.arm} {self.task.task_id}: {operator} {made.id[7:19]} "
            f"solvable={verdict.solvable} passes={made.rollouts.passes}/{made.rollouts.gradable}"
        )
        return made

    def design(self, made: EnvVariant | str) -> EnvVariant | None:
        """Count one designer call, whether or not it yielded a variant (B027.11)."""
        self.budget = self.budget.designed()
        if isinstance(made, str):
            self.progress(f"{self.arm} {self.task.task_id}: no variant ({made[:120]})")
            return None
        return made

    def can_continue(self) -> bool:
        return self.budget.can_design() and self.budget.can_roll(self.k)


def run_designer(search: TaskSearch, designer: Designer, band: tuple[float, float]) -> None:
    """EnvHarness's loop: write, evaluate, decide; accept ends it, refine revises, reject
    writes anew. Accept counts only inside the band."""
    current: Node | None = None
    while search.can_continue():
        task = search.task
        if current is None:
            made = search.design(designer.write(task, None))
            parent = None
            operator: Operator = "write"
        else:
            made = search.design(designer.revise(task, current))
            parent, operator = current, "revise"
        if made is None:
            continue
        evaluated = search.evaluate(made, parent, operator)
        usable = evaluated.scored.usable
        if not usable:
            current = None
            continue
        if not search.budget.can_design():
            break
        search.budget = search.budget.designed()
        decision = designer.decide(task, evaluated)
        banded = in_band(evaluated.rollouts.passes, evaluated.rollouts.gradable, band)
        if decision == "accept" and banded:
            break
        current = None if decision == "reject" else evaluated


def run_abmcts(search: TaskSearch, designer: Designer, seed: int) -> None:
    """TreeQuest's AB-MCTS-A with a Beta posterior; the actions are the operators."""
    np.random.seed(seed)  # TreeQuest samples from NumPy's global generator
    algorithm = tq.ABMCTSA(dist_type="beta")
    state = algorithm.init_tree()
    task = search.task
    while search.can_continue():
        state, trials = algorithm.ask_batch(state, 1, ["write", "revise"])
        trial = trials[0]
        parent: Node | None = trial.parent_state
        operator: Operator = "revise" if trial.action == "revise" and parent else "write"
        if operator == "revise" and parent is not None:
            made = search.design(designer.revise(task, parent))
        else:
            made = search.design(designer.write(task, parent))
        if made is None:
            continue  # never told: TreeQuest adds no node, no rollout was spent
        evaluated = search.evaluate(made, parent, operator)
        state = algorithm.tell(state, trial.trial_id, (evaluated, evaluated.score))


def run_bandit(search: TaskSearch, pool: list[Node], seed: int) -> None:
    """SFL's learnability bandit over existing variants: no designer call (B027.10)."""
    rng = random.Random(seed)
    # Fresh evidence: the other arms' rollouts are not the bandit's to reuse; their
    # solvability verdicts are (checks are not budgeted).
    candidates = {
        n.id: n.model_copy(update={"parent": None, "depth": 1, "rollouts": Rollouts()})
        for n in pool
    }
    pulls: dict[str, int] = {}
    while search.budget.can_roll(search.k):
        chosen = bandit_pick(list(candidates.values()), rng)
        if chosen is None:
            break
        if chosen.verdict is None:
            verdict = search.evaluator.check(chosen.variant, search.arm)
            chosen = chosen.model_copy(update={"verdict": verdict})
            candidates[chosen.id] = chosen
            if not verdict.solvable:
                continue
        start = pulls.get(chosen.id, 0) * search.k
        rolled = search.evaluator.rollouts(
            search.task.task_id, chosen.variant, search.k, search.arm, start
        )
        pulls[chosen.id] = pulls.get(chosen.id, 0) + 1
        search.budget = search.budget.rolled(search.k)
        merged = chosen.rollouts.model_copy(
            update={"digests": (*chosen.rollouts.digests, *rolled.digests)}
        )
        candidates[chosen.id] = chosen.model_copy(update={"rollouts": merged})
    pulled = [c for c in candidates.values() if c.id in pulls]
    search.nodes.extend(n.model_copy(update={"order": index}) for index, n in enumerate(pulled))
