# The command line's shared helpers live in `cli`, whose module registers these commands;
# they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""`habitat experiment` for layer experiments and campaigns (design note 098), and the model
frontier (design note 106).

`habitat experiment <name>` dispatches here when the spec's kind is `layers` or `campaign`:
`--plan` prints what a run would do and spends nothing, `--simulate` runs the synthetic world,
`--report` prints finished runs' scorecards, and otherwise each seed runs in its own
quarantined run and prints its scorecard at the end. A `frontier` spec dispatches to
`run_frontier` the same way, without a synthetic world, and a `comparison` spec (design note
105) to `run_comparison`, with a synthetic world too, and with `--factorial`.
"""

import dataclasses
import functools
import os
import signal
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime

import typer
from habitat_core.cfrontier import CfSpec
from habitat_core.comparison import comparison_run_name, replication_lines
from habitat_core.events import LabStopped, Log, ScenariosRan
from habitat_core.frontier_spec import frontier_run_name
from habitat_core.gateway import LAB_RUNNER_FAMILIES
from habitat_core.jobs import EX_HELD, EX_WAITING, Job, LabJob, make_job
from habitat_core.lab import (
    CampaignSpec,
    ExperimentBaseline,
    LabSpec,
    lab_problems,
    lab_state,
)
from habitat_core.lab_learning import carry_over
from habitat_core.lab_report import (
    METER_PARTIAL,
    LabReport,
    campaign_report,
    chain_report,
    lab_report,
    plan_header,
    render_campaign,
    render_campaign_markdown,
    render_chain,
    render_text,
)
from habitat_core.lab_types import Carried, SpendTotal
from habitat_core.meter import experiment_admission, experiment_spend, fold
from habitat_core.prices import RolePrice, role_prices
from habitat_core.problems import Problems
from habitat_core.workspace import Workspace

from habitat_control.shell import (
    calibration_ladder,
    cfrontier,
    comparison,
    frontier,
    services,
)
from habitat_control.shell.lab import (
    LabInterruptedError,
    LabRefusedError,
    LabRunner,
    LoadedLab,
    Plan,
    SyntheticExecutor,
    commit_of,
    costing,
    lab_run_name,
    load_campaign_file,
    load_layers,
    minimum,
    spec_file,
    write_report,
)
from habitat_control.shell.lab_scenarios_synthetic import synthetic_scenarios
from habitat_control.shell.learners import RoundInterruptedError
from habitat_control.shell.meter import (
    Cap,
    RunMeter,
    StreamReader,
    run_born,
    stream_path,
    stream_refusal,
)
from habitat_control.shell.persons import budget_stop
from habitat_control.shell.runner import (
    EpisodeError,
    ModelsAwayError,
    Settings,
    ensure_run,
    meter_prices,
    stores_of,
)
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import data_dir_of, read_log

EX_TEMPFAIL = 75


def lab_exit_code(error: BaseException) -> int:
    """A lab job's exit code for what stopped it: 75 when the failure says nothing about the
    run (the services or a round's learner went away, B121.4), so the job is interrupted and
    resumes after its last recorded step; `EX_HELD` when the run was interrupted for a person
    (design note 102), so the orchestrator holds it; `EX_WAITING` when its models stayed away
    (design note 161), so it waits for them without using an attempt; 1 otherwise."""
    if isinstance(error, ModelsAwayError):
        return EX_WAITING
    if isinstance(error, services.ServicesDownError | RoundInterruptedError):
        return EX_TEMPFAIL
    if isinstance(error, LabInterruptedError):
        return EX_HELD
    return 1


@contextmanager
def round_stopping() -> Generator[threading.Event]:
    """While a lab job runs, the first SIGTERM or SIGINT stops its round at the next episode:
    the job API refuses new episodes and the learner is asked to stop, and the job exits 75
    (note 072). A second stops at once. The earlier handlers are restored afterwards."""
    stopping = threading.Event()
    if threading.current_thread() is not threading.main_thread():
        yield stopping
        return

    def handle(signum: int, frame: object) -> None:  # noqa: ARG001
        if stopping.is_set():
            raise SystemExit(EX_TEMPFAIL)
        stopping.set()

    earlier = {sig: signal.signal(sig, handle) for sig in (signal.SIGTERM, signal.SIGINT)}
    try:
        yield stopping
    finally:
        for sig, handler in earlier.items():
            signal.signal(sig, handler)


def _exit_with(problems: Problems) -> None:
    for problem in problems:
        typer.echo(problem.render(), err=True)
    raise typer.Exit(code=2)


def roles_used(workspace: Workspace, spec: LabSpec) -> tuple[str, ...]:
    """Every role a layer run calls: the agent's modules and their options, its departments'
    customers, the learners' reflection and the environment designer, when their layers are
    in the spec; on the spec's lab runner model, those two as `<role>@<name>` (note 142)."""
    agent = next((a for a in workspace.agents if a.id == spec.agent), None)
    modules = workspace.agent_roles(agent) if agent else ()
    options = spec.layers.model.options if spec.layers.model else ()
    roles = [
        *modules,
        *(f"{role}@{option}" for role in modules for option in options),
        *(f"customer.{d}" for d in spec.departments),
    ]
    if spec.layers.prompt or spec.layers.environment or spec.layers.harness:
        roles.append("reflect.gepa")
    if spec.layers.environment:
        roles.append("design.envsearch")
    if spec.lab_runner is not None:
        roles = [
            f"{r}@{spec.lab_runner}" if r.startswith(LAB_RUNNER_FAMILIES) else r for r in roles
        ]
    return tuple(roles)


def check_spec(
    settings: Settings,
    loaded: LoadedLab,
    validation: dict[str, tuple[str, ...]],
    seats: Mapping[str, str] | None = None,
) -> None:
    """B098.1 against the workspace and the run's profile; B174.1 against the environment's
    seating, when given."""
    workspace = settings.workspace
    used = set(roles_used(workspace, loaded.spec))
    rows = [r for r in role_prices(workspace, settings.profile) if isinstance(r, RolePrice)]
    priced = all(r.price is not None for r in rows if r.role in used)
    found = lab_problems(
        loaded.spec,
        f"experiments/{loaded.name}.yaml",
        badges={a.id: a.badges for a in workspace.agents},
        options=tuple(workspace.models.options.get(settings.profile, {})),
        priced=priced,
        validation=validation,
        lab_runners=tuple(workspace.models.lab_runners.get(settings.profile, {})),
        seats=seats,
    )
    if found:
        _exit_with(found)


def _log(settings: Settings, run: str) -> Log:
    """A run's log from the store (design note 150 §8), its complete lines on the file store
    (note 094); none when there is no such run or it does not load."""
    return read_log(stores_of(settings), run)


def _exists(settings: Settings, run: str) -> bool:
    return stores_of(settings).runs.log(run) is not None


def _on_files(settings: Settings) -> bool:
    """Whether the record is the data directory's files (`HABITAT_STORE=files`)."""
    return data_dir_of(stores_of(settings)) is not None


def chain_scope(name: str, *, simulated: bool) -> str:
    """Where a chain's report is stored: `chain:<experiment>` (on the file store
    `chain-<experiment>/`); a simulated chain's is `sim-chain-<experiment>`, the directory it
    always had on the file store."""
    return f"sim-chain-{name}" if simulated else f"chain:{name}"


def _load(settings: Settings, name: str, *, simulate: bool = False) -> LoadedLab:
    """The spec, resolved on the run's profile; a synthetic world serves nothing, so it
    resolves on the spec's own (note 123)."""
    path = spec_file(settings.root, settings.workspace.habitat.constitution, name)
    found = load_layers(
        path, name, models=settings.workspace.models,
        profile=None if simulate else settings.profile,
    )  # fmt: skip
    if isinstance(found, tuple):
        _exit_with(found)
        raise AssertionError
    return found


def finished_reports(
    settings: Settings, name: str, spec: LabSpec, *, simulated: bool
) -> list[LabReport]:
    reports: list[LabReport] = []
    for seed in spec.seeds:
        log = _log(settings, lab_run_name(name, seed, simulated=simulated))
        found = lab_report(log) if log else None
        if found is not None:
            reports.append(found)
    return reports


def reproduce_lines(name: str, seed: int, settings: Settings, loaded: LoadedLab) -> tuple[str, ...]:
    run = lab_run_name(name, seed)
    prices = settings.workspace.prices
    # Design note 150 §8: on the database a run's log is no file; an export of it replays.
    replay = (
        f"`make export RUN={run}` and `make replay LOG=runs/{run}/events.jsonl`"
        if _on_files(settings)
        else f"`habitat export --run {run} --out exports/{run}` and `make replay LOG=exports/{run}`"
    )
    return (
        f"- Spec: `constitution/experiments/{name}.yaml`, digest `{loaded.digest}`",
        f"- Command: `make lab EXPERIMENT={name} SEED={seed} PROFILE={settings.profile}`",
        f"- Run: `{run}`; replay it with {replay}",
        f"- Prices: `prices.yaml`, retrieved {prices.retrieved if prices else 'unknown'}",
    )


def _print_phases(spec: LabSpec) -> None:
    """Design note 138: a phased chain's loops, one phase each, and how each decides."""
    layers = spec.layers
    attempts = {
        "model": f"every option one after another ({len(layers.model.options)})"
        if layers.model
        else "",
        "prompt": f"at most {layers.prompt.attempts} attempts" if layers.prompt else "",
        "harness": f"at most {layers.harness.attempts} attempts" if layers.harness else "",
        "environment": f"at most {layers.environment.attempts} attempts"
        if layers.environment
        else "",
    }
    order = [layer for layer in ("model", "prompt", "harness", "environment") if attempts[layer]]
    typer.echo(
        "Schedule (design note 138): one phase per learning loop, in the order "
        + ", ".join(order)
        + "; a settled model layer is skipped"
    )
    for number, layer in enumerate(order[: len(spec.seeds)], start=1):
        diagnose = (
            f", after a diagnosis on {spec.policy.diagnose} train tasks" if layer != "model" else ""
        )
        typer.echo(f"  loop {number}: the {layer} phase, {attempts[layer]}{diagnose}")
    typer.echo(
        "Every candidate plays the panel against the incumbent's outcomes and stops both ways "
        "(P(adopted on the full panel) below 5% or above 95%); a promotion is confirmed on "
        "fresh customers"
    )


def print_plan(loaded: LoadedLab, plan: Plan) -> None:
    """What a run would do, from the workspace and the spec's priors; spends nothing."""
    spec = loaded.spec
    rate = spec.budget.usd_per_eur
    found = costing(spec, plan, lab_state(()), SpendTotal())
    needed = minimum(spec, plan)
    for line in plan_header(
        loaded.name, spec.agent, spec.departments, plan.profile, publishable=plan.publishable
    ):
        typer.echo(line)
    caps: list[str] = []
    if spec.budget.eur is not None:
        caps.append(f"€{spec.budget.eur:.2f} (${spec.budget.usd:.2f} at {rate} dollars per euro)")
    if spec.budget.tokens is not None:
        caps.append(f"{spec.budget.tokens:,} tokens")
    typer.echo(
        f"Budget per run: {' and '.join(caps)}; {len(spec.seeds)} seed(s) {list(spec.seeds)}"
    )
    typer.echo(
        f"Panel: {len(plan.panel)} episodes ({spec.panel.tasks} validation tasks x "
        f"{spec.panel.repeats}); an episode estimated at ${found.episode[0]:.3f} and "
        f"{found.episode[1]:,} tokens (prior until measured)"
    )
    if spec.chain:
        typer.echo(
            f"Chained (design note 131): {len(spec.seeds)} iterations, each learning from the one "
            f"before it; the budget is per iteration, "
            + (
                f"{spec.budget.tokens * len(spec.seeds):,} tokens in all"
                if spec.budget.tokens is not None
                else f"€{(spec.budget.eur or 0) * len(spec.seeds):.2f} in all"
            )
        )
    typer.echo(f"Adoption: {spec.policy.adoption} (design note 131 for frontier)")
    typer.echo("Models: " + ", ".join(f"{r} {m}" for r, m in sorted(plan.models.items())))
    if plan.options:
        typer.echo(
            "Options: "
            + ", ".join(
                f"{o} {m} (x{plan.relative.get(o, 1.0):.2f})"
                for o, m in sorted(plan.options.items())
            )
        )
    typer.echo(f"Baseline panel: ${len(plan.panel) * found.episode[0]:.2f}")
    if spec.policy.schedule == "phases":
        _print_phases(spec)
        return
    for layer, cost in found.steps.items():
        budget = found.budgets.get(layer, 0)
        rounds = f", rounds of {budget} episodes" if layer != "model" else ""
        searched = getattr(getattr(spec.layers, layer), "components", ())
        if searched:
            rounds += f" searching {', '.join(searched)}"
        typer.echo(f"  {layer:<12} first step ~${cost.usd:.2f} ({cost.episodes} episodes{rounds})")
    typer.echo(
        f"Final measurement reserve: ~${found.reserve.usd:.2f} ({found.reserve.episodes} sealed "
        f"episodes: sample {plan.measure_sample}, repeats {plan.measure_repeats})"
    )
    fits = spec.budget.usd is None or needed.usd * (1 + spec.budget.headroom) <= spec.budget.usd
    typer.echo(
        f"To measure every layer once: ~€{needed.usd / rate:.2f} ({needed.episodes} episodes) "
        f"with {spec.budget.headroom:.0%} headroom: {'fits' if fits else 'does NOT fit'} the budget"
    )


def run_layers(
    settings: Settings,
    name: str,
    *,
    seed: int | None,
    report_only: bool,
    plan_only: bool,
    simulate: bool,
    campaign: str | None,
    until: str | None = None,
) -> None:
    """One layer experiment: plan, simulate, run or report each seed (note 098); design note
    144: `until`, the experiment's deadline, reaches each run's plan."""
    loaded = _load(settings, name, simulate=simulate)
    spec = loaded.spec
    seeds = [seed] if seed is not None else list(spec.seeds)
    if report_only:
        for found in finished_reports(settings, name, spec, simulated=simulate):
            typer.echo(render_text(found))
            typer.echo("")
        chained = write_chain(settings, name, spec, simulated=simulate)
        if chained is not None:
            typer.echo(chained)
        return
    # Design note 098, decision 6: judges are off in layer runs.
    settings = dataclasses.replace(settings, judges=None)
    for chosen in seeds:
        experiment: Cap | None = None
        if campaign is not None:
            experiment = experiment_cap(settings, campaign, spec, lab_run_name(name, chosen))
            if experiment is None:
                return
        try:
            with round_stopping() as stopping:
                report = _run_seed(
                    settings, loaded, name, chosen, plan_only=plan_only, simulate=simulate,
                    stopping=stopping, experiment=experiment, until=until,
                )  # fmt: skip
        except LabRefusedError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=2) from error
        except (
            services.ServiceError,
            EpisodeError,
            RoundInterruptedError,
            LabInterruptedError,
        ) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=lab_exit_code(error)) from error
        if report is None:
            return
        run_id = lab_run_name(name, chosen, simulated=simulate)
        reproduce = reproduce_lines(name, chosen, settings, loaded)
        stored = _stored(
            functools.partial(write_report, stores_of(settings), run_id, report, reproduce),
            f"{run_id}'s lab report",
        )
        typer.echo("")
        typer.echo(render_text(report))
        if stored:
            typer.echo(
                f"\nReport: {run_id}/lab/report.md in the data directory"
                if _on_files(settings)
                else f"\nReport: {run_id}'s lab report, in the store"
            )
        chained = write_chain(settings, name, spec, simulated=simulate)
        if chained is not None:
            typer.echo("")
            typer.echo(chained)


