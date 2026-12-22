"""The paired ledger's pure part (design note 107 §4, B107.11). Pure.

GEPA plays a child and its parent on the same train minibatch with the same seed, and
acceptance reads both. Each task becomes a paired outcome: who passed, and which playbook items
and exemplars each episode was delivered. The counts they give accumulate over the round; a
playbook absorbs the counts gathered since its lineage last did, at its next delta, so no count
lands twice on one lineage.
"""

from collections.abc import Iterable, Sequence

from habitat_core.learning import JobResult
from habitat_core.playbook import ItemCount, PairedOutcome


def _delivered(result: JobResult) -> tuple[str, ...]:
    summary = result.archive.summary
    return summary.context_items if summary is not None else ()


def paired_outcomes(
    tasks: Sequence[str],
    parent: Sequence[JobResult | None],
    child: Sequence[JobResult | None],
) -> tuple[PairedOutcome, ...]:
    """The tasks both sides played, as paired outcomes. A task either side was refused (an
    invalid candidate, scored 0 without an episode) is not a paired replay and is left out."""
    return tuple(
        PairedOutcome(
            task=task,
            parent_passed=before.outcome == "pass",
            child_passed=after.outcome == "pass",
            parent_delivered=_delivered(before),
            child_delivered=_delivered(after),
        )
        for task, before, after in zip(tasks, parent, child, strict=True)
        if before is not None and after is not None
    )


def summed_counts(counts: Iterable[ItemCount]) -> tuple[ItemCount, ...]:
    """Counts summed per item version, in id then version order."""
    totals: dict[tuple[str, str], tuple[int, int]] = {}
    for count in counts:
        helpful, harmful = totals.get((count.item, count.version), (0, 0))
        totals[(count.item, count.version)] = (helpful + count.helpful, harmful + count.harmful)
    return tuple(
        ItemCount(item=item, version=version, helpful=helpful, harmful=harmful)
        for (item, version), (helpful, harmful) in sorted(totals.items())
    )


def pending_counts(batches: Sequence[Sequence[ItemCount]], absorbed: int) -> tuple[ItemCount, ...]:
    """The counts of every decision after the first `absorbed`, which a playbook has not taken
    in yet."""
    return tuple(count for batch in batches[absorbed:] for count in batch)
