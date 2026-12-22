"""The CLI's evidence report (design note 169, B169.33): an experiment's report and its four
records' counts, read from the record alone. Nothing is written and nothing is played."""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from habitat_core.events import Log, MoveMade, VisitsReplayed
from habitat_core.record import experiment_runs

from habitat_control.core.evidence_report import (
    ModelCall,
    RunLog,
    evidence_lines,
    evidence_report,
    report_lines,
)
from habitat_control.ports import Stores


@runtime_checkable
class ModelCalls(Protocol):
    """A trace record that lists runs' model calls without their payloads (the database's)."""

    def model_calls(self, runs: Sequence[str]) -> tuple[ModelCall, ...]: ...


def _first(log: Log) -> datetime | None:
    return next((e.at for e in log), None)


def experiment_logs(
    logs: dict[str, Log], experiment: str
) -> tuple[list[RunLog], list[tuple[str, VisitsReplayed]]] | None:
    """The experiment's loops' logs in order, and the held-out replays of every experiment
    whose first loop began before it (the register's earlier uses); none when the record
    holds no loop of the experiment that recorded a move (no harness experiment)."""
    rows = [r for r in experiment_runs(logs) if r.part == "loop"]
    mine = sorted((r for r in rows if r.experiment == experiment), key=lambda r: r.position)
    # A harness experiment's loops record their moves; another experiment's report is its own.
    if not any(isinstance(e.payload, MoveMade) for r in mine for e in logs[r.run]):
        return None
    began = min(t for r in mine if (t := _first(logs[r.run])) is not None)
    others: dict[str, list[str]] = {}
    for r in rows:
        if r.experiment != experiment:
            others.setdefault(r.experiment, []).append(r.run)
    earlier = [
        (name, e.payload)
        for name, runs in others.items()
        if min((t for run in runs if (t := _first(logs[run])) is not None), default=began) < began
        for run in runs
        for e in logs[run]
        if isinstance(e.payload, VisitsReplayed)
    ]
    return [(r.run, tuple(logs[r.run])) for r in mine], earlier


def experiment_evidence_lines(
    stores: Stores, experiment: str, *, report: bool, evidence: bool
) -> tuple[str, ...] | None:
    """B169.33: the report (`report`) and the four records' counts (`evidence`) of the
    experiment, from the record alone; none when the record holds no such experiment."""
    runs = stores.runs
    logs = {name: tuple(found.read()) for name in runs.names() if (found := runs.log(name))}
    found = experiment_logs(logs, experiment)
    if found is None:
        return None
    mine, earlier = found
    lines: list[str] = []
    if report:
        calls: tuple[ModelCall, ...] | None = None
        if isinstance(stores.traces, ModelCalls) and stores.recorded:
            calls = stores.traces.model_calls([run for run, _ in mine])
        lines += report_lines(evidence_report(experiment, mine, calls, earlier))
    if evidence:
        lines += (
            ["", *evidence_lines(experiment, mine, earlier)]
            if lines
            else [*evidence_lines(experiment, mine, earlier)]
        )
    return tuple(lines)
