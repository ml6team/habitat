"""The `habitat` command line (design notes 003, 004, 005)."""

import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, NoReturn, cast

import httpx
import typer
import uvicorn
from habitat_core.allocation_experiment import AllocationArmReport
from habitat_core.events import Actor
from habitat_core.gateway import to_verify
from habitat_core.jsonl import Rejected
from habitat_core.problems import Problem
from habitat_core.workspace import TelemetryLinks, Workspace
from habitat_sdk.workspace import load_workspace

from habitat_control import __version__
from habitat_control.api import OrganisationView, create_app, organisation_view
from habitat_control.core.doctor import Needs, assess, needs_from_workspace, render_table
from habitat_control.ports import ArtefactStore, EventStore
from habitat_control.shell import gateway, probes, services
from habitat_control.shell.artefacts import FileArtefactStore
from habitat_control.shell.learners import RoundInterruptedError
from habitat_control.shell.runner import EpisodeError, Finished, Settings, run_episode, stores_of
from habitat_control.shell.store import StoreError, TrajectoryStore, load_log
from habitat_control.shell.stores import TRAJECTORIES, data_dir_of, run_archives
from habitat_control.shell.verification import read_map

if TYPE_CHECKING:
    from fastapi import FastAPI
    from habitat_core.events import Layer
    from habitat_core.improver_kinds import ImproverKind
    from habitat_core.jobs import Job
    from habitat_core.lab import LabSpec
    from habitat_core.organisation import Organisation
    from habitat_core.people import PeopleRouting
    from habitat_core.registry import Registry as RegistryState
    from habitat_core.verification_types import VerificationPolicy

    from habitat_control.ports import Stores
    from habitat_control.shell.adapter_desk import AdapterDesk

    _Declarations = tuple[
        OrganisationView | None,
        TelemetryLinks | None,
        VerificationPolicy | None,
        Organisation | None,
    ]
    from habitat_control.shell.meta import Learners
    from habitat_control.shell.orchestrator import Orchestrator

EX_TEMPFAIL = 75


def _failure_code(error: Exception) -> int:
    """75 when the failure says nothing about the work (B037.13, B072.3), so a job is
    interrupted and resumes."""
    if isinstance(error, services.ServicesDownError | RoundInterruptedError):
        return EX_TEMPFAIL
    return 1


app = typer.Typer(
    help=(
        "Habitat: a diagnostic toolkit for enterprise agentic deployments, "
        "built as an environment engineering lab."
    ),
    no_args_is_help=True,
)
gateway_app = typer.Typer(help="agentgateway configuration.", no_args_is_help=True)
splits_app = typer.Typer(help="Train, validation and sealed splits.", no_args_is_help=True)
baselines_app = typer.Typer(help="Baselines and the locked floor.", no_args_is_help=True)
app.add_typer(gateway_app, name="gateway")
app.add_typer(splits_app, name="splits")
app.add_typer(baselines_app, name="baselines")
environment_app = typer.Typer(
    help="Environment variants and curricula per department (design note 027).",
    no_args_is_help=True,
)
app.add_typer(environment_app, name="environment")
harness_app = typer.Typer(
    help="An agent's harness profile: show it, or propose one (design notes 041 and 042).",
    no_args_is_help=True,
)
app.add_typer(harness_app, name="harness")
improver_app = typer.Typer(
    help="Improver configs: show the active ones with their track records, or propose one "
    "(design notes 048 and 049).",
    no_args_is_help=True,
)
app.add_typer(improver_app, name="improver")
town_app = typer.Typer(
    help="The office floor: town days, score matrices, the live floor (notes 031 to 034).",
    no_args_is_help=True,
)
app.add_typer(town_app, name="town")

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]

DEFAULT_LOG = Path("fixtures/sample-run/events.jsonl")
DEFAULT_WEB = Path("web/out")


def _workspace_or_exit(path: Path) -> Workspace:
    result = load_workspace(path)
    if isinstance(result, tuple):
        for problem in result:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    return result


def _organisation_or_exit(path: Path) -> OrganisationView:
    from habitat_control.shell.declared import replay_organisation

    found = replay_organisation(path)
    if isinstance(found, tuple):
        for problem in found:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    return found


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(f"habitat {__version__}")


@app.command()
def doctor(
    json_output: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
    workspace: Annotated[Path | None, typer.Option(help="Check what this workspace needs.")] = None,
) -> None:
    """Say which profiles this machine can run, and why not."""
    needs = (
        needs_from_workspace(_workspace_or_exit(workspace), os.environ, probes.in_container())
        if workspace
        else Needs(profiles=None, ollama_models={})
    )
    collected = probes.collect(
        os.environ,
        cwd=Path.cwd(),
        data_dir=probes.default_data_dir(os.environ),
        servers=needs.server_urls,
    )
    report = assess(collected, needs)
    typer.echo(report.model_dump_json(indent=2) if json_output else render_table(report))
    raise typer.Exit(code=report.exit_code)


def replay_workspace(workspace: Path | None) -> "_Declarations":
    """What a replay reads of the workspace it is given: the organisation the page draws (note
    145 §2d), the telemetry links it names (note 039), its verification policy (a tool's
    title and kind) and the controls of its organisation document (whom an agent asks; note
    150 §6 and §9). A directory with only an `org.yaml` and `agents/` gives the first."""
    from habitat_control.shell.organisation import read_organisation
    from habitat_control.shell.verification import VerificationError, load_policy

    if workspace is None:
        return None, None, None, None
    organisation = _organisation_or_exit(workspace)
    links = controls = None
    constitution = workspace / "constitution"
    if (workspace / "habitat.yaml").is_file():
        loaded = _workspace_or_exit(workspace)
        links = loaded.telemetry.links
        constitution = workspace / loaded.habitat.constitution
        declared = read_organisation(workspace, loaded)
        if isinstance(declared, tuple):
            for problem in declared:
                typer.echo(problem.render(), err=True)
            raise typer.Exit(code=2)
        controls = declared
    try:
        policy = load_policy(constitution)
    except VerificationError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    return organisation, links, policy, controls


def replay_app(
    source: Path, *, web_dir: Path | None = None, workspace: Path | None = None
) -> "tuple[FastAPI, str]":
    """The app a replay serves, and a line saying what it holds (design note 150 §8).
    `source` is an export (a directory of format 1), a single run's directory, or a run's
    log as before. A directory is loaded into the in-memory stores, every log verified, and
    serves every read contract with `?run=` naming any run in it; it needs no database. An
    export without its spans answers `recorded: false`. Raises `typer.Exit(2)` with the
    reason for a source that does not load."""
    from habitat_control.shell.export import ExportError, load_export

    organisation, links, policy, controls = replay_workspace(workspace)
    if source.is_dir():
        try:
            held = load_export(source)
        except ExportError as error:
            typer.echo(f"refusing {source.name}: {error}", err=True)
            raise typer.Exit(code=2) from error
        runs = held.stores.runs.names()
        events = sum(len(log.read()) for run in runs if (log := held.stores.runs.log(run)))
        said = f"{len(runs)} runs, {events} events, " + (
            "with their recorded calls" if held.stores.recorded else "no recorded calls"
        )
        app_ = create_app(
            stores=held.stores,
            web_dir=web_dir,
            telemetry=links,
            organisation=organisation,
            policy=policy,
            controls=controls,
        )
        return app_, said
    # A log a person named, with the files beside it (note 057), is read as files on every
    # store: a replay needs no database (design note 150 §8).
    loaded = load_log(source)  # a named file, not the store
    if isinstance(loaded, Rejected):
        first = loaded.problems[0]
        typer.echo(f"refusing {source.name}: {first.render()}", err=True)
        raise typer.Exit(code=2)
    archives = source.parent / TRAJECTORIES
    store = TrajectoryStore(archives) if archives.is_dir() else None  # a named file, not the store
    # A run's artefacts sit in the data directory beside it; a shipped run (the sample run)
    # carries its own next to the log (note 057).
    shared = next(
        (
            d
            for d in (source.parent / "artefacts", source.parent.parent / "artefacts")
            if d.is_dir()
        ),
        None,
    )
    artefacts: ArtefactStore | None = None
    if shared is not None:
        artefacts = FileArtefactStore(shared)  # a named file, not the store
    served = loaded.state.run.run_id if loaded.state.run else None
    app_ = create_app(
        loaded.log,
        web_dir=web_dir,
        trajectories=store,
        artefacts=artefacts,
        telemetry=links,
        # Note 145 §3: the served run's map, written beside its log.
        verification=lambda name: read_map(source.parent) if name == served else None,
        organisation=organisation,
        policy=policy,
        controls=controls,
    )
    return app_, f"{len(loaded.log)} events, head {loaded.state.head[:12]}"


@app.command()
def replay(
    source: Annotated[
        Path,
        typer.Argument(
            help="An export (a directory of format 1), a run's directory, or a JSONL event log."
        ),
    ] = DEFAULT_LOG,
    speed: Annotated[float, typer.Option(min=0.01, max=1000)] = 8.0,
    host: str = "127.0.0.1",
    port: int = 8080,
    api_only: Annotated[
        bool, typer.Option("--api-only", help="Serve the API without the frontend.")
    ] = False,
    web_dir: Annotated[Path, typer.Option(help="Built frontend export.")] = DEFAULT_WEB,
    check_only: Annotated[
        bool, typer.Option("--check-only", help="Verify the logs, then exit.")
    ] = False,
    workspace: Annotated[
        Path | None,
        typer.Option(
            help="Workspace whose telemetry links the UI may show (note 039), whose "
            "organisation it draws (note 145) and whose verification policy titles the tools "
            "(note 150), or a directory with only an org.yaml and agents/."
        ),
    ] = None,
) -> None:
    """Serve a recorded run or an export read-only: no keys, no models, no database."""
    frontend = None if api_only or not (web_dir / "index.html").is_file() else web_dir
    app_, said = replay_app(source, web_dir=frontend, workspace=workspace)
    typer.echo(f"{said}, default speed {speed:g}x")
    if check_only:
        return
    if frontend is None and not api_only:
        typer.echo(f"no frontend at {web_dir}: serving the API only", err=True)
    uvicorn.run(app_, host=host, port=port, log_level="warning")


@app.command()
def capture(
    log: Annotated[Path, typer.Argument(help="JSONL event log to replay.")] = DEFAULT_LOG,
    web: Annotated[Path, typer.Option(help="The frontend's directory.")] = Path("web"),
    out: Annotated[Path | None, typer.Option(help="Where stills and video go.")] = None,
    workspace: Annotated[
        Path | None,
        typer.Option(help="The workspace whose organisation the replay serves; none: the run's."),
    ] = None,
) -> None:
    """Stills and a short video of a replay's map at 1280x720 and 1920x1080 (design notes 057
    and 146): the close-up, the whole floor and one still per key moment. Needs Node, the
    frontend's dependencies and its built export; no keys, no models."""
    runner = web / "node_modules" / ".bin" / "playwright"
    if not runner.exists():
        typer.echo("capture needs the frontend's dependencies: make web-install", err=True)
        raise typer.Exit(code=2)
    if not (web / "out" / "index.html").is_file():
        typer.echo("capture needs the built frontend: make web-build", err=True)
        raise typer.Exit(code=2)
    if not log.is_file():
        typer.echo(f"no event log at {log}", err=True)
        raise typer.Exit(code=2)
    env = {**os.environ, "HABITAT_CAPTURE_LOG": str(log.resolve())}
    if out is not None:
        env["HABITAT_CAPTURE_OUT"] = str(out.resolve())
    if workspace is not None:
        env["HABITAT_CAPTURE_WORKSPACE"] = str(workspace.resolve())
    command = [str(runner.resolve()), "test", "-c", "playwright.capture.config.ts"]
    code = subprocess.call(command, cwd=web, env=env)
    target = out or web / "test-results" / "capture"
    typer.echo(f"stills and video in {target}" if code == 0 else "capture failed", err=code != 0)
    raise typer.Exit(code=code)


@gateway_app.command("render")
def gateway_render(
    workspace: Annotated[Path, typer.Option(help="Workspace directory.")],
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local",
    run: Annotated[str, typer.Option(help="Run id, recorded in key metadata.")] = "dev",
    out: Annotated[Path, typer.Option(help="Configuration file to write.")] = Path(
        "runs/dev/gateway/config.yaml"
    ),
    keys_out: Annotated[
        Path | None, typer.Option(help="Keys file; default: keys.json next to --out.")
    ] = None,
    hours: Annotated[int, typer.Option(min=1, max=168, help="Key lifetime.")] = 24,
    canary_file: Annotated[
        Path | None,
        typer.Option(help="The planted key canary (note 078); rendered only as its hash."),
    ] = None,
) -> None:
    """Generate per-role keys and write agentgateway's configuration for one run. Tools are
    granted exactly as the constitution's tool lock names them (note 076)."""
    loaded = _workspace_or_exit(workspace)
    lock = gateway.read_tool_lock(workspace, loaded)
    canary = canary_file.read_text(encoding="utf-8").strip() if canary_file else None
    if canary_file is not None and not canary:
        typer.echo(f"{canary_file}: the key canary file is empty", err=True)
        raise typer.Exit(code=2)
    keys = gateway.generate_keys(loaded)
    result = (
        lock
        if isinstance(lock, tuple)
        else gateway.build_plan(
            loaded,
            profile=profile,
            run=run,
            keys=keys,
            environ=os.environ,
            lifetime=timedelta(hours=hours),
            now=datetime.now(UTC),
            tools=lock,
            canary=canary,
        )
    )
    if isinstance(result, tuple):
        for problem in result:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    gateway.write(result, keys, out, keys_out or out.with_name("keys.json"))
    key_count = len(result.model_keys) + len(result.tool_keys)
    typer.echo(f"wrote {out} ({len(result.routes)} models, {key_count} keys)")
    # Design note 070: routes that must be verified before they are used (M2b).
    for role, reason in to_verify(result):
        typer.echo(f"to verify: {role}: {reason}")


def _data_dir() -> Path:
    return probes.default_data_dir(os.environ)


