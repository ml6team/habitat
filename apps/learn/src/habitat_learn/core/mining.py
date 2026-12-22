"""Weakness mining in the harness round (design note 109 §2, §3). Pure.

Each failed train episode the round ran becomes a `Failure` through core's `failure_from`, the
same mapping control uses, so the learner's clusters are control's: the grade's failed checks
in order, the record's termination and transcript, the diff's paths, the department's write
tools, and whether the agent handed off. Clusters and their surfaces are core's (`clusters`,
`route`). Validation episodes never reach a cluster (B023.11).
"""

from collections.abc import Iterable

from habitat_core.learning import JobResult, RoutedCluster
from habitat_core.weakness import Failure, clusters, failure_from, route


def failed_checks(result: JobResult) -> tuple[str, ...]:
    """The grade's failed check names, in the verdict's order."""
    verdict = result.archive.grade.verdict
    return tuple(c.name for c in (verdict.checks if verdict else ()) if not c.passed)


def failure_of(result: JobResult, writes: frozenset[str]) -> Failure:
    """One episode as weakness mining reads it; `writes` names the department's write tools."""
    record = result.archive.record
    return failure_from(
        episode=result.episode_id,
        split=result.split,
        department=record.task.department,
        task=record.task.id,
        transcript=record.transcript,
        termination=record.termination,
        failed=failed_checks(result),
        diff_paths=[c.path for c in result.archive.grade.diff],
        writes=writes,
        handed_off=result.handed_off,
    )


def is_failure(result: JobResult) -> bool:
    """A train episode the grader failed; selection episodes are never mined."""
    return result.split == "train" and result.outcome == "fail"


def routed_clusters(
    results: Iterable[JobResult], writes: frozenset[str]
) -> tuple[RoutedCluster, ...]:
    """B109.8, B109.9: every cluster of the round's failed train episodes, with its surface. An
    episode the round saw twice (a result served again) counts once."""
    seen: dict[str, JobResult] = {}
    for result in results:
        if is_failure(result):
            seen.setdefault(result.episode_id, result)
    found = clusters(failure_of(r, writes) for r in seen.values())
    return tuple(RoutedCluster(cluster=c, surface=route(c)) for c in found)