def run_frontier(
    settings: Settings, name: str, *, seed: int | None, report_only: bool, plan_only: bool
) -> None:
    """A model frontier (design note 106): the spec checked against the workspace and the
    profile first (B106.1, B106.2); `--plan` prints each role's arms, the batch, an estimate
    per batch and the budget, spending nothing; `--report` prints recorded runs' frontiers;
    otherwise each seed runs in its own quarantined run, on the run's meter, and prints its
    frontier."""
    loaded = frontier.load_frontier(
        frontier.spec_path(settings, name),
        name,
        models=settings.workspace.models,
        profile=settings.profile,
    )
    if isinstance(loaded, tuple):
        _exit_with(loaded)
        raise AssertionError
    prepared = frontier.prepare(settings, loaded)
    if isinstance(prepared, tuple):
        _exit_with(prepared)
    if plan_only:
        for line in frontier.frontier_plan(settings, loaded):
            typer.echo(line)
        return
    seeds = [seed] if seed is not None else list(loaded.spec.seeds)
    if report_only:
        for chosen in seeds:
            text = frontier.frontier_report(settings, loaded, chosen)
            if text is not None:
                typer.echo(text)
                typer.echo("")
        return
    for chosen in seeds:
        run_id = frontier_run_name(name, chosen)
        try:
            meter = run_meter(settings, run_id)
        except LabRefusedError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=2) from error
        if meter.partial:
            typer.echo(METER_PARTIAL)
        try:
            result = frontier.run_frontier(
                dataclasses.replace(settings, meter=meter), services.require(settings.data_dir),
                loaded, chosen, progress=typer.echo,
            )  # fmt: skip
        except frontier.FrontierRefusedError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=2) from error
        except (services.ServiceError, EpisodeError, frontier.FrontierStoppedError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=lab_exit_code(error)) from error
        typer.echo(f"\nRun {result.run}")
        typer.echo(result.report)


