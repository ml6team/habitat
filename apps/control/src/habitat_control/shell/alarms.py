"""The key canary's uses as alarms for a person (design note 078).

Control asks the grader, which reads the gateway's access log inside its zone, for the
canary's uses, and records one on-the-loop request on the alarms route per use the
workspace's run has not raised yet. Only a real person answers one. The orchestrator sweeps
every few seconds when the stack names a grader.
"""

import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from habitat_core.alarms import CanaryUse, alarm_requests
from habitat_core.events import Actor, Envelope, RequestAcknowledged, RunStarted
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from pydantic import BaseModel, ConfigDict

from habitat_control.core.episode import run_started
from habitat_control.ports import EventStore
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import run_log, stores_at

SYSTEM = Actor(kind="system", id="control")
SWEEP_EVERY = 10.0


class _Uses(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    uses: tuple[CanaryUse, ...]


class WorkspaceRun:
    """The workspace's own run (or another), where requests live, and how to start it: a
    sweep starts it only when it has an alarm to record. Its log is the store's that
    `HABITAT_STORE` names at `data_dir` (design note 150 §8)."""

    def __init__(self, data_dir: Path, root: Path, *, profile: str, run: str | None = None):
        workspace = load_workspace(root)
        if not isinstance(workspace, Workspace):
            raise StoreError("; ".join(p.render() for p in workspace))
        run_id = run or workspace.habitat.name
        self.run = run_id
        self.store: EventStore = run_log(stores_at(data_dir), run_id)
        self.started: RunStarted = run_started(workspace, run_id, profile, 0)


def workspace_store(
    data_dir: Path, root: Path, *, profile: str, run: str | None = None
) -> EventStore:
    """The workspace's own run (or `run`), started if it is new."""
    found = WorkspaceRun(data_dir, root, profile=profile, run=run)
    if not found.store.read():
        found.store.append(found.started, SYSTEM, datetime.now(UTC))
    return found.store


def grader_uses(client: httpx.Client, grader_url: str) -> tuple[CanaryUse, ...]:
    """The canary's uses the grader found; none when it has no trace store."""
    response = client.get(f"{grader_url.rstrip('/')}/alarms/canary")
    if response.status_code == 503:
        return ()
    response.raise_for_status()
    return _Uses.model_validate(response.json()).uses


def sweep(
    store: EventStore,
    client: httpx.Client,
    grader_url: str,
    *,
    at: datetime,
    started: RunStarted | None = None,
) -> tuple[Envelope, ...]:
    """Record a request for every use the run has not raised yet (idempotent). A new run is
    started with `started`, and only when there is an alarm to record."""
    log = store.read()
    requests = alarm_requests(log, grader_uses(client, grader_url))
    if requests and not log and started is not None:
        store.append(started, SYSTEM, at)
    return tuple(store.append(request, SYSTEM, at) for request in requests)


def acknowledge(
    store: EventStore, request: int, person: Actor, note: str, *, at: datetime
) -> Envelope:
    """A person looked into an alarm. The store refuses an answer the request does not allow
    (note 060), such as a simulated person's."""
    return store.append(
        RequestAcknowledged(request=request, verdict="acknowledged", note=note), person, at
    )


def start_sweeps(
    sweep_once: Callable[[], None], stopping: threading.Event, every: float = SWEEP_EVERY
) -> threading.Thread:
    """Sweep in the background until `stopping` is set; a failed sweep is retried later."""

    def loop() -> None:
        while not stopping.is_set():
            try:
                sweep_once()
            except (httpx.HTTPError, StoreError, ValueError) as error:
                print(f"alarm sweep failed: {type(error).__name__}: {error}", flush=True)
            stopping.wait(every)

    thread = threading.Thread(target=loop, name="alarm-sweeps", daemon=True)
    thread.start()
    return thread
