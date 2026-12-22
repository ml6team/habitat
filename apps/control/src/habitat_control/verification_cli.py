"""`habitat verification map RUN` (design note 145 §3): a recorded run's verification map,
stored as the run's `verification-map` report in JSON and Markdown. Design note 150 §8: the
run's log, its archives and the report are the store's that `HABITAT_STORE` names; on the file
store the report is `verification-map.json` and `.md` beside the run's log, as before.

Registered on the main command line by `habitat_control.cli`.
"""

from pathlib import Path
from typing import Annotated

import typer
from habitat_core.verification import RECOMMENDATION_WORDS

from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import run_at
from habitat_control.shell.verification import VerificationError, stored_run_map, write_report

verification_app = typer.Typer(
    help="Where a check is needed, measured from a run's graded episodes (note 145).",
    no_args_is_help=True,
)


@verification_app.command("map")
def verification_map_command(
    run: Annotated[
        Path,
        typer.Argument(
            help="A run: its directory in the data directory (the store's address of it)."
        ),
    ],
    workspace: Annotated[Path, typer.Option(help="Workspace directory.")] = Path(
        "examples/commerce-demo"
    ),
) -> None:
    """Draw the run's map under the workspace's verification.yaml, at the gate's confidence,
    and store it as the run's report."""
    from habitat_control.cli import _workspace_or_exit  # pyright: ignore[reportPrivateUsage]

    loaded = _workspace_or_exit(workspace)
    constitution = workspace.resolve() / loaded.habitat.constitution
    try:
        stores, name = run_at(run.resolve())
        found = stored_run_map(stores, name, constitution)
        write_report(stores.reports, name, found)
    except (VerificationError, StoreError) as error:
        typer.echo(f"refusing: {error}", err=True)
        raise typer.Exit(code=2) from error
    typer.echo(f"{found.run}: {found.episodes} graded episodes, {len(found.rows)} rows")
    for row in found.rows:
        decision = row.title or row.tool or row.kind
        typer.echo(
            f"  {row.department}: {decision}: {RECOMMENDATION_WORDS[row.recommendation]} "
            f"({row.failures} of {row.decisions} failed)"
        )
    typer.echo(f"stored {name}'s verification map, in JSON and Markdown")
