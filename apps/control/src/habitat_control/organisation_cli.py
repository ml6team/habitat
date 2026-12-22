# The command line's shared helpers live in `cli`, whose module registers these commands;
# they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat organisation seed|check|export|import` (design note 110)."""

from pathlib import Path
from typing import Annotated

import typer
import yaml
from habitat_core.bpmn import from_bpmn, to_bpmn
from habitat_core.organisation import Organisation, organisation_change_problems
from habitat_core.problems import Problem
from habitat_core.workspace import Workspace

from habitat_control.shell.organisation import (
    ORGANISATION_FILE,
    badges,
    organisation_path,
    read_organisation,
    tool_grants,
    workspace_organisation,
)

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
organisation_app = typer.Typer(
    help="The organisation map: roles, steps, controls and capacity (note 110).",
    no_args_is_help=True,
)


def _document(workspace: Path) -> tuple[Organisation, Workspace]:
    from habitat_control.cli import _workspace_or_exit

    loaded = _workspace_or_exit(workspace)
    found = workspace_organisation(workspace, loaded)
    if isinstance(found, tuple):
        for problem in found:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    return found, loaded


def _dump(document: Organisation) -> str:
    return yaml.safe_dump(document.model_dump(mode="json"), sort_keys=False, allow_unicode=True)


@organisation_app.command("seed")
def seed(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    write: Annotated[bool, typer.Option(help="Write constitution/organisation.yaml.")] = False,
) -> None:
    """Print the workspace's seed (today's desks), or write it once as a person's file."""
    from habitat_core.organisation import seed_organisation

    from habitat_control.cli import _workspace_or_exit

    loaded = _workspace_or_exit(workspace)
    document = seed_organisation(loaded.org, loaded.agents)
    path = organisation_path(workspace, loaded)
    if not write:
        typer.echo(_dump(document), nl=False)
        return
    if path.exists():
        typer.echo(f"{path} exists: a person owns it now; edit it instead", err=True)
        raise typer.Exit(code=2)
    path.write_text(
        "# Human-owned (note 110): objectives, invariants, controls and capacity are people's;\n"
        "# roles and steps change through the strict gate. Capacity is plan decision 11's\n"
        "# assumption until note 112 measures it.\n" + _dump(document),
        encoding="utf-8",
    )
    typer.echo(f"wrote {path}")


@organisation_app.command("check")
def check(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Load the written document against the workspace and check its invariants."""
    from habitat_control.cli import _workspace_or_exit

    loaded = _workspace_or_exit(workspace)
    found = read_organisation(workspace, loaded)
    if found is None:
        typer.echo(f"ok    organisation (no {ORGANISATION_FILE}: the seed runs)")
        return
    if isinstance(found, tuple):
        for problem in found:
            typer.echo(problem.render(), err=True)
        typer.echo("FAIL  organisation", err=True)
        raise typer.Exit(code=2)
    typer.echo(f"ok    organisation ({', '.join(found.units)})")


@organisation_app.command("export")
def export(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Print the roles and steps as BPMN 2.0.2 (note 110 §5)."""
    document, _ = _document(workspace)
    typer.echo(to_bpmn(document))


@organisation_app.command("import")
def import_(
    bpmn: Annotated[Path, typer.Argument(help="A BPMN 2.0.2 file.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
) -> None:
    """Print the document with its roles and steps from the BPMN file, checked by the strict
    gate as a person's change (writing it stays a person's edit)."""
    document, loaded = _document(workspace)
    found = from_bpmn(bpmn.read_text(encoding="utf-8"), document)
    if isinstance(found, Problem):
        typer.echo(found.render(), err=True)
        raise typer.Exit(code=2)
    problems = organisation_change_problems(
        document, found, by="person", grants=tool_grants(workspace, loaded),
        badges=badges(loaded), file=str(bpmn),
    )  # fmt: skip
    if problems:
        for problem in problems:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    typer.echo(_dump(found), nl=False)
