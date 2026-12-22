"""Design note 135 (B135.2): a step's line carries both arms' panel statistics and its change."""

from habitat_core.lab_report import lab_report

from .lab_logs import finished_run


def test_a_paired_step_carries_the_candidate_and_the_incumbent() -> None:
    report = lab_report(finished_run())
    assert report is not None
    baseline, prompt, harness = report.steps[:3]
    assert baseline.layer == "baseline"
    assert baseline.candidate is not None
    assert baseline.candidate.rate == 0.4
    assert baseline.incumbent is None
    assert baseline.change.startswith("baseline on ")
    assert prompt.candidate is not None
    assert prompt.incumbent is not None
    assert (prompt.incumbent.rate, prompt.candidate.rate) == (0.4, 0.7)
    assert prompt.change
    assert harness.candidate is not None
    assert harness.incumbent is not None
    assert harness.candidate.rate < harness.incumbent.rate


def test_a_report_without_the_new_fields_reads_as_before() -> None:
    report = lab_report(finished_run())
    assert report is not None
    line = report.steps[0].model_copy(update={"candidate": None, "change": ""})
    dumped = line.model_dump(mode="json")
    assert "candidate" not in dumped
    assert "change" not in dumped
