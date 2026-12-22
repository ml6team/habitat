"""Generate the process-change fixture run (design note 146, B146.18).

The back office's sample run, then a change to its payment release: a second check at the
ledger office before the controller's step, on trial and then adopted. The two events are
appended through the log's own `append`, so the chain holds. Times are fixed, so the run is the
same every time.

    uv run --project apps/control python web/tests/fixtures/make_process_change_run.py
"""

from datetime import timedelta
from pathlib import Path

from habitat_core.events import Actor, ProcessChanged, ProcessStepRecord, append
from habitat_core.jsonl import Loaded, export_jsonl, load

REPO = Path(__file__).resolve().parents[3]
SOURCE = REPO / "fixtures" / "back-office" / "events.jsonl"
OUT = Path(__file__).resolve().parent / "process-change-run" / "events.jsonl"
ACTOR = Actor(kind="system", id="back-office-generator")
PROCESS = "payment_release"
STEPS = (
    ProcessStepRecord(agent="pell"),
    ProcessStepRecord(agent="mira"),
    ProcessStepRecord(person="controller"),
    ProcessStepRecord(agent="odo"),
)


def main() -> None:
    loaded = load(SOURCE.read_text(encoding="utf-8"))
    if not isinstance(loaded, Loaded):
        raise SystemExit(f"{SOURCE}: {loaded}")
    log = loaded.log
    last = log[-1]
    for minutes, status in ((1, "trial"), (2, "adopted")):
        log = append(
            log,
            run=last.run,
            at=last.at + timedelta(minutes=minutes),
            actor=ACTOR,
            payload=ProcessChanged(
                process=PROCESS,
                steps=STEPS,
                status=status,
                reason="a second check at the ledger office before the controller",
            ),
        )
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(export_jsonl(log), encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)}: {len(log)} events")


if __name__ == "__main__":
    main()
