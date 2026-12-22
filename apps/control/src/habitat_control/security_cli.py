# The command line's shared helpers live in `cli`, whose module registers these commands.
# pyright: reportPrivateUsage=false
"""`habitat alarms sweep|list|ack` and `habitat tools lock` (design notes 076 and 078).

Registered on the main command line by `habitat_control.cli`.
"""

import os
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import httpx
import typer
from habitat_core.alarms import open_alarms

from habitat_control.shell import services
from habitat_control.shell.alarms import WorkspaceRun, acknowledge, start_sweeps, sweep
from habitat_control.shell.contexts import operator
from habitat_control.shell.store import StoreError

alarms_app = typer.Typer(
    help="Alarms: the key canary's uses, as requests a person answers (note 078).",
    no_args_is_help=True,
)
tools_app = typer.Typer(
    help="Which tools each department's badge grants (note 076).", no_args_is_help=True
)

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
RunOption = Annotated[
    str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
]


def _profile() -> str:
    return os.environ.get("HABITAT_PROFILE", "local")


def _grader_url(data_dir: Path) -> str | None:
    registry = services.from_environment(os.environ) or services.read_registry(data_dir)
    found = registry.services.get("grader") if registry is not None else None
    return found.url if found is not None else None


@tools_app.command("lock")
def tools_lock(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Write constitution/tools.lock.json from the packs: the agent-side tools each department's
    badge grants. Review the diff and commit it; the gateway grants exactly these tools."""
    from habitat_control.cli import _grader, _workspace_or_exit

    _workspace_or_exit(workspace)
    raise typer.Exit(code=_grader(["tools", "lock", "--workspace", str(workspace.resolve())]))


@alarms_app.command("sweep")
def alarms_sweep(
    workspace: WorkspaceOption = Path("examples/commerce-demo"), run: RunOption = None
) -> None:
    """Record a request for every key canary use the grader found that the run has not raised."""
    from habitat_control.cli import _data_dir

    data = _data_dir()
    url = _grader_url(data)
    if url is None:
        typer.echo("no grader: run `make up` or `habitat up`", err=True)
        raise typer.Exit(code=2)
    found = WorkspaceRun(data, workspace.resolve(), profile=_profile(), run=run)
    store, run_name = found.store, found.run
    with httpx.Client(timeout=10) as client:
        raised = sweep(store, client, url, at=datetime.now(UTC), started=found.started)
    for envelope in raised:
        typer.echo(f"alarm {envelope.seq}: {getattr(envelope.payload, 'note', '')}")
    typer.echo(f"{len(raised)} new alarm{'s' if len(raised) != 1 else ''} in run {run_name}")


@alarms_app.command("list")
def alarms_list(
    workspace: WorkspaceOption = Path("examples/commerce-demo"), run: RunOption = None
) -> None:
    """The open alarms: requests on the alarms route no person has answered yet."""
    from habitat_control.cli import _data_dir

    found = WorkspaceRun(_data_dir(), workspace.resolve(), profile=_profile(), run=run)
    store, run_name = found.store, found.run
    alarms = open_alarms(store.read())
    for alarm in alarms:
        typer.echo(f"{alarm.seq}\t{alarm.at.isoformat(timespec='seconds')}\t{alarm.note}")
    typer.echo(f"{len(alarms)} open alarm{'s' if len(alarms) != 1 else ''} in run {run_name}")


@alarms_app.command("ack")
def alarms_ack(
    request: Annotated[int, typer.Argument(help="The alarm request's seq (habitat alarms list).")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
    note: Annotated[str, typer.Option(help="What you found.")] = "",
) -> None:
    """Record that you looked into an alarm (a real person only)."""
    from habitat_control.cli import _data_dir

    found = WorkspaceRun(_data_dir(), workspace.resolve(), profile=_profile(), run=run)
    store, run_name = found.store, found.run
    if request not in {a.seq for a in open_alarms(store.read())}:
        typer.echo(f"{request} is not an open alarm in run {run_name}", err=True)
        raise typer.Exit(code=2)
    try:
        acknowledge(store, request, operator(), note, at=datetime.now(UTC))
    except StoreError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"alarm {request} acknowledged")


def start_alarm_sweeps(workspace: Path, stopping: threading.Event) -> threading.Thread | None:
    """For the orchestrator: sweep the canary's uses into the workspace's run while it runs,
    when the stack names a grader (note 078)."""
    from habitat_control.cli import _data_dir

    data = _data_dir()
    url = _grader_url(data)
    if url is None:
        return None
    grader = url

    def once() -> None:
        found = WorkspaceRun(data, workspace.resolve(), profile=_profile())
        with httpx.Client(timeout=10) as client:
            sweep(found.store, client, grader, at=datetime.now(UTC), started=found.started)

    return start_sweeps(once, stopping)