def run_ladder(settings: Settings, name: str, *, report_only: bool, plan_only: bool) -> None:
    """A calibration ladder (design note 145 §1, B145.3): the settings' profile is the rung.
    `--plan` says what playing it would do and plays nothing; `--report` prints the ladder's
    report from its rungs' runs, whatever the profile; otherwise the rung is played, every
    validation task of the department at every seed, and the ladder's report follows."""
    loaded = calibration_ladder.load_ladder(settings, name)
    if isinstance(loaded, tuple):
        _exit_with(loaded)
        raise AssertionError
    if report_only:
        typer.echo(calibration_ladder.ladder_report(settings, loaded), nl=False)
        return
    if plan_only:
        for line in calibration_ladder.ladder_plan(settings, loaded):
            typer.echo(line)
        return
    try:
        calibration_ladder.play_rung(
            settings, services.require(settings.data_dir), loaded, progress=typer.echo
        )
    except calibration_ladder.LadderRefusedError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    except (services.ServiceError, EpisodeError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=lab_exit_code(error)) from error
    typer.echo("")
    typer.echo(calibration_ladder.ladder_report(settings, loaded), nl=False)


def comparison_seed(declared: tuple[int, ...], asked: int | None) -> int:
    """The seed a comparison's command acts on (design note 145, default 6): the one asked
    for, which must be among the spec's declared seeds when it declares any; without `--seed`,
    the first declared, else 0 as before. One registered run per seed."""
    if asked is None:
        return declared[0] if declared else 0
    if declared and asked not in declared:
        typer.echo(
            f"seed {asked} is not among the seeds the spec declares "
            f"({', '.join(str(s) for s in declared)}): a registered run is one of them",
            err=True,
        )
        raise typer.Exit(code=2)
    return asked


