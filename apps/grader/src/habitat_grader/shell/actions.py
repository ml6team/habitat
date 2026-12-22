"""The judge of one proposed action for the replay screen (design note 141 §2).

The screen asks the start and a candidate again for one decision on a recorded prefix; the
grader, which alone holds a task's expected actions, classes each proposed action against
them. Sealed tasks are never judged: an answer would leak what their gold does.
"""

from habitat_core.screen import ActionJudgeRequest, Judged, action_class
from habitat_core.splits import split_of

from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.replay import RefusedError, serves, write_tools


class SealedTaskError(Exception):
    """A sealed task, which reports only through the gate."""


def judge_action(context: GraderContext, request: ActionJudgeRequest) -> Judged:
    """B141.6: the class of `request.action` against its task's expected actions: a write
    matching one (list order ignored) or none, a transfer to a person the expected actions
    do or do not make, a read, a reply, or none; at a misroute (B143.7), a hand-over to one of
    the request's `owners` or to anyone else. Design note 144 §4a: with the request's `due`
    (the point's due write), a reply naming every identifying value of one of its expected
    calls is `expected_proposal`; with `made` (the conversation's calls before the decision),
    a read is `new_read` or `repeated_read`. The department's write tools tell a read from a
    write. Unknown department or task: `RefusedError`; a sealed task: `SealedTaskError`."""
    department = context.departments.get(request.department)
    if department is None or not serves(department.environment, request.task_id):
        raise RefusedError(f"unknown department or task: {request.department}/{request.task_id}")
    lock = context.split_lock
    if lock is not None and split_of(lock, request.department, request.task_id) == "test":
        raise SealedTaskError("sealed tasks report only through the gate")
    judged = action_class(
        request.action,
        department.suite.gold(request.task_id),
        writes=write_tools(department.environment, request.task_id),
        transfers=frozenset(context.reward.handoff_tools),
        # Design note 143 (B143.7): at a misroute, a hand-over is judged against its owners.
        owners=frozenset(request.owners),
        due=request.due,
        made=request.made,
    )
    return Judged(judged=judged)
