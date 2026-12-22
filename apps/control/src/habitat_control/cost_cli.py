# The command line's shared helpers live in `cli`, whose module registers these commands;
# they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat prices` and `habitat spend` (design note 071).

Prices are kept per model in the workspace's `prices.yaml` and resolved per role through a
profile. Spend comes from the episodes' archives, the rollout's per-role usage and the
customer simulator's (note 093), and from the simulated person's attempts beside the run's
log, because the gateway's usage reports exist only where agentgateway runs with its
telemetry; only episodes on the `fast` profile may reach the post's tables.

Design note 103: `habitat spend --account <run>` prints the meter's reading for one account
from the gateway's usage stream instead: every call, failed and interrupted work included,
per work unit and role family.
"""

import json
from pathlib import Path
from typing import Annotated

import typer
from habitat_core.episodes import EpisodeArchive, Usage, recorded_usage
from habitat_core.events import EpisodeGraded, EpisodeStarted, Log, RunStarted
from habitat_core.gateway import split_option
from habitat_core.meter import Metered, Totals, UsageRecord, fold, role_family, tag_part
from habitat_core.prices import RolePrice, Spend, role_prices, spend
from habitat_core.simulated import Attempt, attempt_usage
from habitat_core.workspace import Workspace

from habitat_control.ports import ArchiveStore
from habitat_control.shell.store import StoreError

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
OFFLINE = "offline: not for the post"


def _price(row: RolePrice) -> str:
    if row.price is None:
        return "no price"
    found = row.price
    return f"{found.input:g} / {found.cached_input:g} / {found.output:g}"


def prices_command(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "fast",
) -> None:
    """Every role's model and its price per million tokens (input / cached input / output),
    then each model option of the profile once (design note 099)."""
    from habitat_control.cli import _workspace_or_exit

    loaded = _workspace_or_exit(workspace)
    rows = role_prices(loaded, profile)
    if not all(isinstance(r, RolePrice) for r in rows):
        for row in rows:
            typer.echo(str(row), err=True)
        raise typer.Exit(code=2)
    table = loaded.prices
    if table is not None:
        typer.echo(
            f"prices in {table.currency} per {table.per_tokens:,} tokens, retrieved "
            f"{table.retrieved} from {table.source}"
        )
    # Note 099: every agent role's option has the option's price, so each is listed once.
    options: dict[str, RolePrice] = {}
    for row in rows:
        assert isinstance(row, RolePrice)
        option = split_option(row.role)[1]
        if option is not None:
            options.setdefault(option, row)
            continue
        priced = f" (priced as {row.priced_as})" if row.priced_as else ""
        typer.echo(f"{row.role:28} {row.model}{priced}: {_price(row)}")
    if not options:
        return
    typer.echo("model options, served for every agent role as <role>@<option> (note 099):")
    declared = loaded.models.options[profile]
    for option, row in options.items():
        priced = f" (priced as {row.priced_as})" if row.priced_as else ""
        effort = declared[option].reasoning_effort
        thinking = f", reasoning effort {effort}" if effort else ""
        typer.echo(f"  {option:26} {row.model}{priced}{thinking}: {_price(row)}")


def run_profile(log: Log) -> str:
    return next((e.payload.profile for e in log if isinstance(e.payload, RunStarted)), "")


def archive_usage(archive: EpisodeArchive) -> tuple[Usage, ...]:
    """Every model an episode's archive records: the agent's roles, then the customer's."""
    return recorded_usage(archive.summary, archive.record)


def episode_usage(log: Log, archives: ArchiveStore) -> dict[str, list[tuple[Usage, ...]]]:
    """Each graded episode's per-role usage, by the profile it ran on: its start's, else the
    run's. The archives are the store's (design note 150 §8); one that is absent or does not
    read counts nothing."""
    default = run_profile(log)
    profiles = {
        e.payload.episode_id: e.payload.profile
        for e in log
        if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id is not None
    }
    found: dict[str, list[tuple[Usage, ...]]] = {}
    for envelope in log:
        if not isinstance(envelope.payload, EpisodeGraded):
            continue
        try:
            archive = archives.read(envelope.payload.trajectory)
        except StoreError:
            continue
        if archive is None:
            continue
        profile = profiles.get(envelope.payload.episode_id) or default
        found.setdefault(profile, []).append(archive_usage(archive))
    return found


def sealed_usage(directory: Path) -> list[tuple[Usage, ...]]:
    """Every archive in the grader's sealed directory (its own files, read where it runs)."""
    found: list[tuple[Usage, ...]] = []
    for path in sorted(directory.glob("*.json")):
        archive = EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8"))
        found.append(archive_usage(archive))
    return found


def person_usage(attempts: tuple[Attempt, ...], default: str) -> dict[str, list[Usage]]:
    """The simulated person's model calls, by the profile each ran on, else the run's (note
    093); attempts that called no model count nothing."""
    found: dict[str, list[Usage]] = {}
    for attempt in attempts:
        usage = attempt_usage(attempt)
        if usage is not None:
            found.setdefault(attempt.profile or default, []).append(usage)
    return found


def spend_lines(found: Spend) -> list[str]:
    mark = "for the post" if found.publishable else OFFLINE
    person = f", {found.person_calls} simulated-person calls" if found.person_calls else ""
    lines = [f"profile {found.profile}: {found.episodes} episodes{person}; {mark}"]
    lines.append(
        f"  {'role':26} {'calls':>7} {'input':>12} {'cached':>12} {'output':>10} {'USD':>10}"
    )
    for row in found.rows:
        usd = f"{row.usd:.6f}" if row.usd is not None else "no price"
        lines.append(
            f"  {row.role:26} {row.calls:>7,} {row.input_tokens:>12,} "
            f"{row.cached_input_tokens:>12,} {row.output_tokens:>10,} {usd:>10}"
        )
    lines.append(f"  {'total':26} {'':>7} {'':>12} {'':>12} {'':>10} {found.usd:>10.6f}")
    if found.unpriced:
        lines.append(f"  roles without a price: {', '.join(found.unpriced)}")
    return lines


