"""`habitat judges`: check the rubrics, judge recorded episodes, push rubrics to Langfuse,
pull late scores, and report the judges' agreement with people (design notes 079 to 081).

The commands are built with the CLI's own helpers, passed in, so this module imports nothing
from `cli.py`.
"""

import dataclasses
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from habitat_core.judging import JudgeBatch, PushResult, calibration_report
from habitat_core.workspace import Workspace
from pydantic import ValidationError

from habitat_control.core.judges import report_lines
from habitat_control.shell import probes, services
from habitat_control.shell.judges import (
    JUDGES_ENV,
    JudgesError,
    ProcessJudges,
    app_runner,
    check_lines,
    judges_from,
    langfuse_target,
    read_rubrics,
    score_unjudged,
)
from habitat_control.shell.runner import EpisodeError, Settings, event_store

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
ProfileOption = Annotated[str, typer.Option(help="Profile in models.yaml.")]
DirectOption = Annotated[bool, typer.Option("--direct", help="Call models without the gateway.")]
RunOption = Annotated[str | None, typer.Option(help="Run id (default: the workspace's own run).")]

MakeSettings = Callable[[Path, str, bool], Settings]
RunId = Callable[[Settings, str | None], str]
LoadWorkspace = Callable[[Path], Workspace]


def settings_with_judges(settings: Settings) -> Settings:
    """Settings with the judge host `HABITAT_JUDGES` names (note 079); exits on a bad one."""
    try:
        found = judges_from(
            os.environ.get(JUDGES_ENV), settings.root, settings.workspace,
            environ=os.environ, profile=settings.profile, keys=settings.keys,
        )  # fmt: skip
    except JudgesError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    return dataclasses.replace(settings, judges=found)


def check_or_exit(root: Path, workspace: Workspace) -> None:
    ok, lines = check_lines(root, workspace)
    for line in lines:
        typer.echo(line, err=not ok and not line.startswith("FAIL"))
    if not ok:
        raise typer.Exit(code=2)


def judges_app(make_settings: MakeSettings, run_id: RunId, load: LoadWorkspace) -> typer.Typer:
    app = typer.Typer(
        help="Rubric judges: check, score, push, pull and calibration (notes 079 to 081).",
        no_args_is_help=True,
    )

    @app.command("check")
    def check(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:  # pyright: ignore[reportUnusedFunction]
        """Check `constitution/judges/`: each rubric parses, names its file and a declared
        `judge.*` role, and both `completion` and `quality` are present (B079.2)."""
        check_or_exit(workspace.resolve(), load(workspace))

    @app.command("score")
    def score(  # pyright: ignore[reportUnusedFunction]
        workspace: WorkspaceOption = Path("examples/commerce-demo"),
        profile: ProfileOption = "local",
        direct: DirectOption = False,
        run: RunOption = None,
    ) -> None:
        """Judge the run's train and validation episodes that have no score for a rubric's
        current digest, with the host `HABITAT_JUDGES` names (B079.12)."""
        settings = settings_with_judges(make_settings(workspace, profile, direct))
        if settings.judges is None:
            typer.echo(f"no judge host: set {JUDGES_ENV} (scripted:<file>, langfuse)", err=True)
            raise typer.Exit(code=2)
        try:
            found = score_unjudged(
                settings, services.require(settings.data_dir), run_id=run_id(settings, run),
                judges=settings.judges,
            )  # fmt: skip
        except (services.ServiceError, EpisodeError, JudgesError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from error
        typer.echo(f"recorded {found} judge scores ({settings.judges.host})")

    @app.command("push")
    def push(  # pyright: ignore[reportUnusedFunction]
        workspace: WorkspaceOption = Path("examples/commerce-demo"),
        profile: ProfileOption = "local",
    ) -> None:
        """Push the rubrics to Langfuse as evaluators over Habitat's episode observations,
        with one LLM connection per judge role through agentgateway (note 080)."""
        settings = make_settings(workspace, profile, False)
        rubrics = read_rubrics(settings.root, settings.workspace)
        if rubrics is None or isinstance(rubrics, tuple):
            check_or_exit(settings.root, settings.workspace)
            raise typer.Exit(code=2)
        try:
            target = langfuse_target(os.environ, settings.keys)
            batch = JudgeBatch(rubrics=rubrics, views=(), langfuse=target)
            result = PushResult.model_validate_json(
                app_runner("langfuse")("push", batch.model_dump_json())
            )
        except (JudgesError, ValidationError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from error
        typer.echo(f"connections: {', '.join(result.connections) or 'none'}")
        typer.echo(f"created:     {', '.join(result.created) or 'nothing'}")
        typer.echo(f"reused:      {', '.join(result.reused) or 'nothing'}")

    @app.command("pull")
    def pull(  # pyright: ignore[reportUnusedFunction]
        workspace: WorkspaceOption = Path("examples/commerce-demo"),
        profile: ProfileOption = "local",
        direct: DirectOption = False,
        run: RunOption = None,
    ) -> None:
        """Record the Langfuse scores that arrived after their episode's wait ran out."""
        settings = settings_with_judges(make_settings(workspace, profile, direct))
        if not isinstance(settings.judges, ProcessJudges) or settings.judges.host != "langfuse":
            typer.echo(f"pull reads Langfuse: set {JUDGES_ENV}=langfuse", err=True)
            raise typer.Exit(code=2)
        try:
            found = score_unjudged(
                settings, services.require(settings.data_dir), run_id=run_id(settings, run),
                judges=dataclasses.replace(settings.judges, command="pull"),
            )  # fmt: skip
        except (services.ServiceError, EpisodeError, JudgesError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=1) from error
        typer.echo(f"recorded {found} judge scores from Langfuse")

    @app.command("calibration")
    def calibration(  # pyright: ignore[reportUnusedFunction]
        workspace: WorkspaceOption = Path("examples/commerce-demo"),
        run: RunOption = None,
        json_output: Annotated[bool, typer.Option("--json", help="The report as JSON.")] = False,
    ) -> None:
        """The judges' agreement with people's reviews, real and simulated apart (note 081)."""
        loaded = load(workspace)
        rubrics = read_rubrics(workspace.resolve(), loaded)
        if rubrics is None or isinstance(rubrics, tuple):
            check_or_exit(workspace.resolve(), loaded)
            raise typer.Exit(code=2)
        settings = Settings(
            root=workspace.resolve(), workspace=loaded, profile="", transport="direct",
            gateway_url=None, keys={}, environ=os.environ,
            data_dir=probes.default_data_dir(os.environ),
        )  # fmt: skip
        report = calibration_report(event_store(settings, run_id(settings, run)).read(), rubrics)
        if json_output:
            typer.echo(json.dumps(report.model_dump(mode="json"), indent=2))
            return
        for line in report_lines(report):
            typer.echo(line)

    return app
