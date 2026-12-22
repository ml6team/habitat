"""The CLI twin of the loop card (design note 168, B168.18): every learning loop's card of an
experiment, read from the record alone, as `card_lines` words it."""

from habitat_core.record import experiment_runs

from habitat_control.core.workbench.declared import Declared
from habitat_control.core.workbench.experiments import Record, loop_rows
from habitat_control.core.workbench.loop_card import card_lines
from habitat_control.core.workbench.reading import read_run
from habitat_control.ports import Stores


def loop_card_lines(
    stores: Stores, experiment: str, loop: int | None = None
) -> tuple[str, ...] | None:
    """The cards' lines of the experiment's loops, oldest first (one loop with `loop`); none
    when the record holds no such experiment. Nothing is written."""
    runs = stores.runs
    logs = {name: tuple(found.read()) for name in runs.names() if (found := runs.log(name))}
    record = Record(
        rows=experiment_runs(logs),
        readings={name: read_run(name, log) for name, log in logs.items()},
    )
    if experiment not in record.names():
        return None
    rows = [row for row in loop_rows(experiment, record, Declared()) if loop in (None, row.loop)]
    return tuple(line for row in rows for line in (*card_lines(row), ""))
