"""The judges' agreement with people, as lines for a person to read (design note 081). Pure."""

from habitat_core.judging import Agreement, CalibrationReport, CalibrationRow


def agreement(found: Agreement) -> str:
    shown = "none" if found.agreement is None else f"{found.agreement:.2f}"
    return f"{found.labels} labels, agreement {shown}"


def row_line(row: CalibrationRow, report: CalibrationReport) -> str:
    floor = f"{report.min_labels} real labels at {report.min_agreement:.2f}"
    return (
        f"{row.rubric:<11} real {agreement(row.real)}; simulated {agreement(row.simulated)}; "
        f"floor ({floor}) {'met' if row.floor_met else 'not met'}"
    )


def report_lines(report: CalibrationReport) -> tuple[str, ...]:
    """`habitat judges calibration`: one row per rubric, real and simulated apart (B081.7)."""
    return (
        *(row_line(row, report) for row in report.rows),
        f"simulated person against real people: {agreement(report.simulated_with_real)}",
    )


def round_lines(report: CalibrationReport) -> tuple[str, ...]:
    """What every learning round prints about its judges (B082.12)."""
    return tuple(
        f"{row.rubric} judge: real {agreement(row.real)}; simulated {agreement(row.simulated)}"
        for row in report.rows
    )
