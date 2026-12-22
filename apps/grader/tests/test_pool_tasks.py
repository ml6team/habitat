"""B104.7, the grader's side: an episode on a pool task is graded by the task's id alone, as
a catalogue task's is (design note 104). Needs the τ clone."""

from pathlib import Path

import pytest

from habitat_grader.shell.context import GraderContext, load_context
from habitat_grader.shell.replay import RefusedError, grade, scripted_record

pytestmark = pytest.mark.tau

ROOT = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"


@pytest.fixture(scope="module")
def context(tau_data_dir: Path) -> GraderContext:
    found = load_context(ROOT)
    assert isinstance(found, GraderContext), found
    return found


def full_task(context: GraderContext) -> str:
    """A task of telecom's `full` set outside the catalogue, with gold calls."""
    from habitat_pack_tau import load

    catalogue = {t.id for t in context.departments["telecom"].environment.catalogue()}
    return next(
        task.id
        for task in load.task_set("telecom", "full")
        if task.id not in catalogue and load.gold_calls(task)
    )


def test_b104_7_the_grader_grades_an_episode_on_a_full_task(context: GraderContext) -> None:
    telecom = context.departments["telecom"]
    task_id = full_task(context)
    gold = telecom.suite.gold(task_id)
    record = scripted_record(telecom.environment, "telecom", task_id, gold)
    report = grade(context, record)
    # Graded, not refused or alarmed: the replay and gold reach the recorded final state.
    assert report.outcome in ("pass", "fail")
    assert report.verdict is not None
    assert report.replayed == record.final
    assert report.gold == record.final


def test_b104_7_a_task_in_none_of_the_sets_is_still_refused(context: GraderContext) -> None:
    telecom = context.departments["telecom"]
    record = scripted_record(telecom.environment, "telecom", full_task(context), ())
    unknown = record.model_copy(
        update={"task": record.task.model_copy(update={"id": "[mms_issue]no_such_task"})}
    )
    with pytest.raises(RefusedError, match="no_such_task"):
        grade(context, unknown)
