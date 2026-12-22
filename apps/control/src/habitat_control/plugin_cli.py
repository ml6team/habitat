# The command line's shared helpers (settings, run, failure codes) live in `cli`, whose module
# registers these commands; they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat plugin list|show|test|approve` (design notes 052 and 053).

Registered on the main command line by `habitat_control.cli`; its helpers (the settings, the
run, short ids) are imported from there when a command runs.
"""

import difflib
from pathlib import Path
from typing import Annotated

import typer
from habitat_core.plugins import PluginRow, plugin_id, short

from habitat_control.shell import services

plugin_app = typer.Typer(
    help="Plugins: harness middleware as sandboxed code, tested and approved (notes 051 to 053).",
    no_args_is_help=True,
)

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
RunOption = Annotated[
    str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
]
PluginArgument = Annotated[str, typer.Argument(help="A plugin's name, or an artefact id (prefix).")]


def _rows_for(rows: tuple[PluginRow, ...], text: str) -> list[PluginRow]:
    """The rows a name or an id prefix names: every artefact of that plugin, or one."""
    by_name = [row for row in rows if row.name == text]
    if by_name:
        return by_name
    prefix = text.removeprefix("sha256:")
    return [row for row in rows if row.candidate.removeprefix("sha256:").startswith(prefix)]


def _test_line(row: PluginRow) -> str:
    if not row.tests:
        return "untested"
    latest = row.tests[-1]
    return f"{latest.outcome} {latest.cases - latest.failed}/{latest.cases}"


@plugin_app.command("list")
def plugin_list(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """The workspace's seed plugins and their suites, and every plugin artefact in the run."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.plugins import run_plugins, seed_names, suite_files
    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, "local", True)
    run_id = _run_id(settings, run)
    for name in seed_names(settings):
        suite = "suite " + ("yes" if suite_files(settings, name) else "none: untestable")
        typer.echo(f"seed      {name:20} {suite}")
    rows = run_plugins(ensure_run(settings, run_id)).plugins
    if not rows:
        typer.echo(
            f"run {run_id}: no plugin artefacts yet (habitat plugin test NAME registers one)"
        )
    for row in rows:
        parent = short(row.parent) if row.parent else "-"
        typer.echo(
            f"{row.standing:9} {row.name:20} {short(row.candidate)} "
            f"{row.improver or '-':14} from {parent:12} {_test_line(row)}"
        )