def run_comparison(
    settings: Settings,
    name: str,
    *,
    seed: int | None,
    report_only: bool,
    plan_only: bool,
    simulate: bool,
    factorial: bool,
) -> None:
    """A layer comparison (design note 105): `--plan` prints the registration as far as it
    resolves, the condition's coverage and shortfall with its cost, each layer's budget and
    the evaluation budget, and spends nothing; `--report` prints a recorded run's report from
    its log; otherwise the run (seed 0 unless `--seed`) registers, optimises, measures and
    claims, on the run's meter, and `--factorial` adds the factorial's window. `--simulate`
    plays the synthetic world."""
    loaded = comparison.load_comparison(
        comparison.spec_path(settings, name),
        name,
        models=settings.workspace.models,
        profile=None if simulate else settings.profile,
    )
    if isinstance(loaded, tuple):
        _exit_with(loaded)
        raise AssertionError
    chosen = comparison_seed(loaded.spec.seeds, seed)
    if report_only and seed is None and loaded.spec.seeds:
        # Design note 145 §1: without `--seed`, the experiment over the seeds it declares
        # ("k of 3 graduated"), then the full report of the last declared seed that ran.
        states = comparison.seed_states(settings, loaded, simulated=simulate)
        for line in replication_lines(name, loaded.spec.seeds, states):
            typer.echo(line)
        if not states:
            return
        chosen = [s for s in loaded.spec.seeds if s in states][-1]
        typer.echo("")
        typer.echo(
            f"The full report of seed {chosen} follows; for another seed's: "
            f"habitat experiment {name} --report --seed N."
        )
        typer.echo("")
    if report_only:
        text = comparison.comparison_report(settings, loaded, chosen, simulated=simulate)
        typer.echo(text if text is not None else f"no registered run of {name} for seed {chosen}")
        return
    # Design note 145 (B145.1, B145.2): what the run's profile refuses of the spec is refused
    # at the plan, before anything is resolved; a synthetic world reads the spec's own profile.
    profile = (loaded.spec.profile or settings.profile) if simulate else settings.profile
    refused = comparison.profile_refusals(settings.workspace, loaded, profile)
    if not simulate:
        # B145.3: the run registers only on the rung its calibration ladder picked.
        refused = (
            *refused,
            *calibration_ladder.ladder_refusals(
                settings, loaded.spec, f"experiments/{name}.yaml", profile
            ),
        )
    if refused:
        _exit_with(refused)
    if plan_only:
        # A pool's listing is the env runtime's: the plan reads it when the services run.
        running: services.Registry | None = None
        if not simulate and loaded.spec.held_out.pool is not None:
            try:
                running = services.require(settings.data_dir)
            except services.ServiceError:
                running = None
        lines = comparison.comparison_plan(
            settings, loaded, chosen, simulated=simulate, services=running
        )
        for line in lines:
            typer.echo(line)
        if any(line.startswith("refused") for line in lines):
            # Decision 5 of note 145's track A: a refused plan is not read as a plan.
            raise typer.Exit(code=2)
        return
    try:
        with round_stopping() as stopping:
            result = _comparison_run(settings, loaded, chosen, simulate, factorial, stopping)
    except (comparison.ComparisonRefusedError, LabRefusedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    except comparison.ComparisonInterruptedError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=EX_HELD) from error
    except (services.ServiceError, EpisodeError, RoundInterruptedError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=lab_exit_code(error)) from error
    typer.echo("")
    typer.echo(result.report)
    typer.echo(f"Report: {result.path.relative_to(settings.data_dir)} in the data directory")


def _comparison_run(
    settings: Settings,
    loaded: "comparison.LoadedComparison",
    seed: int,
    simulate: bool,
    factorial: bool,
    stopping: threading.Event,
) -> "comparison.ComparisonResult":
    if simulate:
        executor: comparison.Executor = comparison.SyntheticComparison.open(settings, loaded, seed)
    else:
        from habitat_control.shell.improve import subprocess_harness, subprocess_learner
        from habitat_control.shell.learners import learn_service, service_context, service_harness

        # Design note 145: the learners on the spec's lab runner, the meter on its cost axis.
        settings = comparison.run_settings(settings, loaded.spec)
        meter = run_meter(settings, comparison_run_name(loaded.name, seed))
        if meter.partial:
            typer.echo(METER_PARTIAL)
        registry = services.require(settings.data_dir)

        def context(round_id: str) -> Callable[..., object]:
            service = learn_service(registry, round_id, stopping)
            return service_context(service) if service else subprocess_learner()

        def harness(round_id: str) -> Callable[..., object]:
            service = learn_service(registry, round_id, stopping)
            return service_harness(service) if service else subprocess_harness()

        executor = comparison.StackComparison.open(
            dataclasses.replace(settings, meter=meter), registry, loaded, seed,
            learners=comparison.Learners(context=context, harness=harness),  # type: ignore[arg-type]
            progress=typer.echo, closing=stopping,
        )  # fmt: skip
    return comparison.run_comparison(
        settings, loaded, seed, executor, factorial=factorial, progress=typer.echo
    )


def run_meter(settings: Settings, run_id: str) -> RunMeter:
    """The run's meter (design note 103): the usage stream when the stack mounts it, else the
    archives (partial); a budgeted run on `fast` without the stream is refused (B103.3)."""
    path = stream_path(settings.environ)
    refusal = stream_refusal(settings.profile, path)
    if refusal is not None:
        raise LabRefusedError(refusal)
    run_dir = settings.data_dir / run_id
    since = datetime.now(UTC)
    stream = path if path is not None and path.parent.is_dir() else None
    return RunMeter.open(
        run_dir, run_id, stream, meter_prices(settings), since=since,
        born=run_born(run_dir) or since, stopped=lambda: budget_stop(run_dir, since),
    )  # fmt: skip


