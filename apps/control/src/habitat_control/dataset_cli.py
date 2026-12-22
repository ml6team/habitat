"""`habitat partitions` (design note 159 §2): which units of work the harness's agents may
read. `assign` draws each department's train tasks into the learning and the held-out
partition, half each, once; `show` counts them. Postgres only: partitions are rows of the
environment's database.

Registered on the main command line by `habitat_control.cli`.
"""

import os
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, cast

import typer

from habitat_control.shell.store import StoreError

if TYPE_CHECKING:
    from habitat_core.domain import ModelEndpoint

    from habitat_control.ports import Stores
    from habitat_control.shell.pg.database import Database
    from habitat_control.shell.runner import Settings

partitions_app = typer.Typer(
    help="Partitions: which tasks the harness's agents may read (note 159).",
    no_args_is_help=True,
)


def record_or_exit() -> "tuple[Stores, Database]":
    """The environment's stores and database, or an exit with the reason."""
    from habitat_control.cli import build_stores
    from habitat_control.shell.pg import database_of
    from habitat_control.shell.stores import on_postgres

    if not on_postgres(os.environ):
        typer.echo("refused: the harness's dataset is the Postgres store's", err=True)
        raise typer.Exit(code=1)
    try:
        return build_stores(os.environ), database_of(os.environ)
    except StoreError as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error


def _counts(rows: "list[tuple[str, str]]") -> str:
    departments = sorted({d for d, _ in rows})
    return "\n".join(
        f"  {d}: {sum(1 for x, p in rows if x == d and p == 'learning')} learning, "
        f"{sum(1 for x, p in rows if x == d and p == 'held_out')} held out"
        for d in departments
    )


@partitions_app.command("assign")
def assign_command(
    workspace: Annotated[Path, typer.Option(help="Workspace directory.")] = Path(
        "examples/commerce-demo"
    ),
    seed: Annotated[int, typer.Option(help="The draw's seed.")] = 0,
) -> None:
    """Draw every train task of the workspace's split lock that has no partition yet into
    learning or held out, half each a department (B159.30). Tasks that have one keep it."""
    from habitat_core.splits import SplitLock

    from habitat_control.cli import _workspace_or_exit  # pyright: ignore[reportPrivateUsage]
    from habitat_control.shell.pg.dataset import assign_partitions, partitions

    loaded = _workspace_or_exit(workspace)
    lock_file = workspace.resolve() / loaded.habitat.constitution / "splits.lock.json"
    if not lock_file.is_file():
        typer.echo(f"refused: no split lock at {lock_file.name}", err=True)
        raise typer.Exit(code=1)
    lock = SplitLock.model_validate_json(lock_file.read_text(encoding="utf-8"))
    stores, database = record_or_exit()
    subjects = {name: tuple(entry.train) for name, entry in lock.departments.items()}
    added = assign_partitions(stores, database, subjects, seed)
    typer.echo(f"assigned {len(added)} tasks (seed {seed})")
    typer.echo(_counts([(p.department, p.part) for p in partitions(database)]))


@partitions_app.command("show")
def show_command() -> None:
    """How many tasks each department has in each partition."""
    from habitat_control.shell.pg.dataset import partitions

    _, database = record_or_exit()
    typer.echo(_counts([(p.department, p.part) for p in partitions(database)]) or "none assigned")


DIAGNOSE = "diagnose"


def diagnostic_endpoints(
    settings: "Settings", lab_runner: str, experiment: str
) -> "tuple[ModelEndpoint, ModelEndpoint]":
    """The diagnostic agent's model (the lab runner model) and its second model (the
    profile's own route), each sending a meter tag of the account `harness` (note 103 §1): a
    call without a tag, answered while a run is metered, stops that run."""
    import dataclasses

    from habitat_control.shell.agents import agent_endpoints, agent_work
    from habitat_control.shell.meter import episode_tag
    from habitat_control.shell.pg.dataset import HARNESS_RUN

    tag = episode_tag(HARNESS_RUN, agent_work(DIAGNOSE, experiment))
    return agent_endpoints(dataclasses.replace(settings, lab_runner=lab_runner), tag, DIAGNOSE)


