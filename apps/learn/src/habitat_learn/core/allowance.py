"""A round never starts an iteration it cannot finish (design note 102). Pure.

GEPA checks its budget between iterations, and an iteration then spends the parent's
minibatch, the child's minibatch and, when the child is accepted, the child's whole
validation. A round therefore reserves that worst case before it starts one; control still
refuses any episode past the allowance, so this is what keeps a learner from being refused.

Design note 109 §7: a round that searches code admits a bundle child only after the child and
its parent play a second minibatch, so its iteration reserves four minibatches.
"""

# Minibatches an iteration may play: the parent's and the child's; with the second minibatch's
# admission (note 109 §7), the parent's and the child's again.
MINIBATCHES = 2
WITH_ADMISSION = 4


def iteration_worst_case(minibatch: int, validation: int, minibatches: int = MINIBATCHES) -> int:
    """Evaluations one iteration may spend: its minibatches and a full validation."""
    return minibatches * minibatch + validation


def iteration_fits(
    spent: int, minibatch: int, validation: int, allowance: int, minibatches: int = MINIBATCHES
) -> bool:
    """B102.8: whether an iteration's worst case fits what is left of the allowance."""
    return spent + iteration_worst_case(minibatch, validation, minibatches) <= allowance