def _run_seed(
    settings: Settings,
    loaded: LoadedLab,
    name: str,
    seed: int,
    *,
    plan_only: bool,
    simulate: bool,
    stopping: threading.Event,
    experiment: Cap | None = None,
    until: str | None = None,
) -> LabReport | None:
    """One seed's run, or its plan only (none returned). `experiment` is the budget above
    the run's when it runs in a campaign (design note 103, B103.12)."""
    spec = loaded.spec
    run_id = lab_run_name(name, seed, simulated=simulate)
    if spec.scenarios:
        # Design note 143: a loop starts from the chain's last run of the processes, which its
        # executor reads; nothing is carried, but the loop before it must have finished.
        previous_finished(settings, name, spec, seed, simulate=simulate, plan_only=plan_only)
        carried = None
    else:
        carried = previous_iteration(
            settings, name, spec, seed, simulate=simulate, plan_only=plan_only
        )
    meter = None if simulate or plan_only else run_meter(settings, run_id)
    if meter is not None:
        settings = dataclasses.replace(settings, meter=meter)
        if meter.partial:
            typer.echo(METER_PARTIAL)
    if spec.team:
        # Design note 133: every episode of the run is played by the departments' teams.
        settings = dataclasses.replace(settings, teams=frozenset(spec.departments))
    if spec.scenarios:
        # Design note 143: every store with a team in org.yaml plays as that team.
        settings = dataclasses.replace(settings, teams=frozenset(settings.workspace.org.teams))
    if spec.lab_runner is not None:
        # Design note 142: every learner and the designer call the spec's lab runner model.
        settings = dataclasses.replace(settings, lab_runner=spec.lab_runner)
    store = ensure_run(settings, run_id, seed)
    sources = earlier_runs(settings, name, spec, seed, simulate=simulate)
    executor = (
        synthetic_scenarios(
            spec, seed, run_id,
            tuple((r, _log(settings, r)) for r in sources),
        )
        if simulate and spec.scenarios
        else SyntheticExecutor(
            spec=spec, seed=seed,
            earlier_runs=tuple((r, lab_state(_log(settings, r)).runs) for r in sources),
            earlier_logs=tuple((r, _log(settings, r)) for r in sources),
        )
        if simulate
        else _stack_executor(settings, run_id, spec, seed, stopping, sources)
    )  # fmt: skip
    if carried is not None and not plan_only and lab_state(store.read()).planned is None:
        executor.inherit(carried.start)
    plan = executor.plan()
    if not simulate:
        check_spec(settings, loaded, _panel_pool(plan, spec), seats=plan.stores)
    if plan_only and spec.scenarios:
        print_scenarios_plan(loaded, plan)
        if spec.baseline is not None and not simulate:
            typer.echo(_baseline_plan(settings, spec.baseline))
        return None
    if plan_only:
        print_plan(loaded, plan)
        if spec.baseline is not None and not simulate:
            typer.echo(_baseline_plan(settings, spec.baseline))
        return None
    runner = LabRunner(
        store=store, loaded=loaded, seed=seed, executor=executor,  # type: ignore[arg-type]
        commit=commit_of(settings.root), progress=typer.echo, synthetic=simulate,
        metering=meter, experiment=experiment, carried=carried, until=until,
    )  # fmt: skip
    return runner.run()


def earlier_runs(
    settings: Settings, name: str, spec: LabSpec, seed: int, *, simulate: bool
) -> tuple[str, ...]:
    """B137.10, B137.11: the runs a chained iteration's start may reuse episodes from, newest
    first: the chain's earlier iterations, then the baseline condition its spec names (its
    latest version's run); those that exist."""
    if spec.start is not None:
        # Design note 156, amendment of 7 Dec 2026 (B156.25): the start run alone.
        return (spec.start,) if _exists(settings, spec.start) else ()
    found: list[str] = []
    if spec.chain and seed in spec.seeds:
        before = spec.seeds[: spec.seeds.index(seed)]
        found.extend(lab_run_name(name, s, simulated=simulate) for s in reversed(before))
    if spec.baseline is not None and not simulate:
        # Design note 154 §7 (B154.13): once the first loop has started, only its baseline.
        pinned = pinned_baseline(settings, name, spec)
        found.extend((pinned,) if pinned else baseline_runs(settings, spec.baseline.lineage))
    return tuple(r for r in found if _exists(settings, r))


def pinned_source(log: Log) -> str | None:
    """Design note 154 §7: the baseline condition's run a loop's start copied, if any."""
    return next(
        (
            e.payload.source
            for e in log
            if isinstance(e.payload, ScenariosRan) and e.payload.purpose == "start"
            and e.payload.source is not None and e.payload.source.startswith("baseline-")
        ),
        None,
    )  # fmt: skip


def pinned_baseline(settings: Settings, name: str, spec: LabSpec) -> str | None:
    """Design note 154 §7 (B154.13): the baseline condition's run an experiment is pinned to:
    the one its first loop's start copied; none before that start is recorded (B154.16)."""
    if spec.baseline is None or not spec.seeds:
        return None
    first = lab_run_name(name, spec.seeds[0])
    return pinned_source(_log(settings, first)) if _exists(settings, first) else None


def version_of_run(run: str) -> int | None:
    """The version a baseline condition's run (`baseline-<lineage>-v<n>`) measured."""
    _, _, number = run.rpartition("-v")
    return int(number) if number.isdigit() else None


def baseline_runs(settings: Settings, lineage: str) -> tuple[str, ...]:
    """The runs a lineage's versions were measured in, the newest version first."""
    prefix = f"baseline-{lineage}-v"
    numbered = [
        (int(run.removeprefix(prefix)), run)
        for run in stores_of(settings).runs.names()
        if run.startswith(prefix) and run.removeprefix(prefix).isdigit()
    ]
    return tuple(name for _, name in sorted(numbered, reverse=True))


def previous_finished(
    settings: Settings, name: str, spec: LabSpec, seed: int, *, simulate: bool, plan_only: bool
) -> None:
    """B131.2 for a loop over the scenarios: the loop before it must have finished."""
    before = spec.previous_seed(seed)
    if before is None:
        return
    previous = lab_run_name(name, before, simulated=simulate)
    if lab_state(_log(settings, previous)).finished is not None:
        return
    text = (
        f"learning loop {spec.seeds.index(seed) + 1} of {name} starts from {previous}, which has "
        "not finished: run it first"
    )
    if plan_only:
        typer.echo(f"{text}; planned without it")
        return
    raise LabRefusedError(text)


