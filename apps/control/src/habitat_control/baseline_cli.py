# The command line's shared helpers (settings, data directory, failure codes) live in `cli`,
# whose module registers these commands; they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat baseline` (design note 119): versions a person adopts, and their conditions,
measured once per version under a budget of their own.

    habitat baseline adopt NAME --reason new_scan|incorporate|rollback [--cites C]... [--to N]
    habitat baseline versions NAME
    habitat baseline status NAME
    habitat baseline diff NAME A B
    habitat baseline measure NAME [--budget EUR] [--terminal] [--version N]
    habitat baseline export --to DIR
    habitat baseline import --from DIR

`measure` queues a `measure` job, or joins the one already queued or running for the same
condition; `--terminal` measures here, which is what the job's process runs. Registered on the
main command line by `habitat_control.cli`; its helpers are imported from there when a command
runs.
"""

from pathlib import Path
from typing import Annotated, Final

import typer
from habitat_core.baseline import condition_status, drift_estimate
from habitat_core.events import SentinelRecorded
from habitat_core.jobs import EX_HELD, MeasureJob, fold_jobs
from habitat_core.study_types import BaselineReason

from habitat_control.shell import services
from habitat_control.shell.baselines import (
    BaselineError,
    ConditionRef,
    adopt,
    baselines_log,
    condition_of,
    export_conditions,
    import_conditions,
    lineage_of,
    measure_condition,
    missing_text,
    pinned_version,
    submit_measure,
)
from habitat_control.shell.runner import BudgetSpentError, EpisodeError, Settings, TransientError

EX_TEMPFAIL: Final = 75

baseline_app = typer.Typer(
    help="Baselines: versions an experiment's first submission generates and measures (note "
    "134), or a person adopts, and their conditions, measured once per version under their "
    "own budget (design note 119).",
    no_args_is_help=True,
)

NameArgument = Annotated[str, typer.Argument(help="The baseline, in baseline-conditions.yaml.")]
WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
ProfileOption = Annotated[str, typer.Option(help="Profile in models.yaml.")]
DirectOption = Annotated[bool, typer.Option("--direct", help="Call models without the gateway.")]
VersionOption = Annotated[int | None, typer.Option(help="A version (default: the current one).")]
REASONS: Final[tuple[BaselineReason, ...]] = ("new_scan", "incorporate", "rollback")


def _refused(error: Exception, code: int = 2) -> typer.Exit:
    typer.echo(f"refused: {error}", err=True)
    return typer.Exit(code=code)


def _settings(workspace: Path, profile: str, direct: bool) -> Settings:
    from habitat_control.cli import _settings as settings_of

    return settings_of(workspace, profile, direct)


def _short(digest: str) -> str:
    return digest.removeprefix("sha256:")[:12]


@baseline_app.command("adopt")
def adopt_command(
    name: NameArgument,
    reason: Annotated[str, typer.Option(help="new_scan, incorporate or rollback.")],
    cites: Annotated[
        list[str] | None,
        typer.Option("--cites", help="What it takes in: an experiment run, its candidates."),
    ] = None,
    to: Annotated[int | None, typer.Option(help="The version a rollback adopts again.")] = None,
    note: Annotated[str, typer.Option(help="Why, for the log.")] = "",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """A person adopts the next version (B119.12): the workspace after taking in an
    experiment's candidates (cite the run), an earlier version's content again, or a new scan
    by hand. It becomes current. A first version and a new scan need no person: an
    experiment's submission generates and measures them (design note 134)."""
    from habitat_control.cli import _failure_code
    from habitat_control.shell.contexts import operator

    if reason not in REASONS:
        raise _refused(ValueError(f"the reason is one of {', '.join(REASONS)}"))
    settings = _settings(workspace, profile, direct)
    try:
        # Only a scan reads the services; a refusal on the citations needs none.
        scans = reason == "new_scan" or (reason == "incorporate" and bool(cites))
        running = services.require(settings.data_dir) if scans else None
        event = adopt(
            settings, running, name, reason, actor=operator(),
            cites=tuple(cites or ()), to=to, note=note,
        )  # fmt: skip
    except services.ServiceError as error:
        raise _refused(error, _failure_code(error)) from error
    except BaselineError as error:
        raise _refused(error) from error
    typer.echo(
        f"{name} v{event.version} adopted ({event.reason}): content {_short(event.content_id)}, "
        f"behaviour {_short(event.behaviour_id)}"
    )
    for field in event.diff:
        typer.echo(f"  changed: {field}")
    typer.echo(
        f"Nothing is played: `habitat baseline status {name}` shows what its condition lacks, "
        f"and `habitat baseline measure {name} --budget EUR` measures it"
    )