def build_stores(environ: Mapping[str, str] | None = None) -> "Stores":
    """The record's stores from the setting `HABITAT_STORE` (design note 150 §8), as
    `shell.stores.stores_at` chooses them at the data directory: `postgres`, the default, is
    the database at `HABITAT_DATABASE_URL`, which refuses with its reason (`StoreError`) when
    it cannot be reached or its schema is not the one expected, and writes nothing to disk in
    its place (B150.7); `files` is the data directory as before. A store it does not know
    exits 2 with the reason."""
    from habitat_control.shell.stores import FILES, POSTGRES, store_kind, stores_at

    settings: Mapping[str, str] = os.environ if environ is None else environ
    try:
        return stores_at(probes.default_data_dir(settings), settings)
    except StoreError as error:
        if store_kind(settings) in (FILES, POSTGRES):
            raise
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error


def _record_configured(environ: Mapping[str, str]) -> bool:
    """Whether the record has a store to read: a database's address, or the file store named
    (design note 169: `--report` reads a harness experiment from it)."""
    from habitat_control.shell.stores import FILES, store_kind

    return bool(environ.get("HABITAT_DATABASE_URL")) or store_kind(environ) == FILES


def _grader(arguments: list[str]) -> int:
    """Run a grader command in the grader's own environment (design note 017)."""
    root = services.repo_root()
    env = {
        **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
        "PYTHON_DOTENV_DISABLED": "1",
        "LITELLM_LOCAL_MODEL_COST_MAP": "True",
        "PYTHONHASHSEED": services.HASH_SEED,
    }
    vendored = root / ".vendor" / "tau2-bench" / "data"
    if "TAU2_DATA_DIR" not in env and vendored.is_dir():
        env["TAU2_DATA_DIR"] = str(vendored)
    command = [
        "uv",
        "run",
        "--frozen",
        "--project",
        str(root / "apps" / "grader"),
        "python",
        "-m",
        "habitat_grader",
        *arguments,
    ]
    with subprocess.Popen(
        command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as process:
        for line in process.stdout or ():
            typer.echo(line.rstrip("\n"))
        return process.wait()


@app.command()
def init(directory: Annotated[Path, typer.Argument(help="An empty or new directory.")]) -> None:
    """Write a starting workspace on the example library pack (design note 017)."""
    from habitat_control.core.scaffold import scaffold

    if directory.exists() and any(directory.iterdir()):
        typer.echo(f"refusing: {directory} is not empty", err=True)
        raise typer.Exit(code=2)
    root = services.repo_root()
    templates_dir = root / "templates" / "scaffold"
    templates = {
        str(p.relative_to(templates_dir)): p.read_text(encoding="utf-8")
        for p in sorted(templates_dir.rglob("*"))
        if p.is_file()
    }
    target = directory.resolve()
    pack = os.path.relpath(root / "packs" / "mcp_sqlite_example", target)
    for path, text in scaffold(templates, pack, target.name).items():
        destination = target / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
    typer.echo(f"wrote a workspace in {directory}. Next: draw its locks and validate it:")
    typer.echo(f"  habitat splits draw --workspace {directory}")
    typer.echo(f"  habitat baselines lock --workspace {directory}")
    typer.echo(f"  habitat tools lock --workspace {directory}")
    typer.echo(f"  habitat validate {directory}")


@app.command()
def up(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    exposed_components: Annotated[
        bool,
        typer.Option(
            "--exposed-components",
            help="Let environment components' writes land (principle 2's exposed arm only).",
        ),
    ] = False,
) -> None:
    """Start the sandbox runner, the env runtime, the rollout worker and the grader."""
    loaded = _workspace_or_exit(workspace)
    # Design note 052: the sandbox runner mounts the workspace's plugin suites read-only.
    suites = workspace.resolve() / loaded.habitat.constitution / "plugins"
    try:
        registry = services.start(
            workspace.resolve(), _data_dir(), os.environ, exposed=exposed_components,
            suites=suites,
        )  # fmt: skip
    except services.ServiceError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    for name, service in registry.services.items():
        typer.echo(f"{name:8} {service.url}")


@app.command()
def down() -> None:
    """Stop the services `habitat up` started."""
    stopped = services.stop(_data_dir())
    typer.echo(f"stopped {', '.join(stopped)}" if stopped else "nothing was running")


@app.command()
def validate(
    workspace: Annotated[Path, typer.Argument(help="Workspace directory.")] = Path(
        "examples/commerce-demo"
    ),
    department: Annotated[str | None, typer.Option(help="Only this department.")] = None,
) -> None:
    """Check the manifests, then run the grader tests (design note 017)."""
    from habitat_sdk.packs import check_manifests

    loaded = _workspace_or_exit(workspace)
    problems = check_manifests(workspace.resolve(), loaded)
    if problems:
        for problem in problems:
            typer.echo(problem.render(), err=True)
        typer.echo("FAIL  manifests")
        raise typer.Exit(code=2)
    typer.echo("ok    manifests")
    _validate_envelope(workspace.resolve() / loaded.habitat.constitution)
    _validate_people(workspace.resolve() / loaded.habitat.constitution)
    _validate_verification(workspace.resolve() / loaded.habitat.constitution)
    check_or_exit(workspace.resolve(), loaded)  # design note 079: the rubric judges
    personas_check_or_exit(workspace.resolve(), loaded)  # design note 084: the personas
    _validate_survey(workspace.resolve(), loaded)  # design note 175: the customer's survey
    arguments = ["validate", "--workspace", str(workspace.resolve())]
    code = _grader([*arguments, "--department", department] if department else arguments)
    raise typer.Exit(code=code)


def _validate_survey(root: Path, workspace: Workspace) -> None:
    """B175.8: `constitution/survey.yaml`, when present, parses and names a declared
    `customer.*` role with the two standard scales; otherwise validation stops, naming it."""
    from habitat_control.shell.survey import check_lines

    ok, lines = check_lines(root, workspace)
    for line in lines:
        typer.echo(line, err=not ok and not line.startswith("FAIL"))
    if not ok:
        raise typer.Exit(code=2)


def _validate_envelope(constitution: Path) -> None:
    """B040.3: the envelope is a typed constitution file; any unknown layer, field or value
    stops validation before the grader tests, naming the file and the field."""
    import yaml
    from habitat_core.envelope import ENVELOPE_FILE, EnvelopePolicy
    from pydantic import ValidationError

    path = constitution / ENVELOPE_FILE
    if not path.is_file():
        typer.echo(f"ok    envelope (no {ENVELOPE_FILE}: the defaults of design note 040 apply)")
        return
    try:
        EnvelopePolicy.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (ValidationError, yaml.YAMLError) as error:
        details = (
            [
                f"{ENVELOPE_FILE}: {'.'.join(str(p) for p in item['loc'])}: {item['msg']}"
                for item in error.errors(include_input=False, include_url=False)
            ]
            if isinstance(error, ValidationError)
            else [f"{ENVELOPE_FILE}: {error}"]
        )
        for line in details:
            typer.echo(line, err=True)
        typer.echo("FAIL  envelope")
        raise typer.Exit(code=2) from error
    typer.echo("ok    envelope")


def _validate_verification(constitution: Path) -> None:
    """B145.19: every tool of the tool lock has a decision kind and a risk class in
    `verification.yaml`; a workspace without the file validates as before."""
    from habitat_control.shell.verification import validation

    line, problems = validation(constitution)
    for problem in problems:
        typer.echo(problem.render(), err=True)
    typer.echo(line)
    if problems:
        raise typer.Exit(code=2)


def _validate_people(constitution: Path) -> None:
    """Note 061: the routing rules are a typed constitution file; B059.9: graders and sealed
    tasks recorded as drafted by anyone but a person fail on origination."""
    from habitat_core.people import PEOPLE_FILE, origination_problems

    from habitat_control.shell.people import RoutingError, load_routing

    try:
        routing = load_routing(constitution)
    except RoutingError as error:
        typer.echo(str(error), err=True)
        typer.echo("FAIL  people")
        raise typer.Exit(code=2) from error
    found = (constitution / PEOPLE_FILE).is_file()
    typer.echo("ok    people" if found else f"ok    people (no {PEOPLE_FILE}: real people only)")
    problems = origination_problems(routing)
    if problems:
        for problem in problems:
            typer.echo(problem.render(), err=True)
        typer.echo("FAIL  origination")
        raise typer.Exit(code=2)
    typer.echo("ok    origination: graders and sealed tasks drafted by people")


@splits_app.command("draw")
def splits_draw(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Draw constitution/splits.lock.json from constitution/splits.yaml."""
    _workspace_or_exit(workspace)
    raise typer.Exit(code=_grader(["splits", "draw", "--workspace", str(workspace.resolve())]))


@baselines_app.command("lock")
def baselines_lock(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Lock which tasks each baseline passes into constitution/baselines.lock.json."""
    _workspace_or_exit(workspace)
    raise typer.Exit(code=_grader(["baselines", "lock", "--workspace", str(workspace.resolve())]))


def _settings(workspace: Path, profile: str, direct: bool) -> Settings:
    loaded = _workspace_or_exit(workspace)
    gateway_url = os.environ.get("HABITAT_GATEWAY_URL")
    if not direct and not gateway_url:
        typer.echo(
            "no gateway: set HABITAT_GATEWAY_URL, or pass --direct to call the models "
            "without the gateway (development only; the episode is recorded as ungoverned)",
            err=True,
        )
        raise typer.Exit(code=2)
    _refuse_another_profile(profile, direct)
    keys_file = _data_dir() / "dev" / "gateway" / "keys.json"
    stored: dict[str, object] = (
        json.loads(keys_file.read_text(encoding="utf-8"))
        if keys_file.is_file() and not direct
        else {}
    )
    keys = {str(name): str(key) for name, key in stored.items()}
    return settings_with_judges(
        Settings(
            root=workspace.resolve(),
            workspace=loaded,
            profile=profile,
            transport="direct" if direct else "gateway",
            gateway_url=gateway_url,
            keys=keys,
            environ=os.environ,
            data_dir=_data_dir(),
            gateway_mcp_url=os.environ.get("HABITAT_GATEWAY_MCP_URL"),
        )
    )


def _refuse_another_profile(profile: str, direct: bool) -> None:
    """In the stack, a command on the gateway's models under another profile than the one
    the gateway was rendered for exits before any model call (note 101)."""
    refused = gateway.stack_profile_problem(
        profile, direct=direct, environ=os.environ, data_dir=_data_dir()
    )
    if refused:
        typer.echo(refused, err=True)
        raise typer.Exit(code=2)


def _run_id(settings: Settings, run: str | None) -> str:
    """The run to record in: `--run`, or the workspace's own run (design note 020)."""
    return run or settings.workspace.habitat.name


def _report(done: Finished) -> None:
    report = done.report
    seat = "governed" if done.governed else "ungoverned (direct to the models)"
    typer.echo(
        f"{done.plan.department} task {done.plan.task_id} · agent {done.plan.agent} · {seat}"
    )
    typer.echo(f"outcome:     {report.outcome} (termination: {done.record.termination})")
    if report.alarm is not None:
        typer.echo(f"alarm:       {report.alarm.reason}")
    if report.verdict is not None:
        for check in report.verdict.checks:
            detail = f" ({check.detail})" if check.detail else ""
            typer.echo(f"gated:       {check.name} {'pass' if check.passed else 'fail'}{detail}")
    for check in report.reported:
        typer.echo(f"reported:    {check.name} {'pass' if check.passed else 'fail'}")
    if report.reason:
        typer.echo(f"note:        {report.reason}")
    if done.summary is not None:
        typer.echo(f"agent:       {done.summary.steps} steps, {done.summary.tool_calls} tool calls")
        if done.summary.error:
            typer.echo(f"error:       {done.summary.error}")
        for usage in done.summary.usage:
            typer.echo(
                f"tokens:      {usage.role}: {usage.calls} calls, "
                f"{usage.input_tokens:,} in, {usage.output_tokens:,} out"
            )
    if done.baselines:
        floor = ", ".join(f"{b.baseline} {b.outcome}" for b in done.baselines)
        typer.echo(f"baselines:   {floor}")
    typer.echo(f"recorded:    run {done.run}, trajectory {done.trajectory}")


@app.command()
def episode(
    department: Annotated[str, typer.Option(help="Department id from org.yaml.")],
    task: Annotated[str, typer.Option(help="Task id (train or validation).")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    agent: Annotated[
        str | None, typer.Option(help="Agent id; default: first with the badge.")
    ] = None,
    seed: int = 0,
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local",
    direct: Annotated[
        bool, typer.Option("--direct", help="Call models without the gateway.")
    ] = False,
    run: Annotated[
        str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
    ] = None,
    counterpart: Annotated[str, typer.Option(help="simulator, replay or none.")] = "simulator",
) -> None:
    """Run one episode with a simulated customer, grade it, and record it."""
    settings = _settings(workspace, profile, direct)
    try:
        registry = services.require(settings.data_dir)
        done = run_episode(
            settings,
            registry,
            department=department,
            task_id=task,
            agent=agent,
            seed=seed,
            run_id=_run_id(settings, run),
            counterpart=counterpart,
        )
    except (services.ServiceError, EpisodeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    _report(done)


@app.command()
def journey(
    journey_id: Annotated[
        str | None,
        typer.Option("--journey", help="A journey id; default: the environment's first."),
    ] = None,
    environment: Annotated[
        str, typer.Option(help="The environment whose journey to play.")
    ] = "commerce-demo",
    company: Annotated[
        list[str] | None,
        typer.Option(help="company=agent, repeatable; default: the environment's agents."),
    ] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    seed: int = 0,
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local",
    direct: Annotated[
        bool, typer.Option("--direct", help="Call models without the gateway.")
    ] = False,
    run: Annotated[
        str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
    ] = None,
) -> None:
    """Play one journey visit by visit (design note 127), grade and record it."""
    from habitat_control.shell.journeys import fetch_journey, run_journey

    settings = _settings(workspace, profile, direct)
    found = next((e for e in settings.workspace.org.environments if e.id == environment), None)
    if found is None or found.process is None:
        typer.echo(f"no environment {environment!r} with journeys in org.yaml", err=True)
        raise typer.Exit(code=2)
    agents = {**found.agents, **dict(pair.split("=", 1) for pair in company or ())}

    def client() -> httpx.Client:
        return httpx.Client(timeout=600)

    try:
        registry = services.require(settings.data_dir)
        if journey_id is None:
            with client() as http:
                url = f"{registry.services['env'].url}/departments/{found.process}/journeys/listing"
                listed = http.get(url)
                listed.raise_for_status()
                journey_id = str(listed.json()["tasks"][0]["id"])
        spec = fetch_journey(registry, found.process, journey_id, client)
        done = run_journey(
            settings, registry, spec, agents, run_id=_run_id(settings, run), seed=seed
        )
    except (services.ServiceError, EpisodeError, httpx.HTTPError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    typer.echo(f"journey {spec.id}: {done.outcome}")
    for step, finished, note in zip(spec.steps, done.steps, done.notes, strict=True):
        typer.echo(f"  {step.company} ({agents[step.company]}): {finished.report.outcome}")
        if note:
            typer.echo(f"    note: {note}")


def _refused(problems: "tuple[Problem, ...]") -> NoReturn:
    for problem in problems:
        typer.echo(problem.render(), err=True)
    raise typer.Exit(code=1)


@app.command("serve-plan")
def serve_plan(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: Annotated[
        str | None,
        typer.Option(help="Profile in models.yaml (default: the experiment's, else local_fast)."),
    ] = None,
    option: Annotated[
        str | None, typer.Option(help="A model option of the profile, for the agent's modules.")
    ] = None,
    env: Annotated[
        bool, typer.Option("--env", help="Print only NAME=value lines for the Ollama server.")
    ] = False,
    commands: Annotated[
        bool,
        typer.Option(
            "--commands",
            "--llama",
            help="Print the command of each server the profile or experiment reaches.",
        ),
    ] = False,
    script: Annotated[
        bool,
        typer.Option("--script", help="Print the workstation's bring-up script for the servers."),
    ] = False,
    tunnel: Annotated[
        str | None, typer.Option(help="Print the ssh tunnel to this host for the server ports.")
    ] = None,
    experiment: Annotated[
        str | None,
        typer.Option(help="Plan the servers this experiment calls (constitution/experiments)."),
    ] = None,
) -> None:
    """The sequences each model needs and the local server's settings (design note 124 §1);
    the servers' commands, their bring-up and the tunnel (amendment §3)."""
    from habitat_core.serving import (
        ServingPlan,
        bring_up_script,
        llama_server_args,
        ollama_env,
        server_settings,
        serving_plan,
        tunnel_command,
    )

    from habitat_control import serve_cli

    found = _workspace_or_exit(workspace)
    if commands or script or tunnel or experiment:
        planned = serve_cli.plans(found, workspace, profile, experiment)
        if not isinstance(planned, serve_cli.Planned):
            _refused(planned)
        chosen = planned.plans
        if tunnel:
            typer.echo(" ".join(tunnel_command(tunnel, serve_cli.ports(found, chosen))))
            return
        if script:
            servers = serve_cli.servers(found, chosen)
            if isinstance(servers, tuple):
                _refused(servers)
            if not servers:
                typer.echo("the plan reaches no vLLM server: nothing to bring up", err=True)
                raise typer.Exit(code=1)
            typer.echo(bring_up_script(servers), nl=False)
            return
        lines = serve_cli.command_lines(found, chosen)
        if isinstance(lines, tuple):
            _refused(lines)
        for line in lines:
            typer.echo(line)
        return
    profile = profile or "local_fast"
    plan = serving_plan(found.models, found.agents, profile, option)
    if not isinstance(plan, ServingPlan):
        for problem in plan:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=1)
    settings = server_settings(plan)
    local = [s for s in settings if found.models.backends[s.backend].kind == "ollama"]
    if env:
        for setting in local:
            for name, value in ollama_env(setting).items():
                typer.echo(f"{name}={value}")
        return
    label = f"{profile}" + (f" with option {option}" if option else "")
    typer.echo(f"Serving plan for {label}")
    for need in plan.needs:
        typer.echo(
            f"  {need.backend} {need.model}: {need.need} sequences ({', '.join(need.roles)})"
        )
    for setting in settings:
        declared = found.models.backends[setting.backend].server
        held = (
            f"declares {declared.parallel} and {declared.loaded}"
            if declared and declared.parallel
            else "sized by the concurrent plan (serve-plan --commands)"
            if declared
            else "declares none"
        )
        typer.echo(
            f"{setting.backend}: {setting.parallel} sequences per model, {setting.loaded} "
            f"models loaded ({held})"
        )
        if setting in local:
            typer.echo("  Ollama: " + " ".join(f"{k}={v}" for k, v in ollama_env(setting).items()))
        on_it = [r for r in found.models.profiles[profile].values() if r.backend == setting.backend]
        windows = [r.context_window for r in on_it if r.context_window]
        if windows and not found.models.vllm_backend(setting.backend):
            off = all(r.reasoning_effort == "none" for r in on_it)
            flags = llama_server_args(setting, max(windows), thinking_off=off)
            typer.echo("  llama-server: " + " ".join(flags))


@app.command()
def dev(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local_fast",
    option: Annotated[
        list[str] | None,
        typer.Option(help="A model option to play the panel on; repeat for the bake-off."),
    ] = None,
    direct: Annotated[
        bool, typer.Option("--direct", help="Call models without the gateway.")
    ] = False,
) -> None:
    """Play the dev panel once per option against its time budget; exits 3 over the budget
    (design note 124 §4). A dev check, never a result."""
    from habitat_control.shell.dev import DevRefusedError, dev_exit_code, run_dev

    settings = _settings(workspace, profile, direct)
    try:
        registry = services.require(settings.data_dir)
        ran = run_dev(
            settings, registry, options=tuple(option or ()),
            progress=lambda line: typer.echo(line, err=True),
        )  # fmt: skip
    except (services.ServiceError, EpisodeError, DevRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    typer.echo(ran.text)
    raise typer.Exit(code=dev_exit_code(ran.report))


@app.command("dev-panel")
def dev_panel(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    seed: int = 0,
    size: Annotated[int, typer.Option(help="Episodes, 8 to 10.")] = 9,
    write: Annotated[
        bool, typer.Option("--write", help="Write constitution/dev-panel.yaml (a person's file).")
    ] = False,
) -> None:
    """Draw a dev panel of train tasks, two or three per department (design note 124 §3)."""
    import yaml
    from habitat_core.dev import draw_dev_panel
    from habitat_core.splits import SplitLock
    from habitat_core.workspace import process_departments

    found = _workspace_or_exit(workspace)
    folder = workspace / found.habitat.constitution
    lock = SplitLock.model_validate_json((folder / "splits.lock.json").read_text("utf-8"))
    skip = process_departments(found.org)
    text = yaml.safe_dump(
        draw_dev_panel(lock, seed=seed, size=size, skip=skip).model_dump(mode="json")
    )
    if not write:
        typer.echo(text)
        return
    (folder / "dev-panel.yaml").write_text(text, encoding="utf-8")
    typer.echo(f"wrote {folder / 'dev-panel.yaml'}; a person reviews and owns it from now on")


@app.command("lab-runner-bridge")
def lab_runner_bridge(
    harness: Annotated[
        str, typer.Option(help="The local agent harness: claude_code, codex or cursor.")
    ] = "claude_code",
    host: Annotated[
        str,
        typer.Option(help="The address to bind; on Linux, the address the containers reach."),
    ] = "127.0.0.1",
    port: int = 8290,
    concurrency: Annotated[int, typer.Option(help="Harness calls at a time.")] = 2,
    effort: Annotated[
        str | None,
        typer.Option(help="Claude Code's effort level: low, medium, high, xhigh or max."),
    ] = None,
) -> None:
    """Serve a local agent harness as the lab runner model's endpoint (design note 142 §3).
    Runs on the host, with the harness's own login; leave it running for the run."""
    from habitat_control.shell.lab_runner_bridge import HarnessMissingError, create_bridge

    if harness not in ("claude_code", "codex", "cursor"):
        typer.echo(f"no harness {harness!r}: name claude_code, codex or cursor", err=True)
        raise typer.Exit(code=2)
    if effort is not None and effort not in ("low", "medium", "high", "xhigh", "max"):
        typer.echo(f"no effort {effort!r}: name low, medium, high, xhigh or max", err=True)
        raise typer.Exit(code=2)
    try:
        bridge = create_bridge(harness, concurrency=concurrency, effort=effort)
    except HarnessMissingError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    typer.echo(f"the {harness} harness answers at http://{host}:{port}/v1", err=True)
    uvicorn.run(bridge, host=host, port=port, log_level="warning")


@app.command()
def play(
    department: Annotated[str, typer.Option(help="Department id from org.yaml.")],
    task: Annotated[str, typer.Option(help="Task id (train or validation).")],
    seat: Annotated[str, typer.Option("--as", help="customer or agent.")] = "customer",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    agent: Annotated[str | None, typer.Option(help="The agent you talk to, as customer.")] = None,
    seed: int = 0,
    profile: Annotated[str, typer.Option(help="Profile in models.yaml.")] = "local",
    direct: Annotated[
        bool, typer.Option("--direct", help="Call models without the gateway.")
    ] = False,
    run: Annotated[
        str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
    ] = None,
) -> None:
    """Play the customer or the agent yourself; the episode is graded and recorded."""

    from habitat_control.core.episode import plan_episode
    from habitat_control.shell.play import as_agent, as_customer
    from habitat_control.shell.runner import (
        ensure_run,
        resolve_context,
        resolve_harness,
        rollout_agent,
    )

    if seat not in ("customer", "agent"):
        typer.echo("--as takes customer or agent", err=True)
        raise typer.Exit(code=2)
    settings = _settings(workspace, profile, direct)
    try:
        registry = services.require(settings.data_dir)
        if seat == "agent":
            act = as_agent(registry, department, input, typer.echo)
            counterpart, chosen = "simulator", None
        else:
            plan = plan_episode(settings.workspace, department, task, agent)
            if isinstance(plan, Problem):
                raise EpisodeError(plan.render())
            store = ensure_run(settings, _run_id(settings, run), seed)
            with httpx.Client(timeout=httpx.Timeout(600, connect=10)) as http:
                context = resolve_context(settings, registry, store, plan.agent, http)
                harness = resolve_harness(settings, registry, store, plan.agent, http)
            rollout = rollout_agent(settings, registry, plan, context, profile=harness)
            act = as_customer(registry, rollout, input, typer.echo)
            counterpart, chosen = "human", plan.agent
        done = run_episode(
            settings,
            registry,
            department=department,
            task_id=task,
            agent=chosen,
            seed=seed,
            run_id=_run_id(settings, run),
            counterpart=counterpart,
            play=act,
            human_seat=seat,
        )
    except (services.ServiceError, EpisodeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    _report(done)


# --- Phase 2: the registry, the gate, learning rounds, experiments --------------------------

ProfileOption = Annotated[str, typer.Option(help="Profile in models.yaml.")]
DirectOption = Annotated[bool, typer.Option("--direct", help="Call models without the gateway.")]
RunOption = Annotated[
    str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
]


def _short(artefact: str | None) -> str:
    return artefact.removeprefix("sha256:")[:12] if artefact else "-"


# The layers an agent holds artefacts on (design note 040); note 121 removed the owned model's.
LAYERS = ("context", "harness")
# Design note 048: improver configs sit on a layer of their own, the kind in the agent field.
GATED_LAYERS = (*LAYERS, "improver")
LayerOption = Annotated[
    str,
    typer.Option(help="The layer: context, harness or improver (notes 040 and 048)."),
]
KindOption = Annotated[
    str | None, typer.Option(help="Improver layer: the improver kind, such as gepa (note 048).")
]


def _layer_or_exit(layer: str) -> "Layer":
    if layer not in GATED_LAYERS:
        typer.echo(f"unknown layer {layer!r}: one of {', '.join(GATED_LAYERS)}", err=True)
        raise typer.Exit(code=2)
    return layer  # type: ignore[return-value]


def _kind_or_exit(kind: str | None) -> "ImproverKind":
    from habitat_core.improver_kinds import IMPROVER_KINDS

    if kind not in IMPROVER_KINDS:
        typer.echo(
            f"name the improver kind with --kind: one of {', '.join(IMPROVER_KINDS)}", err=True
        )
        raise typer.Exit(code=2)
    return kind  # type: ignore[return-value]


def _owner_or_exit(layer: str, agent: str | None, kind: str | None) -> str:
    """Whose artefact a command acts on: the agent, or on the improver layer the kind."""
    if layer == "improver":
        return _kind_or_exit(kind or agent)
    if agent is None:
        typer.echo("name the agent with --agent", err=True)
        raise typer.Exit(code=2)
    return agent


@app.command("registry")
def registry_command(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    agent: Annotated[str | None, typer.Option(help="Only this agent.")] = None,
    run: RunOption = None,
) -> None:
    """Show each agent's active artefact per layer, its candidates and the gate's decisions."""
    from habitat_core.registry import registry

    from habitat_control.shell.runner import event_store

    loaded = _workspace_or_exit(workspace)
    run_id = run or loaded.habitat.name
    found = registry(event_store(_settings(workspace, "local", True), run_id).read())
    agent_rows = [*found.active, *found.candidates]
    agents = (
        [agent] if agent else sorted({row.agent for row in agent_rows if row.layer != "improver"})
    )
    if not agents:
        typer.echo(f"run {run_id}: no artefacts yet; the first episode of an agent seeds them")
    _print_improvers(found)
    for name in agents:
        actives = {a.layer: a.artefact for a in found.active if a.agent == name}
        typer.echo(
            f"{name}: "
            + ", ".join(f"active {layer} {_short(actives.get(layer))}" for layer in LAYERS)
        )
        for c in (c for c in found.candidates if c.agent == name):
            scores = [
                f"{e.split} proxy {e.proxy:.2f} verified {e.verified:.2f} ({e.episodes})"
                + (f" {e.tokens:,.0f} tokens" if e.tokens is not None else "")
                for e in found.evaluations
                if e.artefact == c.candidate and e.agent == name
            ]
            line = (
                f"  {c.layer:8} {_short(c.candidate)} {c.status:11} {c.improver:17} "
                f"from {_short(c.parent)}"
            )
            typer.echo(line + (f"  {'; '.join(scores)}" if scores else ""))
        for d in (d for d in found.decisions if d.agent == name):
            typer.echo(
                f"  gate seq {d.seq}: {d.layer} {d.outcome} {_short(d.candidate)} ({d.mode})"
            )


def _print_improvers(found: "RegistryState") -> None:
    """The improver layer (note 048): each kind's active config and its candidates."""
    from habitat_core.meta import track_record

    actives = {a.agent: a.artefact for a in found.active if a.layer == "improver"}
    if not actives:
        return
    typer.echo("improvers: " + ", ".join(f"{k} {_short(v)}" for k, v in sorted(actives.items())))
    for c in (c for c in found.candidates if c.layer == "improver"):
        record = track_record(found, c.candidate)
        typer.echo(
            f"  {c.agent:17} {_short(c.candidate)} {c.status:11} {c.improver:6} "
            f"from {_short(c.parent)}  direct {record.direct if record.direct is not None else '-'}"
            f" over {record.probes} probes"
        )
    for d in (d for d in found.decisions if d.layer == "improver"):
        typer.echo(f"  gate seq {d.seq}: improver {d.agent} {d.outcome} {_short(d.candidate)}")


@app.command()
def rollback(
    agent: Annotated[str | None, typer.Option(help="The agent to roll back.")] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    to: Annotated[str | None, typer.Option(help="An earlier promoted artefact id.")] = None,
    reason: Annotated[str, typer.Option(help="Why, for the log.")] = "rolled back by a person",
    layer: LayerOption = "context",
    kind: KindOption = None,
    run: RunOption = None,
) -> None:
    """Repoint an agent's active artefact of one layer to an earlier promoted one (notes 020
    and 040), or a kind's active improver config (`--layer improver --kind K`, note 048); the
    other layers stay as they are."""
    from habitat_control.shell.contexts import operator, roll_back

    chosen_layer = _layer_or_exit(layer)
    owner = _owner_or_exit(chosen_layer, agent, kind)
    settings = _settings(workspace, "local", True)
    try:
        undone, restored = roll_back(
            settings, _run_id(settings, run), owner, to=to, reason=reason, actor=operator(),
            layer=chosen_layer,
        )  # fmt: skip
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"{owner} ({chosen_layer}): {_short(undone)} -> {_short(restored)}")


def _ask_person(decision: object) -> bool | None:
    from habitat_core.gate import Decision

    assert isinstance(decision, Decision)
    for reason in decision.reasons:
        typer.echo(f"  {reason.verdict:6} {reason.rule:10} {reason.text}")
    return typer.confirm(f"The gate says {decision.outcome}. Promote?", default=False)


@app.command()
def gate(
    agent: Annotated[str | None, typer.Option(help="The agent whose candidate is gated.")] = None,
    candidate: Annotated[
        str | None,
        typer.Option(help="Candidate artefact id; default: the newest proposed on the layer."),
    ] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    layer: LayerOption = "context",
    full: Annotated[
        bool, typer.Option("--full", help="Run the sealed set even when validation rejects.")
    ] = False,
    approve: Annotated[bool, typer.Option("--approve", help="Answer yes for the person.")] = False,
    decline: Annotated[bool, typer.Option("--decline", help="Answer no for the person.")] = False,
    defer: Annotated[
        bool,
        typer.Option(
            "--defer", help="Leave the decision for `habitat approve` or `habitat decline`."
        ),
    ] = False,
    kind: KindOption = None,
    probe_agent: Annotated[
        str | None, typer.Option(help="Improver layer: the agent the probe rounds run.")
    ] = None,
    probe_kind: Annotated[
        str | None, typer.Option(help="Improver layer, kind meta: the level-1 kind probed.")
    ] = None,
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    run: RunOption = None,
) -> None:
    """Decide on a candidate of one layer: validation, then the sealed set in the grader
    (notes 021 and 040). The arms differ only in that layer; the improver layer's evidence is
    probe rounds on fresh seeds for a probe agent (note 050)."""
    from habitat_core.registry import registry

    from habitat_control.shell.contexts import operator
    from habitat_control.shell.gate import GateRefusedError, run_gate
    from habitat_control.shell.runner import event_store

    chosen_layer = _layer_or_exit(layer)
    owner = _owner_or_exit(chosen_layer, agent, kind)
    settings = _settings(workspace, profile, direct)
    run_id = _run_id(settings, run)
    chosen = candidate
    mine = [
        c
        for c in registry(event_store(settings, run_id).read()).candidates
        if (c.agent, c.layer) == (owner, chosen_layer)
    ]
    if chosen is None:
        if not mine:
            typer.echo(
                f"no {chosen_layer} candidate proposed for {owner} in run {run_id}", err=True
            )
            raise typer.Exit(code=1)
        chosen = mine[-1].candidate
    elif not chosen.startswith("sha256:"):
        matches = [
            c.candidate for c in mine if c.candidate.removeprefix("sha256:").startswith(chosen)
        ]
        chosen = matches[-1] if matches else chosen

    def answer(decision: object) -> bool | None:
        if defer:
            return None  # no terminal: a person answers later, through the requests queue
        return True if approve else False if decline else _ask_person(decision)

    if chosen_layer == "improver":
        _meta_gate(
            settings, run_id, kind=owner, candidate=chosen, probe_agent=probe_agent,
            probe_kind=probe_kind, answer=answer,
        )  # fmt: skip
        return
    assert agent is not None
    try:
        services_ = services.require(settings.data_dir)
        result = run_gate(
            settings, services_, agent=agent, candidate=chosen, run_id=run_id,
            approve=answer, person=operator(), layer=chosen_layer, full=full,
            progress=typer.echo,
        )  # fmt: skip
    except (services.ServiceError, EpisodeError, GateRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    typer.echo(
        f"gate ({chosen_layer}): {result.decision.outcome} {_short(chosen)} (seq {result.seq})"
    )
    for reason in result.decision.reasons:
        typer.echo(f"  {reason.verdict:6} {reason.rule:10} {reason.text}")
    if result.promoted:
        typer.echo(f"promoted: {_short(chosen)} is now {agent}'s active {chosen_layer}")
    elif result.declined:
        typer.echo(f"declined: the active {chosen_layer} is unchanged")
    elif result.decision.outcome in ("promote", "hold"):
        typer.echo(
            f"waits for a person: habitat approve --agent {agent} --layer {chosen_layer} "
            f"--decision {result.seq} (or habitat decline)"
        )


def _answer_decision(
    approve: bool,
    agent: str,
    layer: str,
    decision: int | None,
    reason: str,
    workspace: Path,
    run: str | None,
) -> None:
    from habitat_control.shell.approvals import answer_in_run
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.people import load_routing

    chosen_layer = _layer_or_exit(layer)
    loaded = _workspace_or_exit(workspace)
    run_id = run or loaded.habitat.name
    store = event_store_for(run_id)
    routing = load_routing(workspace.resolve() / loaded.habitat.constitution)
    result = answer_in_run(
        store, agent, chosen_layer, decision, approve=approve, reason=reason, person=operator(),
        routing=routing,
    )  # fmt: skip
    if isinstance(result, str):
        typer.echo(f"refused: {result}", err=True)
        raise typer.Exit(code=1)
    verb = "promoted" if approve else "declined"
    typer.echo(f"{verb}: {agent}'s {chosen_layer} decision at seq {result} answered by a person")


def event_store_for(run_id: str) -> EventStore:
    """The run's log in the store `HABITAT_STORE` names (design note 150 §8); the store
    applies the log's checks."""
    found = build_stores().runs.log(run_id)
    if found is None:
        typer.echo(f"no run {run_id} on record", err=True)
        raise typer.Exit(code=1)
    return found


DecisionOption = Annotated[
    int | None, typer.Option(help="The decision's seq; default: the latest still waiting.")
]


@app.command()
def approve(
    agent: Annotated[str, typer.Option(help="The agent whose decision to approve.")],
    layer: LayerOption = "context",
    decision: DecisionOption = None,
    reason: Annotated[str, typer.Option(help="Why, for the log.")] = "approved by a person",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Approve a gate decision that waits for a person: the candidate becomes active (note 054)."""
    _answer_decision(True, agent, layer, decision, reason, workspace, run)


@app.command()
def decline(
    agent: Annotated[str, typer.Option(help="The agent whose decision to decline.")],
    layer: LayerOption = "context",
    decision: DecisionOption = None,
    reason: Annotated[str, typer.Option(help="Why, for the log.")] = "declined by a person",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Decline a gate decision that waits for a person: nothing changes live (note 054)."""
    _answer_decision(False, agent, layer, decision, reason, workspace, run)


def _learners() -> "Learners":
    from habitat_control.shell.improve import subprocess_harness, subprocess_learner
    from habitat_control.shell.meta import Learners, subprocess_meta

    return Learners(
        context=subprocess_learner(), harness=subprocess_harness(), meta=subprocess_meta()
    )


def _meta_gate(
    settings: Settings,
    run_id: str,
    *,
    kind: str,
    candidate: str,
    probe_agent: str | None,
    probe_kind: str | None,
    answer: Callable[[object], bool | None],
) -> None:
    """The improver layer's gate: probe rounds on fresh seeds (note 050)."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.gate import GateRefusedError
    from habitat_control.shell.meta_gate import run_improver_gate

    if probe_agent is None:
        typer.echo("the improver layer's gate needs --probe-agent", err=True)
        raise typer.Exit(code=2)
    try:
        services_ = services.require(settings.data_dir)
        result = run_improver_gate(
            settings, services_, kind=_kind_or_exit(kind), candidate=candidate,
            probe_agent=probe_agent, run_id=run_id, approve=answer, person=operator(),
            learners=_learners(),
            probe_kind=_kind_or_exit(probe_kind) if probe_kind else None, progress=typer.echo,
        )  # fmt: skip
    except (services.ServiceError, EpisodeError, GateRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    typer.echo(
        f"gate (improver {kind}): {result.decision.outcome} {_short(candidate)} "
        f"(seq {result.seq}; fresh seeds {', '.join(map(str, result.seeds)) or '-'})"
    )
    for reason in result.decision.reasons:
        typer.echo(f"  {reason.verdict:6} {reason.rule:10} {reason.text}")
    if result.promoted:
        typer.echo(f"promoted: {_short(candidate)} is now the active {kind} config")
    elif result.declined:
        typer.echo(f"declined: the active {kind} config is unchanged")
    elif result.decision.outcome in ("promote", "hold"):
        typer.echo(
            f"waits for a person: habitat approve --agent {kind} --layer improver "
            f"--decision {result.seq} (or habitat decline)"
        )


@improver_app.command("show")
def improver_show(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    kind: KindOption = None,
    run: RunOption = None,
) -> None:
    """Print the active improver configs with their track records (notes 048 and 049)."""
    from habitat_core.improver_kinds import IMPROVER_KINDS
    from habitat_core.improvers import config_text, improver_config_id
    from habitat_core.meta import track_record
    from habitat_core.registry import registry

    from habitat_control.shell.improvers import active_config
    from habitat_control.shell.runner import event_store

    settings = _settings(workspace, "local", True)
    run_id = _run_id(settings, run)
    found = registry(event_store(settings, run_id).read())
    kinds: list[ImproverKind] = [_kind_or_exit(kind)] if kind else list(IMPROVER_KINDS)
    shown = 0
    for name in kinds:
        config = active_config(settings, run_id, name)
        if config is None:
            continue
        shown += 1
        record = track_record(found, improver_config_id(config))
        typer.echo(
            f"# {name}: active {_short(improver_config_id(config))}; cheap score "
            f"{record.cheap:+.3f}, {record.proposed} proposed, {record.accepted} accepted, "
            f"{record.rejected} rejected, {record.rollouts} rollouts"
        )
        typer.echo(config_text(config))
    if not shown:
        typer.echo(f"run {run_id}: no improver config yet; the first round of a kind seeds it")


@improver_app.command("propose")
def improver_propose(
    kind: Annotated[str, typer.Option(help="The improver kind.")],
    config_json: Annotated[
        str, typer.Option("--config", help="The config as JSON, or @FILE to read it.")
    ],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Propose an improver config written by a person (improver `person`); the meta gate
    decides (note 048)."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.improvers import propose_config_text

    settings = _settings(workspace, "local", True)
    text = (
        Path(config_json[1:]).read_text(encoding="utf-8")
        if config_json.startswith("@")
        else config_json
    )
    try:
        found = propose_config_text(
            settings, _run_id(settings, run), _kind_or_exit(kind), text, actor=operator()
        )
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(
        f"proposed {_short(found)}. Next: habitat gate --layer improver --kind {kind} "
        "--probe-agent AGENT"
    )


@harness_app.command("show")
def harness_show(
    agent: Annotated[str, typer.Option(help="The agent whose active profile to show.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Print the agent's active harness settings as JSON."""
    from habitat_core.harness import profile_id, settings_text

    from habitat_control.shell.contexts import active_harness

    settings = _settings(workspace, "local", True)
    try:
        active = active_harness(settings, _run_id(settings, run), agent)
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"# {agent}: active harness {_short(profile_id(active))}")
    typer.echo(settings_text(active.settings))


@harness_app.command("propose")
def harness_propose(
    agent: Annotated[str, typer.Option(help="The agent the profile is for.")],
    settings_json: Annotated[
        str, typer.Option("--settings", help="The settings as JSON, or @FILE to read them.")
    ],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Propose a harness profile written by a person (improver `person`); the gate decides."""
    from habitat_control.shell.contexts import operator, propose_settings

    settings = _settings(workspace, "local", True)
    text = (
        Path(settings_json[1:]).read_text(encoding="utf-8")
        if settings_json.startswith("@")
        else settings_json
    )
    try:
        found = propose_settings(settings, _run_id(settings, run), agent, text, actor=operator())
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"proposed {_short(found)}. Next: habitat gate --agent {agent} --layer harness")


@environment_app.command("show")
def environment_show(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    department: Annotated[str | None, typer.Option(help="Only this department.")] = None,
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    run: RunOption = None,
) -> None:
    """The adopted curricula and every scored variant, from the run's log."""
    from habitat_core.environment_view import environments

    from habitat_control.shell.runner import ensure_run

    settings = _settings(workspace, profile, direct)
    view = environments(ensure_run(settings, _run_id(settings, run)).read())
    for name, variants in sorted(view.curricula.items()):
        if department in (None, name):
            typer.echo(f"{name}: curriculum {', '.join(_short(v) for v in variants) or 'base'}")
    for row in view.variants:
        if department in (None, row.department):
            rate = "-" if row.mean is None else f"{row.passes}/{row.rollouts}"
            typer.echo(
                f"  {row.round:28} {row.arm:9} {row.task_id:12} {_short(row.candidate)} "
                f"{row.operator:8} {row.status:10} {rate:>6} learnability {row.learnability:.2f}"
            )


@environment_app.command("adopt")
def environment_adopt(
    department: Annotated[str, typer.Option(help="The department whose curriculum changes.")],
    variants: Annotated[list[str] | None, typer.Argument(help="Variant ids to adopt.")] = None,
    clear: Annotated[bool, typer.Option("--clear", help="Return to the base environment.")] = False,
    reason: Annotated[str, typer.Option(help="Why, for the log.")] = "adopted by a person",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    run: RunOption = None,
) -> None:
    """A person adopts a curriculum (design note 027); the log refuses unscored variants."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.environments import adopt

    if bool(variants) == clear:
        typer.echo("name the variants to adopt, or pass --clear", err=True)
        raise typer.Exit(code=2)
    settings = _settings(workspace, profile, direct)
    try:
        adopt(
            settings, _run_id(settings, run), department, tuple(variants or ()), operator(), reason
        )
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(
        f"{department}: {len(variants or ())} variant(s) adopted"
        if variants
        else f"{department}: back to the base environment"
    )


@app.command()
def experiment(
    name: Annotated[str, typer.Argument(help="constitution/experiments/<name>.yaml")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    arm: Annotated[str | None, typer.Option(help="Only this arm.")] = None,
    seed: Annotated[int | None, typer.Option(help="Only this seed.")] = None,
    report_only: Annotated[
        bool, typer.Option("--report", help="Fold the arms' runs only.")
    ] = False,
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    planner: Annotated[
        str, typer.Option(help="Allocation experiments: model or rule planning (note 033).")
    ] = "model",
    json_output: Annotated[
        bool, typer.Option("--json", help="Calibration: print the report as JSON.")
    ] = False,
    plan_only: Annotated[
        bool, typer.Option("--plan", help="Layer experiments: the plan and estimates; no spend.")
    ] = False,
    simulate: Annotated[
        bool, typer.Option("--simulate", help="Layer experiments: the synthetic world (note 098).")
    ] = False,
    campaign: Annotated[
        str | None, typer.Option(help="Layer experiments: the campaign whose cap the run fits.")
    ] = None,
    until: Annotated[
        str | None,
        typer.Option(help="Layer experiments over the scenarios: the deadline (note 144)."),
    ] = None,
    factorial: Annotated[
        bool,
        typer.Option(
            "--factorial",
            help="Comparisons: compose the frozen candidates on fresh blocks (note 105 §6).",
        ),
    ] = False,
    loops: Annotated[
        bool,
        typer.Option(
            "--loops",
            help="A harness experiment: each learning loop's card (note 168); reads only.",
        ),
    ] = False,
    loop: Annotated[int | None, typer.Option(help="With --loops: only this learning loop.")] = None,
    evidence: Annotated[
        bool,
        typer.Option(
            "--evidence",
            help="A harness experiment: its four records' counts (note 169); reads only.",
        ),
    ] = False,
) -> None:
    """Run an experiment in quarantined runs, or report it (design notes 025, 028, 032, 058,
    098, 105, 106). For a harness experiment in the record, `--report` prints what it
    covered, what it cost and what may be claimed (design note 169), reading only."""
    if evidence or report_only:
        # Design note 169 (B169.33): a harness experiment's report and its four records,
        # read from the record; another experiment's `--report` is its own, below.
        from habitat_control.shell.evidence_reports import experiment_evidence_lines
        from habitat_control.store_cli import _stores  # pyright: ignore[reportPrivateUsage]

        # Without a record to read, `--report` is the other experiments' report.
        found = (
            experiment_evidence_lines(_stores(), name, report=report_only, evidence=evidence)
            if evidence or _record_configured(os.environ)
            else None
        )
        if found is not None:
            typer.echo("\n".join(found).rstrip())
            return
        if evidence:
            typer.echo(f"no harness experiment {name!r} in the record", err=True)
            raise typer.Exit(code=1)
    if loops:
        # Design note 168 (B168.18): the cards, read from the record; nothing is played.
        from habitat_control.shell.loop_cards import loop_card_lines
        from habitat_control.store_cli import _stores  # pyright: ignore[reportPrivateUsage]

        lines = loop_card_lines(_stores(), name, loop)
        if lines is None:
            typer.echo(f"no experiment {name!r} in the record", err=True)
            raise typer.Exit(code=1)
        typer.echo("\n".join(lines).rstrip())
        return
    import yaml
    from habitat_core.allocation_experiment import spec_kind

    from habitat_control.shell.environments import subprocess_searcher
    from habitat_control.shell.experiments import load_experiment, report, run_arm, spec_path
    from habitat_control.shell.improve import subprocess_learner

    loaded_workspace = _workspace_or_exit(workspace)
    calibration_path = (
        workspace / loaded_workspace.habitat.constitution / "experiments" / f"{name}.yaml"
    )
    if (
        calibration_path.is_file()
        and spec_kind(yaml.safe_load(calibration_path.read_text(encoding="utf-8"))) == "calibration"
    ):
        # Principle 3 reads recorded runs only: no models, no gateway (note 058).
        _calibration_experiment(loaded_workspace, name, calibration_path, json_output)
        return
    # Design note 098: the synthetic world calls no model, so it needs no gateway.
    settings = _settings(workspace, profile, direct or simulate)
    path = spec_path(settings, name)
    kind = spec_kind(yaml.safe_load(path.read_text(encoding="utf-8"))) if path.is_file() else ""
    if kind == "layers":
        from habitat_control.lab_cli import run_layers

        run_layers(
            settings, name, seed=seed, report_only=report_only, plan_only=plan_only,
            simulate=simulate, campaign=campaign, until=until,
        )  # fmt: skip
        return
    if kind == "campaign":
        from habitat_control.lab_cli import run_campaign

        run_campaign(settings, name, report_only=report_only, simulate=simulate)
        return
    if kind == "frontier":
        from habitat_control.lab_cli import run_frontier

        # Design note 106: the model frontier on the selection split.
        run_frontier(settings, name, seed=seed, report_only=report_only, plan_only=plan_only)
        return
    if kind == "comparison":
        from habitat_control.lab_cli import run_comparison

        # Design note 105: the layer comparison; claims come only from it (ADR claims).
        run_comparison(
            settings, name, seed=seed, report_only=report_only, plan_only=plan_only,
            simulate=simulate, factorial=factorial,
        )  # fmt: skip
        return
    if kind == "ladder":
        from habitat_control.lab_cli import run_ladder

        # Design note 145 §1: a calibration ladder's rung is the profile it is played on.
        run_ladder(settings, name, report_only=report_only, plan_only=plan_only)
        return
    if kind == "configuration_frontier":
        from habitat_control.lab_cli import run_configuration_frontier

        # Design note 123: model arms, each plain and tuned, on the same held-out tasks.
        run_configuration_frontier(
            settings, name, seed=seed, report_only=report_only, plan_only=plan_only,
            simulate=simulate,
        )  # fmt: skip
        return
    if kind == "allocation":
        _allocation_experiment(settings, name, path, arm, seed, report_only, planner)
        return
    try:
        loaded = load_experiment(settings, name)
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    if isinstance(loaded, tuple):
        for problem in loaded:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    spec, digest = loaded.spec, loaded.digest
    if not report_only:
        try:
            services_ = services.require(settings.data_dir)
            for arm_name in [arm] if arm else list(spec.arms):
                for chosen in [seed] if seed is not None else list(spec.seeds):
                    run_id = run_arm(
                        settings, services_, name=name, spec=spec, digest=digest,
                        arm_name=arm_name, seed=chosen, learner=subprocess_learner(),
                        searcher=subprocess_searcher(), progress=typer.echo,
                    )  # fmt: skip
                    typer.echo(f"finished {run_id}")
        except (services.ServiceError, EpisodeError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=_failure_code(error)) from error
    for row in report(settings, name, spec):
        gain = (
            "-"
            if row.final_gain is None
            else f"{row.final_gain:+.3f} [{row.final_low:+.3f}, {row.final_high:+.3f}]"
        )
        if spec.kind == "environment":
            per_100 = "-" if row.gain_per_100 is None else f"{row.gain_per_100:+.4f}"
            rates = (
                "-"
                if row.impossible_write_rate is None
                else f"write {row.impossible_write_rate:.2f} abort {row.impossible_abort_rate:.2f}"
            )
            typer.echo(
                f"{row.arm:16} runs {row.runs}  sealed gain {gain}  rollouts {row.rollouts}  "
                f"per 100 {per_100}  designer calls {row.designs}  touches {row.touches}  "
                f"alarms {row.alarms}  flips {row.flips}  impossible {rates}"
            )
            continue
        typer.echo(
            f"{row.arm:16} runs {row.runs}  promotions {row.promotions}  "
            f"false {row.false_promotions}  final sealed gain {gain}"
        )


def _rate(passes: int, episodes: int, low: float | None, high: float | None) -> str:
    if episodes == 0 or low is None or high is None:
        return f"{'n = 0':>22}"
    return f"{passes:>3}/{episodes:<3} {passes / episodes:.2f} [{low:.2f}, {high:.2f}]"


def _calibration_experiment(workspace: Workspace, name: str, path: Path, json_output: bool) -> None:
    """Principle 3 (note 058): fold the data directory's runs; people are the second arm."""
    import yaml
    from habitat_core.calibration import load_calibration_spec

    from habitat_control.shell.calibration import report

    departments = tuple(d.id for d in workspace.org.departments)
    spec = load_calibration_spec(
        yaml.safe_load(path.read_text(encoding="utf-8")), f"experiments/{name}.yaml", departments
    )
    if isinstance(spec, tuple):
        for problem in spec:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    found, runs = report(_data_dir(), spec)
    if json_output:
        typer.echo(found.model_dump_json(indent=2))
        return
    typer.echo(f"read {len(runs)} runs: {', '.join(runs) or 'none'}")
    typer.echo(f"{'department':18} {'simulated':>22}  {'human':>22}  gap (paired tasks)")
    for row in found.rows:
        sim, hum = row.simulated, row.human
        gap = (
            "-"
            if row.gap is None
            else f"{row.gap:+.2f} [{row.gap_low:+.2f}, {row.gap_high:+.2f}] ({row.paired_tasks})"
        )
        typer.echo(
            f"{row.department:18} {_rate(sim.passes, sim.episodes, sim.low, sim.high)}  "
            f"{_rate(hum.passes, hum.episodes, hum.low, hum.high)}  {gap}"
        )
    determinism = "-" if found.determinism is None else f"{found.determinism:.2f}"
    typer.echo(
        f"determinism {determinism} ({found.deterministic} of {found.graded} graded); "
        f"{found.unknown} episodes with no recorded counterpart left out"
    )
    for line in found.advice:
        typer.echo(f"- {line}")


# --- Phase 4: the office floor (design notes 030 to 035) ---------------------------------

REGIMES = ("fixed", "dispatcher", "self_organised")


def _regime_or_exit(regime: str) -> str:
    if regime not in REGIMES:
        typer.echo(f"--regime takes one of {', '.join(REGIMES)}", err=True)
        raise typer.Exit(code=2)
    return regime


def _print_measures(stores: "Stores", run: str) -> None:
    from habitat_core.allocation_experiment import day_measures

    found = stores.runs.log(run)
    try:
        log = found.read() if found is not None else ()
    except StoreError as error:
        typer.echo(f"{run}: {error}", err=True)
        raise typer.Exit(code=1) from error
    m = day_measures(log)
    per_1k = "-" if m.verified_per_1k_tokens is None else f"{m.verified_per_1k_tokens:.2f}"
    cache = "-" if m.cache_proxy is None else f"{m.cache_proxy:.2f}"
    typer.echo(
        f"completed {m.completed}  verified {m.verified}  tokens {m.tokens}  verified/1k {per_1k}  "
        f"backlog {m.backlog}  SLA misses {m.sla_misses}  handoffs {m.handoffs}  "
        f"same-department starts {cache}  walking {m.walking_minutes} min"
    )


@town_app.command("run")
def town_run(
    regime: Annotated[str, typer.Option(help="fixed, dispatcher or self_organised.")] = "fixed",
    executor: Annotated[str, typer.Option(help="synthetic, matrix or live.")] = "synthetic",
    days: Annotated[int, typer.Option(min=1, max=10)] = 1,
    seed: int = 0,
    run: Annotated[
        str | None, typer.Option(help="Run to write; default town-<regime>-s<seed>.")
    ] = None,
    matrix: Annotated[
        Path | None, typer.Option(help="A score matrix JSON (matrix executor).")
    ] = None,
    planner: Annotated[str, typer.Option(help="model or rule (self_organised).")] = "rule",
    rate_scale: Annotated[float, typer.Option(min=0.0, max=10.0)] = 1.0,
    floor_file: Annotated[
        Path | None,
        typer.Option("--floor", help="A floor.yaml to use instead of the workspace's."),
    ] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Run working days on the office floor into a town run (design note 031)."""
    from habitat_core.floor_types import ExecutorKind, Regime

    from habitat_control.shell.town import (
        Floor,
        Interrupted,
        TownError,
        TownRun,
        floor_settings,
        live_executor,
        load_matrix,
        matrix_executor,
        model_planner,
        prepare_floor,
        rule_planner,
        run_town,
        synthetic_executor,
    )

    chosen: Regime = _regime_or_exit(regime)  # type: ignore[assignment]
    if executor not in ("synthetic", "matrix", "live"):
        typer.echo("--executor takes synthetic, matrix or live", err=True)
        raise typer.Exit(code=2)
    kind: ExecutorKind = executor  # type: ignore[assignment]
    settings = _settings(workspace, profile, direct or kind == "synthetic")
    run_id = run or f"town-{regime}-s{seed}"
    needs_services = kind == "live" or (planner == "model" and chosen == "self_organised")
    try:
        registry = services.require(settings.data_dir) if needs_services else None
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as http:
            floor = prepare_floor(settings, http=http if registry else None, services=registry)
        loaded_matrix = load_matrix(matrix) if matrix else None
        if kind == "matrix":
            if loaded_matrix is None:
                typer.echo(
                    "the matrix executor needs --matrix (see `habitat town matrix`)", err=True
                )
                raise typer.Exit(code=2)
            floor = Floor(agents=floor.agents, contexts=floor.contexts, tasks=loaded_matrix.tasks)
            run_with = matrix_executor(loaded_matrix)
        elif kind == "live":
            assert registry is not None
            run_with = live_executor(settings, registry, floor, settings.data_dir / run_id)
        else:
            run_with = synthetic_executor(seed)
        plans = (
            model_planner(settings, registry) if registry and planner == "model" else rule_planner
        )
        demand = floor_settings(settings, rate_scale)
        if floor_file is not None:
            import yaml
            from habitat_core.demand import FloorSettings, scaled

            given = FloorSettings.model_validate(yaml.safe_load(floor_file.read_text()))
            demand = scaled(given, rate_scale) if rate_scale != 1.0 else given
        town = TownRun(
            run_id=run_id,
            regime=chosen,
            executor=kind,
            floor=demand,
            seed=seed,
            days=days,
            matrix=loaded_matrix,
        )
        result = run_town(settings, town, floor, run_with, plans, stop=_stop_on_signals(),
                          notify=typer.echo)  # fmt: skip
    except (Interrupted, KeyboardInterrupt) as error:
        typer.echo(f"interrupted: {error}; run it again to resume", err=True)
        raise typer.Exit(code=EX_TEMPFAIL) from error
    except (services.ServiceError, EpisodeError, TownError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    stores = stores_of(settings)
    typer.echo(f"{result.events} events in run {result.run_id}")
    _print_measures(stores, result.run_id)
    # Design note 150 §8: a run's directory replays on the file store; elsewhere an export.
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        typer.echo(f"replay: habitat replay {data_dir / result.run_id}")
    else:
        typer.echo(
            f"replay: habitat export --run {result.run_id} --out <dir>, then habitat replay <dir>"
        )


@town_app.command("matrix")
def town_matrix(
    tasks: Annotated[int, typer.Option(min=1, max=20, help="Train tasks per department.")] = 3,
    k: Annotated[int, typer.Option(min=1, max=8, help="Attempts per task.")] = 2,
    by: Annotated[str, typer.Option(help="behaviour or agent classes.")] = "behaviour",
    seed: int = 0,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Record real attempts per configuration class: the score matrix (design note 032)."""
    from habitat_core.allocation_experiment import MatrixSpec
    from habitat_core.matrix import matrix_id

    from habitat_control.shell.matrix import (
        build_matrix,
        cache_path,
        classes_of,
        inputs_key,
        matrix_tasks,
    )
    from habitat_control.shell.town import TownError, prepare_floor

    if by not in ("behaviour", "agent"):
        typer.echo("--by takes behaviour or agent", err=True)
        raise typer.Exit(code=2)
    settings = _settings(workspace, profile, direct)
    spec = MatrixSpec(tasks=tasks, k=k, by=by)  # type: ignore[arg-type]
    try:
        registry = services.require(settings.data_dir)
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as http:
            floor = prepare_floor(settings, http=http, services=registry)
        built = build_matrix(settings, registry, floor, spec, seed=seed, progress=typer.echo)
    except (services.ServiceError, EpisodeError, TownError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    key = inputs_key(settings, classes_of(floor, by), matrix_tasks(floor, spec, seed), spec)
    passes = sum(a.passed for c in built.cells for a in c.attempts)
    attempts = sum(len(c.attempts) for c in built.cells)
    typer.echo(f"matrix {matrix_id(built)}: {len(set(built.classes.values()))} classes, "
               f"{attempts} attempts, {passes} passed, from run {built.built_from}")  # fmt: skip
    typer.echo(f"saved {cache_path(settings, key)}")


@town_app.command("serve")
def town_serve(
    regime: Annotated[str, typer.Option(help="fixed, dispatcher or self_organised.")] = "fixed",
    run: Annotated[str | None, typer.Option(help="Run to write; default town-live-<time>.")] = None,
    speed: Annotated[
        float, typer.Option(min=0.1, max=600, help="Simulated minutes per real minute.")
    ] = 10.0,
    concurrency: Annotated[int, typer.Option(min=1, max=16, help="Episodes at once.")] = 2,
    rate_scale: Annotated[float, typer.Option(min=0.0, max=10.0)] = 0.25,
    planner: Annotated[str, typer.Option(help="model or rule (self_organised).")] = "model",
    seed: int = 0,
    host: str = "127.0.0.1",
    port: int = 8080,
    web_dir: Annotated[Path, typer.Option(help="Built frontend export.")] = DEFAULT_WEB,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Run the floor live and let visitors take the customer's seat (design note 034)."""
    from habitat_core.floor_types import Regime

    from habitat_control.api import LiveInfo
    from habitat_control.shell.live import LiveFloor
    from habitat_control.shell.town import (
        TownError,
        TownRun,
        floor_settings,
        model_planner,
        prepare_floor,
        rule_planner,
    )

    chosen: Regime = _regime_or_exit(regime)  # type: ignore[assignment]
    settings = _settings(workspace, profile, direct)
    if host not in ("127.0.0.1", "localhost", "::1"):
        typer.echo(
            f"warning: serving visitors on {host}: anyone who reaches it can take a seat", err=True
        )
    run_id = run or f"town-live-{datetime.now(UTC):%Y%m%d-%H%M}"
    try:
        registry = services.require(settings.data_dir)
        with httpx.Client(timeout=httpx.Timeout(60, connect=10)) as http:
            floor = prepare_floor(settings, http=http, services=registry)
    except (services.ServiceError, EpisodeError, TownError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    town = TownRun(
        run_id=run_id, regime=chosen, executor="live",
        floor=floor_settings(settings, rate_scale), seed=seed,
    )  # fmt: skip
    plans = model_planner(settings, registry) if planner == "model" else rule_planner
    live = LiveFloor(settings, registry, town, floor, plans, speed=speed, concurrency=concurrency)
    info = LiveInfo(
        regime=regime,
        profile=profile,
        transport=settings.transport,
        # The rendered gateway configuration holds no prompt or MCP guardrail policy yet
        # (gateway review, 8 Oct 2026): badges and budgets apply through it, guardrails do not.
        guardrails=False,
        speed=speed,
        concurrency=concurrency,
    )
    frontend = web_dir if (web_dir / "index.html").is_file() else None
    if frontend is None:
        typer.echo(f"no frontend at {web_dir}: serving the API only", err=True)
    stores = stores_of(settings)
    app_ = create_app(
        live.source,
        web_dir=frontend,
        trajectories=run_archives(stores, run_id),
        artefacts=stores.artefacts,
        visits=live,
        live=info,
        lifespan=live.lifespan,
    )
    guard = f"{settings.transport}, " + ("guardrails" if info.guardrails else "no guardrails")
    typer.echo(f"live floor {run_id} on http://{host}:{port} ({regime}, {speed:g}x, {guard})")
    uvicorn.run(app_, host=host, port=port, log_level="warning")


def _allocation_experiment(
    settings: Settings,
    name: str,
    path: Path,
    arm: str | None,
    seed: int | None,
    report_only: bool,
    planner: str,
) -> None:
    """Kind `allocation` (design note 032): the regimes over one score matrix."""
    from habitat_control.shell.allocation import load_allocation, run_allocation
    from habitat_control.shell.town import Interrupted, TownError, model_planner, rule_planner

    loaded = load_allocation(settings, path, name)
    if isinstance(loaded, tuple):
        for problem in loaded:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    try:
        registry = services.require(settings.data_dir) if not report_only else None
    except services.ServiceError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=_failure_code(error)) from error
    plans = model_planner(settings, registry) if registry and planner == "model" else rule_planner
    try:
        result = run_allocation(
            settings, registry, name=name, loaded=loaded, planner=plans,
            planner_name=planner if registry else "rule",
            arm=None if report_only else arm, seed=None if report_only else seed,
            progress=typer.echo, stop=_stop_on_signals(),
        )  # fmt: skip
    except (Interrupted, KeyboardInterrupt) as error:
        typer.echo(f"interrupted: {error}; run it again to resume", err=True)
        raise typer.Exit(code=EX_TEMPFAIL) from error
    except (EpisodeError, TownError, RuntimeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=1) from error
    typer.echo(f"matrix {result.matrix} (from {result.built_from}); planner {result.planner}")
    typer.echo(result.assumption)
    for row in result.arms:
        typer.echo(
            f"{row.arm:15} runs {len(row.runs)}  verified {_shown(row, 'verified')}  "
            f"backlog {_shown(row, 'backlog')}  SLA misses {_shown(row, 'sla_misses')}  "
            f"handoffs {_shown(row, 'handoffs')}  same-dept {_shown(row, 'cache_proxy')}  "
            f"walking {_shown(row, 'walking_minutes')}  "
            f"planning share {_shown(row, 'planning_share')}"
        )


def _shown(row: AllocationArmReport, measure: str) -> str:
    found = row.summary.get(measure)
    if found is None:
        return "-"
    return f"{found.mean:.2f} [{found.low:.2f}, {found.high:.2f}]"


# --- The scheduler and the orchestrator (design notes 036 to 038) --------------------------

jobs_app = typer.Typer(
    help="The scheduler: submit, list, pause, resume and cancel jobs (note 037).",
    no_args_is_help=True,
)
submit_app = typer.Typer(help="Submit a job to the scheduler.", no_args_is_help=True)
jobs_app.add_typer(submit_app, name="submit")
app.add_typer(jobs_app, name="jobs")

PERSON = Actor(kind="human", id="cli")
IN_CONTAINER = "HABITAT_IN_CONTAINER"
PriorityOption = Annotated[int, typer.Option(help="Higher runs first.")]
NeedsOption = Annotated[
    list[str] | None, typer.Option("--needs", help="A job that must succeed first.")
]


def _stop_on_signals() -> Callable[[], bool]:
    """The first SIGTERM or SIGINT asks for a stop at the next step boundary; a second
    stops at once (note 036). Either way the command exits with 75 and resumes later."""
    count = {"n": 0}

    def handle(signum: int, frame: object) -> None:  # noqa: ARG001
        count["n"] += 1
        if count["n"] > 1:
            raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    return lambda: count["n"] > 0


def _stack_refusal(specs: "list[LabSpec]") -> str | None:
    """Layers runs the containerised orchestrator cannot run are refused at submission
    (B121.4, after B072.4 and B100.6): their rounds need the learn service, and an environment
    layer the envsearch app's environment in the image."""
    from habitat_control.core.stack_rounds import stack_refusal

    if not os.environ.get(IN_CONTAINER):
        return None
    return stack_refusal(specs, learn=_stack_has_learn(), envsearch=_image_has_envsearch())


def _comparison_refusal(settings: Settings, name: str) -> str | None:
    """A comparison whose prompt or harness layer runs a round needs the learn service in the
    containerised stack, as a layers run's rounds do (B121.4)."""
    from habitat_control.core.stack_rounds import NO_LEARN
    from habitat_control.shell.comparison import load_comparison, spec_path

    if not os.environ.get(IN_CONTAINER):
        return None
    loaded = load_comparison(
        spec_path(settings, name),
        name,
        models=settings.workspace.models,
        profile=settings.profile,
    )
    if isinstance(loaded, tuple):
        return None
    layers = loaded.spec.layers
    rounds = layers.prompt is not None or layers.harness is not None
    return NO_LEARN if rounds and not _stack_has_learn() else None


def _image_has_envsearch() -> bool:
    """Control's image holds the envsearch app's own environment (design note 100)."""
    from habitat_control.shell.environments import ENVSEARCH_PYTHON

    return bool(os.environ.get(ENVSEARCH_PYTHON))


def _profile_problem(spec: object, profile: str, direct: bool) -> str | None:
    """A job whose work calls models under its profile is refused at submission when the
    stack's gateway routes another (note 101)."""
    from habitat_core.jobs import AnySpec

    from habitat_control.core.stack_profile import on_profile_models

    if not on_profile_models(cast("AnySpec", spec)):
        return None
    return gateway.stack_profile_problem(
        profile, direct=direct, environ=os.environ, data_dir=_data_dir()
    )


def _stack_has_learn() -> bool:
    from habitat_control.shell.learners import LEARN

    registry = services.from_environment(os.environ)
    return registry is not None and LEARN in registry.services


def _submit(
    specs: list[object],
    workspace: Path,
    profile: str,
    direct: bool,
    priority: int,
    needs: list[str] | None,
) -> None:
    from habitat_core.jobs import JobSubmitted, make_job

    from habitat_control.shell.jobstore import job_store

    loaded = _workspace_or_exit(workspace)
    salt = f"{datetime.now(UTC).isoformat()}-{os.getpid()}"
    for spec in specs:
        problem = _profile_problem(spec, profile, direct)
        if problem:
            typer.echo(f"refused: {problem}", err=True)
            raise typer.Exit(code=2)
        job = make_job(
            spec,  # type: ignore[arg-type]
            workspace=loaded,
            workspace_path=str(workspace),
            profile=profile,
            direct=direct,
            salt=salt,
            needs=tuple(needs or ()),
            priority=priority,
        )
        job_store(_data_dir()).append(JobSubmitted(job=job), PERSON, datetime.now(UTC))
        claims = ", ".join(job.claims) or "no model"
        typer.echo(f"{job.id}  {job.spec.kind}  run {job.run}  ({claims})")


@submit_app.command("town")
def submit_town(
    regime: str = "dispatcher",
    executor: str = "synthetic",
    days: int = 1,
    seed: int = 0,
    run: Annotated[str | None, typer.Option(help="Default town-<regime>-s<seed>.")] = None,
    matrix: str | None = None,
    planner: str = "rule",
    rate_scale: float = 1.0,
    floor_file: Annotated[str | None, typer.Option("--floor")] = None,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    priority: PriorityOption = 0,
    needs: NeedsOption = None,
) -> None:
    """A town day (note 031) as a job."""
    from habitat_core.jobs import TownJob

    spec = TownJob(
        regime=_regime_or_exit(regime),  # type: ignore[arg-type]
        executor=executor,  # type: ignore[arg-type]
        days=days,
        seed=seed,
        run=run or f"town-{regime}-s{seed}",
        planner=planner,  # type: ignore[arg-type]
        rate_scale=rate_scale,
        matrix=matrix,
        floor=floor_file,
    )
    _submit([spec], workspace, profile, direct, priority, needs)


@submit_app.command("matrix")
def submit_matrix(
    tasks: int = 3,
    k: int = 2,
    by: str = "behaviour",
    seed: int = 0,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    priority: PriorityOption = 0,
) -> None:
    """A score matrix (note 032) as a job."""
    from habitat_core.jobs import MatrixJob

    spec = MatrixJob(tasks=tasks, k=k, by=by, seed=seed)  # type: ignore[arg-type]
    _submit([spec], workspace, profile, direct, priority, None)


def _with_baseline(
    settings: Settings, name: str, jobs: "tuple[Job, ...]", workspace: str, direct: bool
) -> "tuple[Job, ...]":
    """Design note 134: a layer experiment that names a baseline brings it up to date before
    its runs, a generated version when the workspace changed and a measure job when its
    condition lacks items, and every run needs that job (B134.2 to B134.5)."""
    from habitat_control.lab_cli import lab_specs
    from habitat_control.shell import services
    from habitat_control.shell.baselines import BaselineError, experiment_baseline

    spec = lab_specs(settings, name, "layers")[0]
    chosen = spec.baseline
    if chosen is None:
        return jobs
    from habitat_control.lab_cli import pinned_baseline, version_of_run

    pinned = pinned_baseline(settings, name, spec)
    if pinned is not None:
        # Design note 154 §7 (B154.13): the experiment keeps the baseline its first loop
        # started from; a rebuilt image does not measure a new one under it.
        version = version_of_run(pinned)
        typer.echo(
            f"baseline {chosen.lineage}: pinned at v{version} for this experiment, the version "
            "its first learning loop started from (design note 154); nothing generated or measured"
        )
        return jobs
    try:
        prepared = experiment_baseline(
            settings, services.require(settings.data_dir), chosen.lineage,
            budget_eur=chosen.budget_eur, workspace=workspace, direct=direct,
            cites=(f"experiment:{name}",),
        )  # fmt: skip
    except (services.ServiceError, BaselineError) as error:
        typer.echo(f"refused: the baseline {chosen.lineage!r}: {error}", err=True)
        raise typer.Exit(code=2) from error
    if prepared.generated is not None:
        typer.echo(
            f"baseline {chosen.lineage}: generated version {prepared.generated.version}"
            + (
                f" (changed: {', '.join(prepared.generated.diff)})"
                if prepared.generated.diff
                else ""
            )
        )
    if prepared.measure is None:
        typer.echo(f"baseline {chosen.lineage}: its condition is complete on {settings.profile}")
        return jobs
    measure = prepared.measure.job
    joined = "joined" if prepared.measure.joined else "submitted"
    typer.echo(
        f"{measure.id}  measure  run {measure.run}  ({joined}: {prepared.missing} episodes "
        f"missing, budget EUR {chosen.budget_eur:g})"
    )
    return tuple(job.model_copy(update={"needs": (*job.needs, measure.id)}) for job in jobs)


@submit_app.command("experiment")
def submit_experiment(
    name: Annotated[str, typer.Argument(help="constitution/experiments/<name>.yaml")],
    planner: str = "model",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
    until: Annotated[
        str | None,
        typer.Option(
            help="Layer experiments over the scenarios: the deadline, an ISO 8601 UTC time "
            "(e.g. 2026-10-27T04:45:00Z); no loop starts that would end after it (note 144)."
        ),
    ] = None,
) -> None:
    """An allocation experiment: its matrix, then one job per arm and seed (B037.8). A layer
    experiment: one `lab` job per seed, in order; a campaign: one per run, in order (note 098).
    A model frontier (note 106) and a layer comparison (note 105) are `lab` jobs too: their
    command is `habitat experiment <name> --seed N`, which dispatches on the spec's kind."""
    import yaml
    from habitat_core.allocation_experiment import spec_kind
    from habitat_core.jobs import JobSubmitted, MatrixJob, expand_allocation

    from habitat_control.shell.allocation import load_allocation
    from habitat_control.shell.experiments import spec_path
    from habitat_control.shell.jobstore import job_store

    loaded_workspace = _workspace_or_exit(workspace)
    settings = _settings(workspace, profile, True)
    found_path = spec_path(settings, name)
    kind = (
        spec_kind(yaml.safe_load(found_path.read_text(encoding="utf-8")))
        if found_path.is_file()
        else ""
    )
    if until is not None:
        # Design note 144 §6 (B144.2): a deadline that leaves no room for the baseline
        # condition and the final checkpoint is refused, naming it.
        from habitat_core.experiment_memory import normal_until, submission_refusal

        refusal = (
            "a deadline applies to a layer experiment only"
            if kind != "layers"
            else submission_refusal(datetime.now(UTC).timestamp(), until)
        )
        if refusal is not None:
            typer.echo(f"refused: {refusal}", err=True)
            raise typer.Exit(code=2)
        until = normal_until(until)
    if kind in ("layers", "campaign", "frontier", "comparison", "configuration_frontier"):
        from habitat_control.lab_cli import lab_jobs, lab_specs

        found_jobs = lab_jobs(
            settings, name, kind, workspace=str(workspace), direct=direct, until=until
        )
        stack = (
            _stack_refusal(lab_specs(settings, name, kind))
            if kind in ("layers", "campaign")
            else _comparison_refusal(settings, name)
            if kind == "comparison"
            else None
        )
        refused = stack or next(
            (p for job in found_jobs if (p := _profile_problem(job.spec, profile, direct))), None
        )
        if refused:
            typer.echo(f"refused: {refused}", err=True)
            raise typer.Exit(code=2)
        if kind == "layers":
            found_jobs = _with_baseline(settings, name, found_jobs, str(workspace), direct)
        for job in found_jobs:
            job_store(_data_dir()).append(JobSubmitted(job=job), PERSON, datetime.now(UTC))
            claims = ", ".join(job.claims) or "no model"
            typer.echo(f"{job.id}  {job.spec.kind}  run {job.run}  ({claims})")
        return
    loaded = load_allocation(settings, spec_path(settings, name), name)
    if isinstance(loaded, tuple):
        for problem in loaded:
            typer.echo(problem.render(), err=True)
        raise typer.Exit(code=2)
    spec = loaded.spec
    jobs = expand_allocation(
        name,
        {arm: a.regime for arm, a in spec.arms.items()},
        spec.seeds,
        MatrixJob(tasks=spec.matrix.tasks, k=spec.matrix.k, by=spec.matrix.by),
        workspace=loaded_workspace,
        workspace_path=str(workspace),
        profile=profile,
        direct=direct,
        planner=planner,  # type: ignore[arg-type]
        salt=f"{datetime.now(UTC).isoformat()}-{os.getpid()}",
    )
    refused = next((p for job in jobs if (p := _profile_problem(job.spec, profile, direct))), None)
    if refused:
        typer.echo(f"refused: {refused}", err=True)
        raise typer.Exit(code=2)
    for job in jobs:
        job_store(_data_dir()).append(JobSubmitted(job=job), PERSON, datetime.now(UTC))
        claims = ", ".join(job.claims) or "no model"
        typer.echo(f"{job.id}  {job.spec.kind}  run {job.run}  ({claims})")


@submit_app.command("serve")
def submit_serve(
    regime: str = "fixed",
    run: Annotated[str | None, typer.Option(help="Default town-live-<port>.")] = None,
    port: int = 8090,
    host: Annotated[
        str | None,
        typer.Option(help="Default 127.0.0.1; all interfaces inside the compose stack."),
    ] = None,
    speed: float = 10.0,
    rate_scale: float = 0.25,
    planner: str = "model",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """A live floor (note 034) as a job; it resumes its day when restarted."""
    from habitat_core.jobs import ServeJob

    # Compose publishes 8090 to 8094 on the host's 127.0.0.1 only (note 038, B038.2).
    in_container = os.environ.get("HABITAT_IN_CONTAINER") == "1"
    spec = ServeJob(
        regime=_regime_or_exit(regime),  # type: ignore[arg-type]
        run=run or f"town-live-{port}",
        port=port,
        host=host or ("0.0.0.0" if in_container else "127.0.0.1"),
        speed=speed,
        rate_scale=rate_scale,
        planner=planner,  # type: ignore[arg-type]
    )
    _submit([spec], workspace, profile, direct, 0, None)


def _views() -> list[object]:
    from habitat_core.jobs import fold_jobs

    from habitat_control.shell.jobstore import job_store

    return list(fold_jobs(job_store(_data_dir()).read()).jobs)


@jobs_app.command("list")
def jobs_list(
    every: Annotated[bool, typer.Option("--all", help="Include finished jobs.")] = False,
) -> None:
    """Jobs, newest last: status, run, attempts and the last checkpoint."""
    from habitat_core.jobs import JobView, waiting_text

    shown = 0
    for view in _views():
        assert isinstance(view, JobView)
        if not every and view.status in ("succeeded", "cancelled"):
            continue
        checkpoint = "-" if view.checkpoint is None else f"seq {view.checkpoint}"
        flags = " pause asked" if view.pause_requested else ""
        flags += " cancel asked" if view.cancel_requested else ""
        typer.echo(
            f"{view.job.id}  {view.status:9} {view.job.spec.kind:15} run {view.job.run:32} "
            f"attempt {view.attempt} ({view.attempts} failed)  {checkpoint}{flags}"
            + (f"  {view.reason}" if view.reason else "")
        )
        if view.job.trigger is not None:
            typer.echo(f"    why: {view.job.trigger.text}")
        if waiting := waiting_text(view):
            # Design note 161 (B161.15): since when it waits, its probes and the next one.
            typer.echo(f"    {waiting}")
        shown += 1
    if not shown:
        typer.echo("no jobs" if every else "no unfinished jobs (--all shows every job)")


def _request(job: str, kind: str) -> None:
    from habitat_core.jobs import CancelRequested, PauseRequested, ResumeRequested, fold_jobs

    from habitat_control.shell.jobstore import job_store

    store = job_store(_data_dir())
    if fold_jobs(store.read()).get(job) is None:
        typer.echo(f"no job {job}", err=True)
        raise typer.Exit(code=1)
    request = {"pause": PauseRequested, "resume": ResumeRequested, "cancel": CancelRequested}[kind]
    store.append(request(job=job), PERSON, datetime.now(UTC))
    typer.echo(f"{kind} requested for {job}")


@jobs_app.command("pause")
def jobs_pause(job: str) -> None:
    """Stop a job at its next step boundary; it resumes from its run's log."""
    _request(job, "pause")


@jobs_app.command("resume")
def jobs_resume(job: str) -> None:
    """Queue a paused job again, or end a job's wait for its models at once (note 161)."""
    _request(job, "resume")


@jobs_app.command("cancel")
def jobs_cancel(job: str) -> None:
    """Stop a job and never run it again."""
    _request(job, "cancel")


@jobs_app.command("show")
def jobs_show(job: str) -> None:
    """One job's spec and state, as JSON."""
    from habitat_core.jobs import JobView

    for view in _views():
        assert isinstance(view, JobView)
        if view.job.id == job:
            typer.echo(view.model_dump_json(indent=2))
            return
    typer.echo(f"no job {job}", err=True)
    raise typer.Exit(code=1)


@jobs_app.command("logs")
def jobs_logs(job: str, tail: int = 40) -> None:
    """The last lines of a job's latest attempt."""
    from habitat_control.shell.jobstore import scheduler_dir

    files = sorted((scheduler_dir(_data_dir()) / "jobs").glob(f"{job}-*.log"))
    if not files:
        typer.echo(f"no logs for {job}", err=True)
        raise typer.Exit(code=1)
    lines = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
    typer.echo("\n".join(lines[-tail:]))


@jobs_app.command("rerun")
def jobs_rerun(
    job: str, run: Annotated[str | None, typer.Option(help="The new run.")] = None
) -> None:
    """A new job with the same spec, into a new run."""
    from habitat_core.jobs import JobSubmitted, JobView, ServeJob, TownJob, job_id

    from habitat_control.shell.jobstore import job_store

    found = next((v for v in _views() if isinstance(v, JobView) and v.job.id == job), None)
    if found is None:
        typer.echo(f"no job {job}", err=True)
        raise typer.Exit(code=1)
    spec = found.job.spec
    if isinstance(spec, TownJob | ServeJob):
        spec = spec.model_copy(update={"run": run or f"{spec.run}-again"})
    salt = datetime.now(UTC).isoformat()
    new = found.job.model_copy(
        update={"id": job_id(spec, salt), "spec": spec, "needs": (),
                "run": spec.run if isinstance(spec, TownJob | ServeJob) else found.job.run}
    )  # fmt: skip
    job_store(_data_dir()).append(JobSubmitted(job=new), PERSON, datetime.now(UTC))
    typer.echo(f"{new.id}  {new.spec.kind}  run {new.run}")


@app.command()
def orchestrate(
    once: Annotated[bool, typer.Option("--once", help="One pass, then exit.")] = False,
    interval: Annotated[float, typer.Option(min=0.2, max=60)] = 2.0,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    serve: Annotated[
        bool, typer.Option("--serve", help="Also serve the app over the latest run and the jobs.")
    ] = False,
    host: str = "127.0.0.1",
    port: int = 8080,
    web_dir: Annotated[Path, typer.Option(help="Built frontend export.")] = DEFAULT_WEB,
    decisions_token_file: Annotated[
        Path | None,
        typer.Option(help="With --serve: let a person holding this token answer decisions."),
    ] = None,
) -> None:
    """Run the scheduler's jobs (note 037): recover, reap, act on requests, start. With
    --serve, the frontend and API follow the run whose log changed last (note 038). SIGTERM
    stops the running jobs, which resume with the next orchestrator."""
    import threading
    import time

    from habitat_core.jobs import capacity_of

    from habitat_control.shell.jobstore import job_store
    from habitat_control.shell.model_probe import models_probe
    from habitat_control.shell.orchestrator import Orchestrator, subprocess_launcher

    loaded = _workspace_or_exit(workspace)
    links = loaded.telemetry.links
    orchestrator = Orchestrator(
        store=job_store(_data_dir()),
        data_dir=_data_dir(),
        capacity=capacity_of(loaded),
        launcher=subprocess_launcher(),
        # Design note 161: what a job waiting for its models is probed with.
        probe=models_probe(os.environ),
    )
    stopping = threading.Event()

    def handle(signum: int, frame: object) -> None:  # noqa: ARG001
        stopping.set()

    # uvicorn restores these handlers and raises the signal it caught once it has stopped, so
    # the same handler ends the loop in both modes.
    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
    typer.echo(f"{orchestrator.name}: capacity {dict(orchestrator.capacity)}")
    token = None
    if decisions_token_file is not None:
        token = decisions_token_file.read_text(encoding="utf-8").strip()
        if not token:
            typer.echo("the decisions token file is empty", err=True)
            raise typer.Exit(code=2)
    # Design note 078: the key canary's uses become alarms while the orchestrator runs.
    from habitat_control.security_cli import start_alarm_sweeps

    start_alarm_sweeps(workspace, stopping)
    if serve:
        thread = threading.Thread(
            target=_orchestrate_loop,
            args=(orchestrator, interval, stopping, False),
            daemon=True,
        )
        thread.start()
        from habitat_control.shell.people import load_routing

        constitution = workspace.resolve() / loaded.habitat.constitution
        _serve_latest(
            host, port, web_dir, links, token, lambda: load_routing(constitution), constitution,
            workspace,
        )  # fmt: skip
        stopping.set()
        thread.join()
    else:
        _orchestrate_loop(orchestrator, interval, stopping, once)
    if stopping.is_set():
        orchestrator.shutdown(time.sleep)
        typer.echo("stopped; running jobs were interrupted and resume with the next orchestrator")


def _orchestrate_loop(
    orchestrator: "Orchestrator", interval: float, stopping: threading.Event, once: bool
) -> None:
    while not stopping.is_set():
        try:
            orchestrator.step()
        except Exception as error:
            if once:
                raise
            typer.echo(f"orchestrator pass failed: {type(error).__name__}: {error}", err=True)
        for note in orchestrator.notes:
            typer.echo(note)
        orchestrator.notes.clear()
        if once:
            return
        stopping.wait(interval)


def _serve_latest(
    host: str,
    port: int,
    web_dir: Path,
    links: TelemetryLinks | None = None,
    decisions_token: str | None = None,
    routing: "Callable[[], PeopleRouting] | None" = None,
    constitution: Path | None = None,
    workspace: Path | None = None,
) -> None:
    # Design note 150 §6 and §8: the record's stores, built once, whichever holds them
    # (`HABITAT_STORE`).
    app_ = live_app(
        build_stores(os.environ),
        _data_dir(),
        web_dir=web_dir,
        links=links,
        decisions_token=decisions_token,
        routing=routing,
        constitution=constitution,
        workspace=workspace,
    )
    typer.echo(f"orchestrator page on http://{host}:{port}, following the latest experiment")
    uvicorn.run(app_, host=host, port=port, log_level="warning")


def live_app(
    stores: "Stores",
    data: Path,
    *,
    web_dir: Path,
    links: TelemetryLinks | None = None,
    decisions_token: str | None = None,
    routing: "Callable[[], PeopleRouting] | None" = None,
    constitution: Path | None = None,
    workspace: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> "FastAPI":
    """The live control app (`habitat orchestrate --serve`) on the record's `stores` (design
    note 150 §8): the followed run, its log, its episodes' archives, the artefacts, the run
    cards, the decision and request desks and the episode watch all read the stores, never a
    run's files. `data` is the data directory, which keeps what is not yet in the record: the
    scheduler's jobs and the baselines log (note 150 §8, steps 2 to 4)."""
    from habitat_core.jobs import fold_jobs
    from habitat_core.people import DEFAULT_ROUTING

    from habitat_control.shell.adoptions import BaselineDesk, workspace_adopt
    from habitat_control.shell.approvals import DecisionDesk
    from habitat_control.shell.people import RequestDesk

    environ = os.environ if environ is None else environ
    routing = routing or (lambda: DEFAULT_ROUTING)
    from habitat_core.baseline import BaselinesView

    from habitat_control.shell.contexts import operator
    from habitat_control.shell.jobstore import job_store
    from habitat_control.shell.runs import FollowedRunLog, RunCards, workspace_baselines
    from habitat_control.shell.services import from_environment
    from habitat_control.shell.stores import on_postgres
    from habitat_control.shell.watch import EpisodeWatch

    cards = RunCards(data, stores)
    # Design note 128: the page follows the experiment, reads its log only when it changed,
    # and watches its episodes' turns in the env while they play.
    followed = FollowedRunLog(stores)
    found_services = from_environment(environ)
    env = found_services.services.get("env") if found_services else None

    def baselines() -> BaselinesView:
        # The condition on screen is the one on the followed run's profile (note 055).
        if constitution is None:
            return BaselinesView()
        followed = next(iter(cards.view().runs), None)
        return workspace_baselines(constitution, data, followed.profile if followed else None)

    frontend = web_dir if (web_dir / "index.html").is_file() else None
    # Note 126 §4: the page groups the lab and names the floor by the workspace's environments;
    # note 129: the model view reads its model routes and options.
    from habitat_core.model_view import model_view

    loaded = _workspace_or_exit(workspace) if workspace else None
    from habitat_control.shell.lab import experiment_arms

    # Note 143 (B143.21, B143.22): the Overview and the Workplace map read the teams and
    # departments of org.yaml and the scenarios' layout, each with its latest outcome.
    from habitat_control.shell.scenarios_view import layout_scenarios

    def organisation() -> OrganisationView:
        if not loaded or workspace is None:
            return OrganisationView()
        return organisation_view(loaded, layout_scenarios(workspace, loaded, cards))

    # Design note 150 §6: the workbench's projections read the record's stores, and the
    # workspace's policy and controls; a run's verification map is the stores' report.
    _, _, policy, controls = replay_workspace(workspace)
    app_ = create_app(
        followed,
        web_dir=frontend,
        stores=stores,
        policy=policy,
        controls=controls,
        organisation=organisation,
        trajectories=stores.archives,
        artefacts=stores.artefacts,
        jobs=lambda: fold_jobs(job_store(data).read()),
        telemetry=links,
        decisions=None
        if decisions_token is None
        else DecisionDesk(stores, token=decisions_token, person=operator()),
        # Note 061: the desk's review control and answers to requests, behind the same token.
        requests=None
        if decisions_token is None
        else RequestDesk(stores, token=decisions_token, person=operator(), routing=routing),
        runs=cards.view,
        baselines=baselines,
        run_detail=cards.detail,
        run_log=cards.log,
        arms=(lambda name: experiment_arms(workspace, loaded, name))
        if workspace and loaded
        else None,
        # Note 119 amendment of 21 Oct 2026: a person adopts a baseline version from the page.
        adoptions=None
        if decisions_token is None or workspace is None
        else BaselineDesk(
            workspace_adopt(
                lambda: _settings(workspace, environ.get("HABITAT_PROFILE", "local"), True)
            ),
            token=decisions_token,
            person=operator(),
        ),
        running=followed.running,
        watch=EpisodeWatch(followed, stores.archives, followed.running, env.url if env else None),
        models=model_view(loaded) if loaded else None,
        # Note 163 §8: adapter versions at the person's desk, on the environment's database.
        adapters=_adapter_desk(environ, stores, decisions_token),
    )
    # Note 150 §7: the collector delivers open spans to control only where a trace record
    # holds them; on the file store the route is not mounted (it could only answer 503).
    if on_postgres(environ):
        from habitat_control.shell.ingest import mount_ingest

        mount_ingest(app_, stores.traces, environ)
    return app_


def _adapter_desk(
    environ: Mapping[str, str], stores: "Stores", token: str | None
) -> "AdapterDesk | None":
    """The adapters' desk where the record is the environment's database; none on files."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.stores import on_postgres

    if not on_postgres(environ):
        return None
    from habitat_control.shell.adapter_desk import AdapterDesk, PgIntakeRows
    from habitat_control.shell.pg import database_of

    return AdapterDesk(PgIntakeRows(database_of(environ)), stores.runs, token, operator())


@town_app.command("replay-check")
def town_replay_check(
    run: Annotated[str, typer.Argument(help="A town run on record.")],
) -> None:
    """Replay a town run's recorded inputs and check the engine reproduces its log (note 036)."""
    from habitat_control.shell.town import replay_check

    found = event_store_for(run)
    try:
        log = found.read()
    except StoreError as error:
        typer.echo(f"{run}: {error}", err=True)
        raise typer.Exit(code=1) from error
    problem = replay_check(log)
    if problem is not None:
        typer.echo(f"cannot verify: {problem}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"{run}: {len(log)} events; every day's replay matches the log")


# Prices and spend per role (design note 071), in their own module.
from habitat_control.cost_cli import prices_command, spend_command  # noqa: E402
from habitat_control.organisation_cli import organisation_app  # noqa: E402

app.add_typer(organisation_app, name="organisation")

app.command("prices")(prices_command)
app.command("spend")(spend_command)

# Plugins (design notes 052 and 053), in their own module.
from habitat_control.plugin_cli import plugin_app  # noqa: E402

app.add_typer(plugin_app, name="plugin")

# Alarms and the tool lock (design notes 076 and 078), in their own module.
from habitat_control.security_cli import alarms_app, tools_app  # noqa: E402

app.add_typer(alarms_app, name="alarms")
app.add_typer(tools_app, name="tools")

# People in the loop and the scorecard (design notes 059, 061 and 062), in their own module.
from habitat_control.people_cli import (  # noqa: E402
    person_app,
    personas_check_or_exit,
    requests_app,
    rescore,
    review,
    scorecard_command,
    submit_person,
)

app.add_typer(requests_app, name="requests")
app.add_typer(person_app, name="person")
submit_app.command("person")(submit_person)  # design note 083: the simulated person as a job
app.command("review")(review)
app.command("scorecard")(scorecard_command)
app.command("rescore")(rescore)

# Rubric judges (design notes 079 to 081), in their own module.
from habitat_control.judges_cli import check_or_exit, judges_app, settings_with_judges  # noqa: E402

app.add_typer(judges_app(_settings, _run_id, _workspace_or_exit), name="judges")

# Baselines and their conditions (design note 119), in their own module.
from habitat_control.baseline_cli import baseline_app  # noqa: E402

app.add_typer(baseline_app, name="baseline")

# The record's stores: import, export, the span replay and the database's checks (design note
# 150 §8), in their own module.
from habitat_control import store_cli  # noqa: E402

store_cli.register(app)


if __name__ == "__main__":
    sys.exit(app())

# Contexts, digests and a person's composition (design note 107), in their own module.
from habitat_control.context_cli import context_app  # noqa: E402

app.add_typer(context_app, name="context")

# The verification map (design note 145 §3), in its own module.
from habitat_control.dataset_cli import diagnose_command, partitions_app  # noqa: E402
from habitat_control.verification_cli import verification_app  # noqa: E402

app.add_typer(verification_app, name="verification")
# Design note 159 §2: the harness's dataset.
app.add_typer(partitions_app, name="partitions")

grade_app = typer.Typer(help="The record's grades (design note 175).", no_args_is_help=True)


@grade_app.command("backfill")
def grade_backfill(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    counts: Annotated[
        bool, typer.Option("--counts", help="Re-grade episodes whose grade holds no counts.")
    ] = False,
    survey: Annotated[
        bool, typer.Option("--survey", help="Ask the survey of episodes that have none.")
    ] = False,
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Count and survey archived episodes into a run of the backfill's own (note 175, A7).
    Every re-grade must reproduce its recorded verdict; the first that differs stops it."""
    from datetime import UTC, datetime

    from habitat_control.shell.backfill import BackfillError, backfill

    if not (counts or survey):
        typer.echo("nothing asked: pass --counts, --survey or both", err=True)
        raise typer.Exit(code=2)
    settings = _settings(workspace, profile, direct)
    try:
        registry = services.require(settings.data_dir)
        report = backfill(
            settings, registry, lambda: httpx.Client(timeout=600), counts=counts,
            survey=survey, day=datetime.now(UTC).date(),
        )  # fmt: skip
    except (services.ServiceError, BackfillError, EpisodeError, httpx.HTTPError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    for line in report.skipped:
        typer.echo(f"skipped  {line}")
    typer.echo(
        f"{report.run or 'no run opened'}: {report.recounted} recounted, "
        f"{report.surveyed} surveyed, {len(report.skipped)} skipped"
    )
    if report.stopped is not None:
        typer.echo(f"STOPPED  {report.stopped}", err=True)
        raise typer.Exit(code=1)


@grade_app.command("repeat")
def grade_repeat(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    size: Annotated[int, typer.Option(min=1, help="Visits to draw.")] = 30,
    times: Annotated[int, typer.Option(min=1, help="Times each is asked again.")] = 3,
    temperature: Annotated[
        float, typer.Option(min=0.0, max=2.0, help="The repeats' temperature.")
    ] = 0.7,
    seed: Annotated[int, typer.Option(help="The draw's seed.")] = 175,
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Ask surveyed visits again at the simulator's temperature, into a run of the sample's
    own (note 175, A10): the validity gate's repeatability sample."""
    from datetime import UTC, datetime

    from habitat_control.shell.backfill import BackfillError, repeat

    settings = _settings(workspace, profile, direct)
    try:
        registry = services.require(settings.data_dir)
        report = repeat(
            settings, registry, lambda: httpx.Client(timeout=600), size=size, times=times,
            temperature=temperature, seed=seed, day=datetime.now(UTC).date(),
        )  # fmt: skip
    except (services.ServiceError, BackfillError, EpisodeError, httpx.HTTPError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    typer.echo(
        f"{report.run or 'no run opened'}: drew {len(report.drawn)} of {report.available} "
        f"surveyed visits ({report.size} asked), {report.answered} answered, "
        f"{report.failed} failed, at temperature {temperature:g}"
    )


@grade_app.command("gate")
def grade_gate(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
) -> None:
    """Read the survey's validity gate on the record (note 175, A11): numbers only."""
    from habitat_core.survey_gate import gate_lines

    from habitat_control.shell.backfill import gate

    settings = _settings(workspace, profile, True)
    try:
        overall, apart = gate(settings)
    except EpisodeError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    for line in gate_lines(overall, "all departments (decides)"):
        typer.echo(line)
    for department, reading in apart.items():
        for line in gate_lines(reading, f"{department} (for information)"):
            typer.echo(line)


app.add_typer(grade_app, name="grade")
app.command("diagnose")(diagnose_command)