def print_scenarios_plan(loaded: LoadedLab, plan: Plan) -> None:
    """Design note 143: what an experiment over the scenarios would do, and what its layout
    exercises (B143.8); spends nothing."""
    spec = loaded.spec
    typer.echo(f"Experiment {loaded.name}: every scenario once, then a learning loop per agent")
    checkpoint = (
        "every 4 loops on the evaluation layout"
        if spec.checkpoint_on
        else "once on the evaluation layout, after the chain stops"
        if spec.checkpoint_final
        else "off"
    )
    typer.echo(
        f"Profile {plan.profile}; at most {len(spec.seeds)} learning loops; checkpoint {checkpoint}"
    )
    typer.echo("Agents: " + ", ".join(f"{a} ({s})" for a, s in plan.stores.items()))
    model = spec.layers.model
    if model is not None:
        # Design note 144 §3: the planner shortlists from the catalogue in an agent's first loop.
        source = "the profile's" if model.from_profile else "the spec's"
        typer.echo(
            f"Model catalogue ({source}): {', '.join(model.options)}; each agent's first loop "
            f"screens a shortlist of at most {model.shortlist_size}"
            + (f"; left out: {', '.join(model.leave_out)}" if model.leave_out else "")
        )
    coverage = plan.coverage
    if coverage is None:
        typer.echo("The layout's coverage needs the env runtime: start the stack")
        return
    for journey in coverage.layout:
        visits = "; ".join(f"{v.store} {v.task} ({', '.join(v.processes)})" for v in journey.visits)
        typer.echo(f"  {journey.scenario}: {visits}")
    for agent in coverage.agents:
        gaps = ", ".join(agent.gaps) or "none"
        typer.echo(f"  {agent.agent} at {agent.store}: exercised "
                   f"{', '.join(agent.exercised) or 'nothing'}; not exercised: {gaps}")  # fmt: skip
    typer.echo("Tasks the evaluation layout shares: " + (", ".join(coverage.shared) or "none"))


def previous_iteration(
    settings: Settings, name: str, spec: LabSpec, seed: int, *, simulate: bool, plan_only: bool
) -> Carried | None:
    """Design note 131: what a chained iteration takes from the one before it; none for the
    first, or without a chain. B131.2: an iteration whose previous one has not finished is
    refused before anything is recorded (a plan says so and plans without it)."""
    before = spec.previous_seed(seed)
    if before is None:
        return None
    previous = lab_run_name(name, before, simulated=simulate)
    log = _log(settings, previous)
    if lab_state(log).finished is None:
        text = (
            f"iteration {spec.seeds.index(seed) + 1} of {name} learns from {previous}, which has "
            "not finished: run it first"
        )
        if plan_only:
            typer.echo(f"{text}; planned without it")
            return None
        raise LabRefusedError(text)
    return carry_over(log, spec, previous, spec.seeds.index(seed) + 1)


def write_chain(settings: Settings, name: str, spec: LabSpec, *, simulated: bool) -> str | None:
    """B131.18: the chain's trajectory over its finished iterations, returned, and stored as
    the chain's report (on the file store `chain-<name>/report.md`, beside its runs, after
    every loop; on the record once, when the last loop has finished); none without a chain or
    a report."""
    if not spec.chain:
        return None
    finished = finished_reports(settings, name, spec, simulated=simulated)
    found = chain_report(finished)
    if found is None:
        return None
    text = render_chain(found)
    stores = stores_of(settings)
    reports = stores.reports
    scope = chain_scope(name, simulated=simulated)
    # A report is written once (note 150 §3): on the record the chain's is stored when its last
    # loop has finished; the file store rewrites its file after every loop, as before.
    if len(finished) < len(spec.seeds) and data_dir_of(stores) is None:
        return text

    def put() -> None:
        reports.put(scope, "chain", "json", found.model_dump_json(indent=2))
        reports.put(scope, "chain", "md", text)

    _stored(put, f"{name}'s chain report")
    return text


def _stored(write: Callable[[], None], what: str) -> bool:
    """Store a written-once report; a store that refuses it (one already written with another
    body, design note 150 §7) is said on standard error, and the run goes on."""
    try:
        write()
    except StoreError as error:
        typer.echo(f"{what} was not stored: {error}", err=True)
        return False
    return True


def _panel_pool(plan: Plan, spec: LabSpec) -> dict[str, tuple[str, ...]]:
    return {d: tuple(i.task_id for i in plan.panel if i.department == d) for d in spec.departments}


def _stack_executor(  # type: ignore[no-untyped-def]
    settings: Settings,
    run_id: str,
    spec: LabSpec,
    seed: int,
    stopping: threading.Event,
    sources: tuple[str, ...] = (),
):
    from habitat_control.shell.environments import subprocess_searcher
    from habitat_control.shell.improve import (
        ContextLearner,
        HarnessLearner,
        subprocess_attempt,
        subprocess_harness,
        subprocess_learner,
        subprocess_plan,
    )
    from habitat_control.shell.lab_stack import Attempter, LabLearners, Planner, StackExecutor
    from habitat_control.shell.lab_stack_scenarios import ScenariosStackExecutor
    from habitat_control.shell.learners import (
        learn_service,
        service_attempt,
        service_context,
        service_harness,
        service_plan,
    )

    registry = services.require(settings.data_dir)

    def context(round_id: str) -> ContextLearner:
        service = learn_service(registry, round_id, stopping)
        return service_context(service) if service else subprocess_learner()

    def harness(round_id: str) -> HarnessLearner:
        service = learn_service(registry, round_id, stopping)
        return service_harness(service) if service else subprocess_harness()

    def planner(round_id: str) -> Planner:
        service = learn_service(registry, round_id, stopping)
        return service_plan(service) if service else subprocess_plan()

    def attempter(round_id: str) -> Attempter:
        service = learn_service(registry, round_id, stopping)
        return service_attempt(service) if service else subprocess_attempt()

    made = ScenariosStackExecutor if spec.scenarios else StackExecutor
    return made(
        settings=settings, services=registry, run_id=run_id, spec=spec, seed=seed,
        learners=LabLearners(
            context=context, harness=harness, searcher=subprocess_searcher(),
            planner=planner, attempter=attempter,
        ),
        progress=typer.echo, closing=stopping, sources=sources,
    )  # fmt: skip


# --- Campaigns -------------------------------------------------------------------------------


def _campaign(settings: Settings, name: str) -> CampaignSpec:
    path = spec_file(settings.root, settings.workspace.habitat.constitution, name)
    found = load_campaign_file(path, name)
    if isinstance(found, tuple):
        _exit_with(found)
        raise AssertionError
    return found


def campaign_runs(campaign: CampaignSpec) -> tuple[str, ...]:
    return tuple(lab_run_name(r.experiment, seed) for r in campaign.runs for seed in r.seeds)