@baseline_app.command("versions")
def versions_command(
    name: NameArgument, workspace: WorkspaceOption = Path("examples/commerce-demo")
) -> None:
    """Every version of a baseline, oldest first; the last is current. None expires."""
    from habitat_core.baseline import lineage

    settings = _settings(workspace, "local", True)
    found = lineage(baselines_log(settings), name)
    if isinstance(found, tuple):
        raise _refused(BaselineError("; ".join(p.render() for p in found)))
    if not found.versions:
        typer.echo(f"{name} has no version")
        return
    for version in found.versions:
        current = "  (current)" if version is found.versions[-1] else ""
        typer.echo(
            f"v{version.number}  {version.reason:11} by {version.person} at "
            f"{version.at.isoformat(timespec='seconds')}  content {_short(version.content_id)}  "
            f"behaviour {_short(version.behaviour_id)}{current}"
        )
        if version.cites:
            typer.echo(f"     cites {', '.join(version.cites)}")
        if version.diff:
            typer.echo(f"     changed {', '.join(version.diff)}")
        if version.note:
            typer.echo(f"     note: {version.note}")


def _registry_for(settings: Settings, name: str) -> services.Registry | None:
    """The services only when the lineage draws from a pool or journeys, which the env runtime
    lists."""
    _, chosen = lineage_of(settings, name)
    listed = chosen.held_out.pool is not None or chosen.held_out.journeys is not None
    return services.require(settings.data_dir) if listed else None


def _condition(settings: Settings, name: str, version: int | None) -> ConditionRef:
    from habitat_control.cli import _failure_code

    try:
        return condition_of(settings, _registry_for(settings, name), name, version=version)
    except services.ServiceError as error:
        raise _refused(error, _failure_code(error)) from error
    except BaselineError as error:
        raise _refused(error) from error


@baseline_app.command("status")
def status_command(
    name: NameArgument,
    version: VersionOption = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
) -> None:
    """A version's condition on a profile: its items, what it lacks and the estimated cost,
    its spend, its flags and waivers, the sentinel's drift and the measure jobs on it."""
    from habitat_control.cli import _data_dir
    from habitat_control.shell.jobstore import job_store

    settings = _settings(workspace, profile, True)
    found = _condition(settings, name, version)
    log = baselines_log(settings)
    latest = pinned_version(log, name)
    held = sum(len(r) for r in found.index.items.values())
    newer = f"; v{latest.number} is current" if latest.number != found.version.number else ""
    typer.echo(
        f"{name} v{found.version.number}{newer}: condition {_short(found.condition)} on "
        f"{profile}, {held} items, spend ${found.index.spend_usd:.2f}"
        + (f" ({found.index.unpriced} unpriced)" if found.index.unpriced else "")
    )
    typer.echo(
        f"draw {_short(found.draw.digest)} of {found.draw.pool}: {len(found.draw.blocks)} "
        f"blocks of {found.lineage.draw.block}; {found.repeats} repeats a task"
    )
    if found.coverage.covered:
        typer.echo(f"covers its {len(found.needed)} tasks: an experiment reuses it, plays none")
    else:
        typer.echo(missing_text(found))
    status = condition_status(log, found.key)
    for field in status.flagged:
        typer.echo(f"stale: {field}; a person records a new scan or a waiver")
    for waiver in status.waivers:
        typer.echo(f"waived: {', '.join(waiver.fields)} ({waiver.reason})")
    sentinels = [e.payload for e in log if isinstance(e.payload, SentinelRecorded)]
    tolerance = lineage_of(settings, name)[0].drift_tolerance
    drift = drift_estimate(sentinels, condition=found.condition, tolerance=tolerance)
    if drift.mean is not None:
        typer.echo(
            f"sentinel: {drift.episodes} replays over {len(drift.runs)} runs, drift "
            f"{drift.mean:+.3f} [{drift.low:+.3f}, {drift.high:+.3f}]"
            + ("; ALARM: a person decides" if drift.alarm else "")
        )
    for view in fold_jobs(job_store(_data_dir()).read()).jobs:
        spec = view.job.spec
        if isinstance(spec, MeasureJob) and spec.condition == found.condition:
            typer.echo(f"job {view.job.id}: {view.status} (budget {spec.budget_eur:g} euros)")


