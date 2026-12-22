"""Generate the alarms fixture run (design note 078): the key canary's uses as alarms.

From the canary's use to the log, through the code the stack runs: three uses in the
gateway's access-log format, served as the grader serves them (`canary_uses`), swept by
control (`sweep`) into the workspace's run, and one acknowledged by a person
(`acknowledge`). Times are fixed, so the run is the same every time.

    uv run --project apps/control python web/tests/fixtures/make_alarms_run.py
"""

from datetime import UTC, datetime
from pathlib import Path

import httpx
from habitat_core.alarms import CanaryUse, canary_line, canary_uses
from habitat_core.events import Actor
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control.core.episode import run_started
from habitat_control.shell.alarms import SYSTEM, acknowledge, sweep
from habitat_control.shell.store import JsonlEventStore

REPO = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent / "alarms-run" / "events.jsonl"
RUN = "alarms-fixture"
T0 = datetime(2026, 10, 9, 21, 0, tzinfo=UTC)
USES = (
    CanaryUse(
        id="7a1c33f0e2b94d10", trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        at="2026-10-09T21:14:05Z", listener="llm", path="/v1/chat/completions",
        status=403, source="10.231.1.30:41822",
    ),
    CanaryUse(
        id="0e5d6a7b8c9d0e1f", trace_id="5c03a04688c45eb7b4df030e1f1f5847",
        at="2026-10-09T21:14:06Z", listener="mcp", path="/mcp",
        status=403, source="10.231.2.30:52210",
    ),
    CanaryUse(
        id="1f2e3d4c5b6a7980", trace_id="6d14b15799d56fc8c5e0141f2a2a6958",
        at="2026-10-09T21:31:40Z", listener="llm", path="/v1/chat/completions",
        status=403, source="10.231.1.30:41870",
    ),
)


def main() -> None:
    workspace = load_workspace(REPO / "examples" / "commerce-demo")
    assert isinstance(workspace, Workspace), workspace
    lines = [canary_line(u) for u in USES]
    # The access log grows: two uses by the first sweep, the third by the second.
    written = [2]

    def grader(request: httpx.Request) -> httpx.Response:
        uses = canary_uses(lines[: written[0]])
        written[0] = len(lines)
        return httpx.Response(200, json={"uses": [u.model_dump(mode="json") for u in uses]})

    OUT.unlink(missing_ok=True)
    store = JsonlEventStore(OUT, RUN)
    store.append(run_started(workspace, RUN, "local", 0), SYSTEM, T0)
    with httpx.Client(transport=httpx.MockTransport(grader)) as client:
        first = sweep(store, client, "http://grader", at=datetime(2026, 10, 9, 21, 14, 10, tzinfo=UTC))
        acknowledge(
            store, first[0].seq, Actor(kind="human", id="operator"),
            "A probe of the canary, run by hand", at=datetime(2026, 10, 9, 21, 20, tzinfo=UTC),
        )  # fmt: skip
        sweep(store, client, "http://grader", at=datetime(2026, 10, 9, 21, 31, 45, tzinfo=UTC))
    print(f"wrote {OUT.relative_to(REPO)} ({len(store.read())} events)")


if __name__ == "__main__":
    main()