def campaign_spent(settings: Settings, campaign: CampaignSpec, without: str | None = None) -> float:
    """Dollars the campaign's runs spent so far, `without` one of them: every run's meter,
    finished or not, the measurement and failed episodes included (design note 103, B103.12).
    Without the usage stream, each run's recorded spend (a partial meter)."""
    runs = tuple(r for r in campaign_runs(campaign) if r != without)
    path = stream_path(settings.environ)
    if path is not None and path.parent.is_dir():
        metered = fold(StreamReader(path).read(), settings.workspace.prices)
        measured = 0.0
        for run_id in runs:
            state = lab_state(_log(settings, run_id))
            measured += state.measured.spend.usd if state.measured is not None else 0.0
        return round(experiment_spend(metered, runs) + measured, 6)
    total = 0.0
    for run_id in runs:
        log = _log(settings, run_id)
        stopped = next(
            (
                e.payload
                for e in reversed(log)
                if isinstance(e.payload, LabStopped) and e.payload.layer is None
            ),
            None,
        )
        if stopped is not None and stopped.spend is not None:
            total += stopped.spend.usd
        else:
            state = lab_state(log)
            total += sum(s.spend.usd for s in state.steps)
            total += state.measured.spend.usd if state.measured is not None else 0.0
    return round(total, 6)


def experiment_cap(settings: Settings, name: str, spec: LabSpec, run_id: str) -> Cap | None:
    """B103.12: the campaign's budget above a run, when the run may start: every run's
    metered spend, this run's remaining cap (its cap less what it spent, when it resumes) and
    the campaign's reserve fit the campaign's cap. Says why not, and returns none."""
    campaign = _campaign(settings, name)
    others = campaign_spent(settings, campaign, without=run_id)
    spent = campaign_spent(settings, campaign)
    rate = campaign.budget.usd_per_eur
    found = (
        experiment_admission(
            spent=spent, run_cap=spec.budget.usd, run_spent=max(spent - others, 0.0),
            cap=campaign.budget.usd, reserve_share=campaign.budget.reserve_share,
        )
        if spec.budget.usd is not None
        else None
    )  # fmt: skip
    if found is not None and found.admitted:
        return Cap(
            name="experiment", cap=campaign.budget.usd, reserve=found.reserved, others=others
        )
    remaining = found.remaining if found is not None else 0.0
    typer.echo(
        f"campaign {name}: €{spent / rate:.2f} spent of €{campaign.budget.eur:.2f}, "
        f"€{(found.reserved if found else 0.0) / rate:.2f} reserved; this run's remaining "
        f"€{remaining / rate:.2f} no longer fits, so it does not start"
    )
    return None


def run_campaign(
    settings: Settings, name: str, *, report_only: bool, simulate: bool = False
) -> None:
    """Every run of the campaign in order, each only while the cap fits; then the pooled
    report (B098.13, B098.14). `simulate` plays them all on the synthetic world."""
    campaign = _campaign(settings, name)
    if not report_only:
        for run in campaign.runs:
            for seed in run.seeds:
                run_id = lab_run_name(run.experiment, seed, simulated=simulate)
                if lab_state(_log(settings, run_id)).finished:
                    continue
                run_layers(
                    settings, run.experiment, seed=seed, report_only=False, plan_only=False,
                    simulate=simulate, campaign=None if simulate else name,
                )  # fmt: skip
    reports: list[LabReport] = []
    for run in campaign.runs:
        loaded = _load(settings, run.experiment)
        reports.extend(
            r
            for r in finished_reports(settings, run.experiment, loaded.spec, simulated=simulate)
            if r.seed in run.seeds
        )
    found = campaign_report(reports, cap_usd=campaign.budget.usd)
    typer.echo("")
    typer.echo(render_campaign(found))
    folder = settings.data_dir / f"{'sim-' if simulate else ''}campaign-{name}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(found.model_dump_json(indent=2), encoding="utf-8")
    (folder / "report.md").write_text(
        f"# Campaign `{name}`\n\n{render_campaign_markdown(found)}\n", encoding="utf-8"
    )


def _baseline_plan(settings: Settings, chosen: ExperimentBaseline) -> str:
    """Design note 134 (B134.6): what a submission would do to the experiment's baseline,
    recording nothing; without the services, that the submission scans."""
    from habitat_control.shell import services
    from habitat_control.shell.baselines import BaselineError, condition_of, generate

    head = f"Baseline (design note 134): {chosen.lineage}, measured under €{chosen.budget_eur:g}"
    try:
        running = services.require(settings.data_dir)
        would = generate(settings, running, chosen.lineage, record=False)
        if would is not None:
            return f"{head}; a submission generates version {would.version} and measures it first"
        found = condition_of(settings, running, chosen.lineage)
    except (services.ServiceError, BaselineError) as error:
        return f"{head}; a submission scans the workspace first ({error})"
    missing = len(found.coverage.missing)
    return f"{head}; version {found.version.number} holds" + (
        f", its condition lacks {missing} episodes, measured first" if missing else ", measured"
    )


def lab_specs(settings: Settings, name: str, kind: str) -> list[LabSpec]:
    """The layers specs a submission runs: the experiment's, or every run's of a campaign."""
    if kind == "campaign":
        return [_load(settings, run.experiment).spec for run in _campaign(settings, name).runs]
    return [_load(settings, name).spec]