def diagnose_command(
    scope: Annotated[str, typer.Option(help="What to diagnose: the cases or agents in view.")],
    question: Annotated[str, typer.Option(help="What the diagnosis should answer.")],
    lab_runner: Annotated[str, typer.Option(help="The lab runner model, in models.yaml.")],
    experiment: Annotated[str, typer.Option(help="The experiment the diagnosis belongs to.")],
    experiment_run: Annotated[int, typer.Option(help="The experiment run's number.")] = 0,
    iterations: Annotated[int, typer.Option(help="At most this many iterations.")] = 20,
    second_calls: Annotated[int, typer.Option(help="At most this many second-model calls.")] = 50,
    tokens: Annotated[
        int, typer.Option(help="At most this many input and output tokens, both models.")
    ] = 2_000_000,
    workspace: Annotated[Path, typer.Option(help="Workspace directory.")] = Path(
        "examples/commerce-demo"
    ),
    profile: Annotated[str, typer.Option(help="Models profile.")] = "local",
) -> None:
    """Run the diagnostic agent on the environment's record (B159.35): a recursive language
    model with the reading servers' tools, on the learn service. Each diagnosis it returns
    is counted on the learning and the held-out partition and recorded (B159.36). With no
    run beside it the agent is capped and not admitted (B159.42): there is no budget to admit
    it against, and its calls are tagged to the account `harness`."""
    import dataclasses

    from habitat_core.dataset import Diagnosis, QueryRefused

    from habitat_control.cli import _settings  # pyright: ignore[reportPrivateUsage]
    from habitat_control.shell import services
    from habitat_control.shell.agents import AgentCaps, learn_post, run_agent
    from habitat_control.shell.lab_stack_harness import reading_servers
    from habitat_control.shell.pg.dataset import record_diagnosis
    from habitat_control.shell.runner import EpisodeError

    settings = _settings(workspace, profile, direct=False)
    registry = services.from_environment(os.environ)
    found = registry.services.get("learn") if registry is not None else None
    if found is None:
        typer.echo("refused: no learn service is named (HABITAT_SERVICES)", err=True)
        raise typer.Exit(code=1)
    stores, database = record_or_exit()
    try:
        # B160.11: in the stack, the gateway's address with the diagnostic agent's key.
        servers = reading_servers(os.environ, DIAGNOSE, settings.keys)
        body = {
            "scope": scope,
            "question": question,
            "servers": [s.model_dump(mode="json") for s in servers],
        }
        ran = run_agent(
            dataclasses.replace(settings, lab_runner=lab_runner),
            None,
            agent=DIAGNOSE,
            loop=experiment,
            caps=AgentCaps(tokens=tokens, iterations=iterations, second_model_calls=second_calls),
            body=body,
            post=learn_post(found.url),
        )
    except EpisodeError as error:
        typer.echo(f"refused: {error}", err=True)
        raise typer.Exit(code=1) from error
    if ran.result is None:
        typer.echo(f"refused: {ran.error}", err=True)
        raise typer.Exit(code=1)
    result = cast("dict[str, Any]", ran.result)
    typer.echo(
        f"the diagnostic agent: {result['iterations']} iterations, "
        f"{result['second_model_calls']} second-model calls"
    )
    if result.get("error"):
        typer.echo(f"it failed: {result['error']}", err=True)
    for item in result["refused"]:
        typer.echo(f"refused, item {item['item']}: {item['reason']}")
    for raw in result["diagnoses"]:
        diagnosis = Diagnosis.model_validate(raw)
        recorded = record_diagnosis(
            stores, database, diagnosis, experiment, experiment_run,
            iterations=result["iterations"], sub_calls=result["second_model_calls"],
        )  # fmt: skip
        if isinstance(recorded, QueryRefused):
            typer.echo(f"not recorded: {diagnosis.failure_class}: {recorded.reason}")
            continue
        counts = recorded.counts.text if recorded.counts else ""
        typer.echo(f"{recorded.record[:19]}  {diagnosis.failure_class}")
        typer.echo(f"  lever: {diagnosis.lever}; cause: {diagnosis.cause}")
        typer.echo(f"  class: {diagnosis.class_query}")
        typer.echo(f"  {counts}")
    if result.get("error"):
        raise typer.Exit(code=1)