@baseline_app.command("diff")
def diff_command(
    name: NameArgument,
    first: Annotated[int, typer.Argument(help="A version.")],
    second: Annotated[int, typer.Argument(help="Another version.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
) -> None:
    """The fields that differ between two versions' contents, per layer and per scan field."""
    from habitat_core.baseline import version_diff

    settings = _settings(workspace, "local", True)
    log = baselines_log(settings)
    try:
        a, b = pinned_version(log, name, first), pinned_version(log, name, second)
    except BaselineError as error:
        raise _refused(error) from error
    changed = version_diff(a.content, b.content)
    if not changed:
        typer.echo(f"v{first} and v{second} have the same content ({_short(a.content_id)})")
    for field in changed:
        typer.echo(field)


@baseline_app.command("measure")
def measure_command(
    name: NameArgument,
    budget: Annotated[
        float | None,
        typer.Option(min=0.01, help="The condition's own cap in euros (design note 103 §8)."),
    ] = None,
    terminal: Annotated[
        bool, typer.Option("--terminal", help="Measure here instead of queueing a job.")
    ] = False,
    version: VersionOption = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Measure what a version's condition lacks on a profile, under its own budget: as a
    `measure` job, which a second request for the same condition joins, or here with
    `--terminal`. Only missing items are played, each once (B119.7)."""
    settings = _settings(workspace, profile, direct)
    if terminal:
        _measure_here(settings, name, budget, version)
        return
    from habitat_control.cli import PERSON

    # `_settings` refused a profile the stack's gateway does not route (note 101).
    found = _condition(settings, name, version)
    try:
        submitted = submit_measure(
            settings, name, budget_eur=budget, workspace=str(workspace), direct=direct,
            actor=PERSON, version=found.version.number, covered=found.coverage.covered,
        )  # fmt: skip
    except BaselineError as error:
        typer.echo(missing_text(found), err=True)
        raise _refused(error) from error
    if submitted is None:
        typer.echo(f"{name} v{found.version.number}'s condition covers its tasks: nothing to do")
        return
    job = submitted.job
    if submitted.joined:
        typer.echo(
            f"joined {job.id} ({submitted.status}): it already measures condition "
            f"{_short(found.condition)}; nothing submitted"
        )
        return
    claims = ", ".join(job.claims) or "no model"
    typer.echo(f"{job.id}  measure  run {job.run}  ({claims})")
    typer.echo(missing_text(found))


def _measure_here(settings: Settings, name: str, budget: float | None, version: int | None) -> None:
    from habitat_control.cli import _failure_code, _stop_on_signals

    if budget is None:
        raise _refused(BaselineError("a condition is measured under its own budget: --budget EUR"))
    try:
        running = services.require(settings.data_dir)
        measured = measure_condition(
            settings, running, name, budget_eur=budget, version=version,
            stopping=_stop_on_signals(), notify=typer.echo,
        )  # fmt: skip
    except services.ServiceError as error:
        raise _refused(error, _failure_code(error)) from error
    except BaselineError as error:
        raise _refused(error) from error
    except TransientError as error:
        # The infrastructure: the job is interrupted and resumes with what is recorded.
        raise _refused(error, EX_TEMPFAIL) from error
    except (BudgetSpentError, EpisodeError) as error:
        # A spent gateway budget or a defect: held for a person (note 102).
        raise _refused(error, EX_HELD) from error
    typer.echo(
        f"{name} v{measured.version}: {measured.played} items played and recorded in "
        f"{measured.account}; condition {_short(measured.condition)}"
    )
    if measured.coverage.covered:
        typer.echo("the condition covers its tasks")
        return
    typer.echo("still missing: " + missing_text(_condition(settings, name, measured.version)))
    if measured.stopped:
        typer.echo(f"stopped at the baseline's cap: {measured.stopped}")
        return
    if measured.interrupted:
        raise typer.Exit(code=EX_TEMPFAIL)


@baseline_app.command("export")
def export_command(
    to: Annotated[Path, typer.Option("--to", help="A new or empty directory.")],
) -> None:
    """The baselines log and every archive its conditions' items name, with their digests,
    for another stack or a colleague's clone to reuse without playing (B119.14)."""
    from habitat_control.cli import _data_dir

    try:
        carried = export_conditions(_data_dir(), to)
    except BaselineError as error:
        raise _refused(error) from error
    typer.echo(
        f"exported {carried.envelopes} envelopes, {carried.items} items and "
        f"{carried.archives} archives to {to}"
    )


@baseline_app.command("import")
def import_command(
    source: Annotated[Path, typer.Option("--from", help="A `habitat baseline export`.")],
) -> None:
    """An export's baselines log and archives into this stack's data: every digest checked
    first, a log this stack shares a history with extended, a conflicting one refused."""
    from habitat_control.cli import _data_dir

    try:
        carried = import_conditions(_data_dir(), source)
    except BaselineError as error:
        raise _refused(error) from error
    extended = "extended this stack's log" if carried.extended else "this stack had it already"
    typer.echo(
        f"imported {carried.envelopes} envelopes, {carried.items} items and "
        f"{carried.archives} archives: {extended}"
    )