@plugin_app.command("show")
def plugin_show(
    plugin: PluginArgument,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """A plugin's lineage, every test, the approval, and the source diff against the parent."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.plugins import run_plugins, stored_plugin
    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, "local", True)
    rows = _rows_for(run_plugins(ensure_run(settings, _run_id(settings, run))).plugins, plugin)
    if not rows:
        typer.echo(f"no plugin {plugin!r} in this run", err=True)
        raise typer.Exit(code=1)
    for row in rows:
        parent = short(row.parent) if row.parent else "none (a seed)"
        typer.echo(
            f"{row.name} {short(row.candidate)}: {row.standing}, {row.improver or 'tested only'}"
            f", round {row.round or '-'}, parent {parent}"
        )
        for test in row.tests:
            typer.echo(
                f"  test seq {test.seq}: {test.outcome}, {test.cases - test.failed} of "
                f"{test.cases} cases, suite {short(test.suite) if test.suite else '-'}, "
                f"{test.seconds:.2f} s ({test.runtime})"
            )
            for failure in (*test.problems, *test.failures):
                typer.echo(f"    {failure}")
        if row.approval is not None:
            typer.echo(
                f"  approved by {row.approval.actor.id} (seq {row.approval.seq}) on test seq "
                f"{row.approval.test}: {row.approval.reason}"
            )
    if len(rows) == 1 and rows[0].parent:
        before = stored_plugin(settings, rows[0].parent).source.splitlines(keepends=True)
        after = stored_plugin(settings, rows[0].candidate).source.splitlines(keepends=True)
        typer.echo(
            "".join(
                difflib.unified_diff(before, after, short(rows[0].parent), short(rows[0].candidate))
            )
        )


@plugin_app.command("test")
def plugin_test(
    plugin: PluginArgument,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Run a plugin's constitution suite in the sandbox runner and record the result; a name
    with no artefact in the run registers the workspace's seed first."""
    from habitat_control.cli import (
        _failure_code,
        _run_id,
        _settings,
    )
    from habitat_control.shell.plugins import (
        PluginRefusedError,
        ensure_seed,
        run_plugin_suite,
        run_plugins,
        runner_for,
        stored_plugin,
    )
    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, "local", True)
    store = ensure_run(settings, _run_id(settings, run))
    try:
        running = services.require(settings.data_dir)
        rows = _rows_for(run_plugins(store).plugins, plugin)
        target = (
            stored_plugin(settings, rows[-1].candidate)
            if rows
            else ensure_seed(settings, store, plugin)
        )
        tested = run_plugin_suite(settings, store, target, runner_for(running))
    except (services.ServiceError, PluginRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    typer.echo(
        f"{target.name} {short(plugin_id(target))}: {tested.outcome}, "
        f"{tested.cases - tested.failed} of {tested.cases} cases in {tested.seconds:.2f} s "
        f"({tested.runtime}), suite {short(tested.suite)}"
    )
    for failure in (*tested.problems, *tested.failures):
        typer.echo(f"  {failure}")
    if tested.passed:
        typer.echo(f"Next: habitat plugin approve {short(plugin_id(target))} (a person reads it)")


@plugin_app.command("climb")
def plugin_climb(
    plugin: PluginArgument,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Climb a version 2 plugin up the testing ladder's offline rungs (design note 109 §6):
    static checks, its suite, the sealed properties, a replay of the run's train episodes and
    canaries, in the sandbox runner; the climb is recorded. A name with no artefact in the run
    registers the workspace's seed first."""
    import httpx
    from habitat_core.workshop import Bundle, BundlePlugin

    from habitat_control.cli import _failure_code, _run_id, _settings
    from habitat_control.shell.improve import department_offers
    from habitat_control.shell.ladder import RunnerLadder, climb, run_evidence
    from habitat_control.shell.plugins import (
        PluginRefusedError,
        ensure_seed,
        run_plugins,
        runner_url,
        stored_plugin,
    )
    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, "local", True)
    run_id = _run_id(settings, run)
    store = ensure_run(settings, run_id)
    try:
        running = services.require(settings.data_dir)
        rows = _rows_for(run_plugins(store).plugins, plugin)
        target = (
            stored_plugin(settings, rows[-1].candidate)
            if rows
            else ensure_seed(settings, store, plugin)
        )
        if target.manifest is None:
            raise PluginRefusedError(f"{target.name} is a version 1 plugin: `habitat plugin test`")
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as http:
            tools, _ = department_offers(http, running, None)
        result = climb(
            settings, store,
            child=Bundle(
                plugins={
                    target.name: BundlePlugin(source=target.source, manifest=target.manifest)
                }
            ),
            runner=RunnerLadder(runner_url(running)), tools={t.name: t for t in tools},
            episodes=run_evidence(settings, run_id),
        )  # fmt: skip
    except (services.ServiceError, PluginRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    typer.echo(f"{target.name} {short(plugin_id(target))}: " + (
        "passed every offline rung" if result.passed else result.reasons[0]
    ))  # fmt: skip
    for rung in result.rungs:
        typer.echo(f"  {rung.rung}: {'passed' if rung.passed else 'failed'}")
        for reason in rung.reasons:
            typer.echo(f"    {reason}")
    if not result.passed:
        raise typer.Exit(code=1)


@plugin_app.command("approve")
def plugin_approve(
    plugin: Annotated[str, typer.Argument(help="The plugin artefact's id (prefix).")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
    reason: Annotated[str, typer.Option(help="Why, for the log.")] = "read and approved",
    yes: Annotated[bool, typer.Option("--yes", help="Approve without asking.")] = False,
) -> None:
    """A person approves a plugin on a passing test of the constitution's current suite;
    profiles may then name it outside a code round (note 053)."""
    from habitat_control.cli import _run_id, _settings
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.plugins import (
        PluginRefusedError,
        approve_plugin,
        run_plugins,
        stored_plugin,
    )
    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, "local", True)
    run_id = _run_id(settings, run)
    rows = [
        row
        for row in _rows_for(run_plugins(ensure_run(settings, run_id)).plugins, plugin)
        if row.candidate.removeprefix("sha256:").startswith(plugin.removeprefix("sha256:"))
    ]
    if len(rows) != 1:
        typer.echo(
            f"{plugin!r} names {len(rows)} plugin artefacts in run {run_id}: give an id", err=True
        )
        raise typer.Exit(code=1)
    row = rows[0]
    if not yes:
        typer.echo(stored_plugin(settings, row.candidate).source)
        typer.echo(f"# {row.name} {short(row.candidate)}: {_test_line(row)}")
        if not typer.confirm(
            "Approve this plugin for profiles outside code rounds?", default=False
        ):
            typer.echo("not approved")
            return
    try:
        event = approve_plugin(settings, run_id, row.candidate, operator(), reason)
    except PluginRefusedError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(
        f"approved {row.name} {short(row.candidate)} on test seq {event.test}. Next: gate a "
        f"profile naming it (habitat gate --agent AGENT --layer harness --candidate ...)"
    )