def lab_jobs(
    settings: Settings,
    name: str,
    kind: str,
    *,
    workspace: str,
    direct: bool,
    until: str | None = None,
) -> tuple[Job, ...]:
    """One `lab` job per seed (a campaign: per run and seed), each after the one before, so the
    runs share the backends' slots in turn and a campaign's cap is read between runs. A
    frontier's seeds are its spec's; a comparison runs one seed. The job's command is
    `habitat experiment <name> --seed N`, which dispatches on the spec's kind."""
    if kind == "frontier":
        found = frontier.load_frontier(
            frontier.spec_path(settings, name),
            name,
            models=settings.workspace.models,
            profile=settings.profile,
        )
        if isinstance(found, tuple):
            _exit_with(found)
            raise AssertionError
        specs = [LabJob(experiment=name, seed=seed, arm="frontier") for seed in found.spec.seeds]
    elif kind == "comparison":
        loaded = comparison.load_comparison(
            comparison.spec_path(settings, name),
            name,
            models=settings.workspace.models,
            profile=settings.profile,
        )
        if isinstance(loaded, tuple):
            _exit_with(loaded)
            raise AssertionError
        # Design note 145: what the profile refuses of the spec is refused at submission
        # (B145.1, B145.2); of the seeds a spec declares, one is submitted at a time, the
        # first whose run has not claimed yet (default 6: one registered run a night).
        refused = (
            *comparison.profile_refusals(settings.workspace, loaded, settings.profile),
            *calibration_ladder.ladder_refusals(
                settings, loaded.spec, f"experiments/{name}.yaml", settings.profile
            ),
        )
        if refused:
            _exit_with(refused)
        chosen = comparison.next_seed(settings, loaded)
        if chosen is None:
            typer.echo(
                f"every seed {name} declares has a finished run "
                f"({', '.join(str(s) for s in loaded.spec.seeds)}): declare another to run again",
                err=True,
            )
            raise typer.Exit(code=2)
        specs = [LabJob(experiment=name, seed=chosen, arm="comparison")]
    elif kind == "configuration_frontier":
        found_cf = cfrontier.load_cfrontier(
            cfrontier.spec_path(settings, name), name, models=settings.workspace.models,
            profile=settings.profile,
        )  # fmt: skip
        if isinstance(found_cf, tuple):
            _exit_with(found_cf)
            raise AssertionError
        specs = [
            LabJob(experiment=name, seed=seed, arm="cfrontier") for seed in found_cf.spec.seeds
        ]
    elif kind == "campaign":
        campaign = _campaign(settings, name)
        specs = [
            LabJob(experiment=run.experiment, seed=seed, campaign=name)
            for run in campaign.runs
            for seed in run.seeds
        ]
    else:
        # Design note 144 §6: every loop's job carries the experiment's deadline.
        specs = [
            LabJob(experiment=name, seed=seed, until=until)
            for seed in _load(settings, name).spec.seeds
        ]
    salt = f"{datetime.now(UTC).isoformat()}-{os.getpid()}"
    jobs: list[Job] = []
    for spec in specs:
        jobs.append(
            make_job(
                spec,
                workspace=settings.workspace,
                workspace_path=workspace,
                profile=settings.profile,
                direct=direct,
                salt=salt,
                needs=(jobs[-1].id,) if jobs else (),
            )
        )
    return tuple(jobs)


# --- The configuration frontier (design note 123) ---------------------------------------------


def run_configuration_frontier(
    settings: Settings,
    name: str,
    *,
    seed: int | None,
    report_only: bool,
    plan_only: bool,
    simulate: bool,
) -> None:
    """A configuration frontier (design note 123): `--plan` prints each agent's arms, its
    configurations, tuning episodes, held-out tasks and the token budget, and spends nothing;
    `--report` prints a recorded run's report; otherwise each seed runs in its own quarantined
    run, resuming after its last recorded step. `--simulate` plays the synthetic world."""
    from habitat_core.cfrontier import cfrontier_run_name, fold_cfrontier
    from habitat_core.cfrontier_report import render_cfrontier

    loaded = cfrontier.load_cfrontier(
        cfrontier.spec_path(settings, name), name, models=settings.workspace.models,
        profile=None if simulate else settings.profile,
    )  # fmt: skip
    if isinstance(loaded, tuple):
        _exit_with(loaded)
        raise AssertionError
    spec = loaded.spec
    seeds = [seed] if seed is not None else list(spec.seeds)
    if plan_only:
        for line in cfrontier_plan(spec, loaded.digest):
            typer.echo(line)
        return
    for chosen in seeds:
        run_id = cfrontier_run_name(name, chosen, simulated=simulate)
        if report_only:
            log = _log(settings, run_id)
            state = fold_cfrontier(log)
            if state.registration is None:
                typer.echo(f"{run_id}: not registered yet", err=True)
                continue
            prices = settings.workspace.prices
            typer.echo(
                render_cfrontier(
                    state, experiment=name, run=run_id,
                    prices_date=prices.retrieved if prices else None, seed=chosen,
                ).markdown
            )  # fmt: skip
            continue
        try:
            with round_stopping() as stopping:
                executor = _cfrontier_executor(settings, loaded, chosen, simulate, stopping)
                result = cfrontier.run_cfrontier(
                    settings, loaded, chosen, executor, progress=typer.echo
                )
        except cfrontier.CfRefusedError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=2) from error
        except (services.ServiceError, EpisodeError, RoundInterruptedError) as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=lab_exit_code(error)) from error
        typer.echo(result.report.markdown)
        typer.echo(f"report: {result.path}")


def _cfrontier_executor(
    settings: Settings,
    loaded: cfrontier.LoadedCf,
    seed: int,
    simulate: bool,
    stopping: threading.Event,
) -> cfrontier.Executor:
    from habitat_core.cfrontier import cfrontier_run_name

    if simulate:
        return cfrontier.SyntheticCfExecutor(
            run_id=cfrontier_run_name(loaded.name, seed, simulated=True), seed=seed
        )
    from habitat_control.shell.improve import subprocess_harness, subprocess_learner
    from habitat_control.shell.learners import learn_service, service_context, service_harness

    registry = services.require(settings.data_dir)

    def context(round_id: str) -> Callable[..., object]:
        service = learn_service(registry, round_id, stopping)
        return service_context(service) if service else subprocess_learner()

    def harness(round_id: str) -> Callable[..., object]:
        service = learn_service(registry, round_id, stopping)
        return service_harness(service) if service else subprocess_harness()

    return cfrontier.stack_executor(
        settings, registry, loaded, seed,
        learners=cfrontier.Learners(context=context, harness=harness),
        progress=typer.echo, closing=stopping,
    )  # fmt: skip


def cfrontier_plan(spec: CfSpec, digest: str) -> list[str]:
    """What a run would do, spending nothing."""
    lines = [
        f"Configuration frontier on the {spec.profile} profile, spec {digest[:19]}"
        + (" (a dev run, not a result)" if spec.dev else ""),
        f"Budget: {spec.budget.tokens:,} tokens, {spec.budget.reserve_share:.0%} in reserve; "
        f"blocks of {spec.statistics.block} held-out tasks, at most {spec.statistics.cap}.",
    ]
    for agent in spec.agents:
        tuning = sum(r.episodes for r in (agent.tuning.context, agent.tuning.harness) if r)
        held = min(spec.statistics.cap, agent.held_out.limit or spec.statistics.cap)
        configs = 2 * len(agent.arms)
        episodes = len(agent.arms) * tuning + configs * held
        lines.append(
            f"- {agent.agent} ({agent.department}, share {agent.budget_share:.0%}): "
            f"{len(agent.arms)} arms, {configs} configurations; tuning {tuning} episodes per arm; "
            f"up to {held} held-out tasks; about {episodes} episodes, "
            f"{episodes * spec.priors.episode_tokens:,} tokens at the prior"
        )
        for arm in agent.arms:
            label = "baseline" if arm.option is None else "arm"
            lines.append(f"  - {label}: {arm.model} @ {arm.reasoning}")
    return lines