def _usd(totals: Totals) -> str:
    return f"{totals.usd:.6f}" if totals.usd is not None else "no price"


def _row(label: str, family: str, t: Totals) -> str:
    return (
        f"  {label:28} {family:11} {t.calls:>6,} {t.refused:>7,} {t.uncached_input:>11,} "
        f"{t.cached_input:>11,} {t.output:>10,} {_usd(t):>11}"
    )


def account_records(
    records: tuple[UsageRecord, ...], account: str
) -> tuple[tuple[UsageRecord, ...], tuple[UsageRecord, ...]]:
    """The account's records, and the untagged ones made while the account's calls ran."""
    mine = tuple(r for r in records if r.tag is not None and r.tag.account == tag_part(account))
    times = [t for r in mine for t in (r.start, r.end) if t is not None]
    if not times:
        return mine, ()
    first, last = min(times), max(times)
    loose = tuple(
        r
        for r in records
        if r.tag is None and (when := r.end or r.start) is not None and first <= when <= last
    )
    return mine, loose


def account_lines(metered: Metered, loose: Metered, account: str) -> list[str]:
    """B103.11: one account's reading per work unit and role family: calls, calls refused,
    tokens by class and dollars; then the unattributed calls made during it."""
    groups: dict[tuple[str, str], Totals] = {}
    for row in metered.select(account=tag_part(account)):
        key = (row.work, role_family(row.role))
        groups[key] = groups.get(key, Totals()).plus(row.totals)
    lines = [
        f"account {account}: the meter's reading of the usage stream (design note 103)",
        f"  {'work':28} {'family':11} {'calls':>6} {'refused':>7} {'uncached':>11} "
        f"{'cached':>11} {'output':>10} {'USD':>11}",
    ]
    lines.extend(_row(work, family, t) for (work, family), t in sorted(groups.items()))
    lines.append(_row("total", "", metered.account(tag_part(account))))
    found = loose.unattributed
    lines.append(
        f"  unattributed calls during the account's calls: {found.calls} "
        f"({found.refused} refused by the gateway)"
    )
    return lines


def spend_report(
    loaded: Workspace,
    log: Log,
    archives: ArchiveStore,
    sealed: Path | None,
    profile: str | None,
    attempts: tuple[Attempt, ...] = (),
) -> list[Spend]:
    by_profile = episode_usage(log, archives)
    if sealed is not None:
        chosen = profile or next(iter(by_profile), "")
        by_profile.setdefault(chosen, []).extend(sealed_usage(sealed))
    person = person_usage(attempts, run_profile(log))
    return [
        spend(loaded, p, by_profile.get(p, []), person.get(p, ()))
        for p in sorted({*by_profile, *person})
    ]


def spend_command(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: Annotated[str | None, typer.Option(help="Run; default: the workspace's own run.")] = None,
    sealed: Annotated[
        Path | None, typer.Option(help="Also the grader's sealed archives in this directory.")
    ] = None,
    profile: Annotated[
        str | None, typer.Option(help="The profile the sealed archives ran on.")
    ] = None,
    json_output: Annotated[bool, typer.Option("--json", help="Print JSON.")] = False,
    account: Annotated[
        str | None,
        typer.Option(help="The meter's reading for this account (a run) from the usage stream."),
    ] = None,
    stream: Annotated[
        Path | None, typer.Option(help="The usage stream; default: HABITAT_USAGE_STORE.")
    ] = None,
) -> None:
    """Calls, tokens and dollars per role over a run's episodes (design note 071); with
    `--account`, the meter's reading of one account (design note 103)."""
    from habitat_control.cli import _data_dir, _workspace_or_exit, build_stores
    from habitat_control.shell.persons import read_attempts
    from habitat_control.shell.stores import run_archives, run_log

    loaded = _workspace_or_exit(workspace)
    if account is not None:
        account_command(loaded, account, stream, json_output=json_output)
        return
    run_id = run or loaded.habitat.name
    # Design note 150 §8: the run's log and archives are the store's; the simulated person's
    # attempts stay beside the run in the data directory.
    stores = build_stores()
    log = run_log(stores, run_id).read()
    attempts = read_attempts(_data_dir() / run_id)
    found = spend_report(loaded, log, run_archives(stores, run_id), sealed, profile, attempts)
    if json_output:
        typer.echo(json.dumps([s.model_dump(mode="json") for s in found], indent=2))
        return
    typer.echo(f"run {run_id}: spend per role from the episodes' archives and the attempts")
    for one in found:
        for line in spend_lines(one):
            typer.echo(line)


def account_command(
    loaded: Workspace, account: str, stream: Path | None, *, json_output: bool
) -> None:
    import os

    from habitat_control.shell.meter import StreamReader, stream_path

    path = stream or stream_path(os.environ)
    if path is None or not path.parent.is_dir():
        typer.echo("no usage stream: pass --stream or set HABITAT_USAGE_STORE", err=True)
        raise typer.Exit(code=2)
    mine, loose = account_records(StreamReader(path).read(), account)
    metered = fold(mine, loaded.prices)
    unattributed = fold(loose, loaded.prices)
    if json_output:
        body = {
            "account": account,
            "rows": [r.model_dump(mode="json") for r in metered.rows],
            "unattributed": unattributed.unattributed.model_dump(mode="json"),
        }
        typer.echo(json.dumps(body, indent=2))
        return
    for line in account_lines(metered, unattributed, account):
        typer.echo(line)
