# The command line's shared helpers (the workspace, the run's store) live in `cli`, whose
# module registers these commands; they are private there and shared here on purpose.
# pyright: reportPrivateUsage=false
"""People in the loop and the scorecard on the command line (design notes 059, 061, 062).

    habitat review EPISODE --verdict ok|rework|grade_wrong --note TEXT
    habitat requests list | answer SEQ --approve|--decline|--review V|--keep|--roll-back|...
    habitat person answer --scripted FIXTURE
    habitat person serve [--run R]... (--scripted FIXTURE | --persona NAME...)   (note 083)
    habitat person check                                                       (note 084)
    habitat jobs submit person [--run R]... (--scripted FIXTURE | --persona NAME...)
    habitat scorecard
    habitat rescore --log PATH --decision SEQ

Registered on the main command line by `habitat_control.cli`.
"""

import sys
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import httpx
import typer
from habitat_core.simulated import ScriptAnswerer

from habitat_control.ports import EventStore

if TYPE_CHECKING:
    from habitat_core.people import PeopleRouting, PersonAnswer
    from habitat_core.scorecard import Scorecard
    from habitat_core.simulated import Answerer
    from habitat_core.workspace import Workspace

    from habitat_control.shell.persons import Mind, TickReport

requests_app = typer.Typer(
    help="Requests to people: what was raised, by route and loop, and answering them (note 061).",
    no_args_is_help=True,
)
person_app = typer.Typer(
    help="A simulated person answering requests: the scripted person (note 061), the person "
    "job in the stack and the workspace's personas (notes 083 and 084).",
    no_args_is_help=True,
)

WorkspaceOption = Annotated[Path, typer.Option(help="Workspace directory.")]
RunOption = Annotated[
    str | None, typer.Option(help="Run to record in; default: the workspace's own run.")
]


def _run(workspace: Path, run: str | None) -> "tuple[EventStore, PeopleRouting]":
    from habitat_control.cli import _workspace_or_exit, event_store_for
    from habitat_control.shell.people import RoutingError, load_routing

    loaded = _workspace_or_exit(workspace)
    try:
        routing = load_routing(workspace.resolve() / loaded.habitat.constitution)
    except RoutingError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    return event_store_for(run or loaded.habitat.name), routing


def review(
    episode: Annotated[str, typer.Argument(help="An episode id, or a case id on the floor.")],
    verdict: Annotated[str, typer.Option(help="ok, rework or grade_wrong.")],
    note: Annotated[str, typer.Option(help="What you saw, for the log.")] = "",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Review an episode as a person (note 059): it names the open request on it, if any, and
    clears a handed-off case from the review desk."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.people import review_in_run

    if verdict not in ("ok", "rework", "grade_wrong"):
        typer.echo("the verdict is ok, rework or grade_wrong", err=True)
        raise typer.Exit(code=2)
    store, routing = _run(workspace, run)
    result = review_in_run(store, episode, verdict, note, operator(), routing)  # type: ignore[arg-type]
    if isinstance(result, str):
        typer.echo(f"refused: {result}", err=True)
        raise typer.Exit(code=1)
    request = getattr(store.read()[result].payload, "request", None)
    named = f", answering the request at seq {request}" if request is not None else ""
    typer.echo(f"reviewed {episode}: {verdict} (seq {result}){named}")


def _waited(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    return f"{seconds:,.0f}s" if seconds < 3600 else f"{seconds / 3600:,.1f}h"


@requests_app.command("list")
def requests_list(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
    every: Annotated[bool, typer.Option("--all", help="Answered and withdrawn ones too.")] = False,
) -> None:
    """Requests to people in the run, open ones first: route, loop, why, the subject, who may
    answer, and how long each waited."""
    from habitat_core.requests import request_rows

    store, _ = _run(workspace, run)
    rows = request_rows(store.read())
    shown = rows if every else tuple(r for r in rows if r.state == "open")
    if not shown:
        typer.echo("no request is open" if not every else "no request was raised")
    for row in shown:
        who = "real or simulated" if "simulated_person" in row.answerers else "real only"
        version = (
            f", {row.answerer_digest.removeprefix('sha256:')[:12]}" if row.answerer_digest else ""
        )
        answered = f" by {row.answerer} ({row.answered_by}{version})" if row.answered_by else ""
        typer.echo(
            f"seq {row.seq:5} {row.state:9} {row.route:11} {row.loop:3} {row.reason:16} "
            f"{row.subject.kind} {row.subject.id[:16]:16} {who:17} "
            f"{row.agent or '-':8} {_waited(row.waited)}{answered}  {row.note}"
        )
    counts: dict[tuple[str, str, str], int] = {}
    for row in rows:
        key = (row.route, row.loop, row.state)
        counts[key] = counts.get(key, 0) + 1
    if rows:
        summary = ", ".join(f"{r}/{lp} {s} {n}" for (r, lp, s), n in sorted(counts.items()))
        typer.echo(f"{len(rows)} raised: {summary}")


def _answer_of(
    approve: bool,
    decline: bool,
    review_verdict: str | None,
    keep: bool,
    roll_back: bool,
    acknowledge: bool,
    approve_plugin: bool,
    text: str,
) -> "PersonAnswer":
    from habitat_core.people import (
        Acknowledge,
        Approve,
        ApprovePlugin,
        Decline,
        Keep,
        Review,
        RollBack,
    )

    chosen = [
        a
        for flag, a in (
            (approve, lambda: Approve(reason=text or "approved by a person")),
            (decline, lambda: Decline(reason=text or "declined by a person")),
            (review_verdict is not None, lambda: Review(verdict=review_verdict, note=text)),  # type: ignore[arg-type]
            (keep, lambda: Keep(note=text)),
            (roll_back, lambda: RollBack(reason=text or "rolled back by a person")),
            (acknowledge, lambda: Acknowledge(note=text)),
            (approve_plugin, lambda: ApprovePlugin(reason=text or "approved by a person")),
        )
        if flag
    ]
    if len(chosen) != 1:
        typer.echo("give exactly one answer", err=True)
        raise typer.Exit(code=2)
    return chosen[0]()


@requests_app.command("answer")
def requests_answer(
    request: Annotated[int, typer.Argument(help="The request's seq.")],
    approve: Annotated[bool, typer.Option("--approve", help="A decision: promote.")] = False,
    decline: Annotated[bool, typer.Option("--decline", help="A decision: decline.")] = False,
    review_verdict: Annotated[
        str | None, typer.Option("--review", help="An episode: ok, rework or grade_wrong.")
    ] = None,
    keep: Annotated[bool, typer.Option("--keep", help="A promotion: keep it.")] = False,
    roll_back: Annotated[bool, typer.Option("--roll-back", help="A promotion: undo it.")] = False,
    acknowledge: Annotated[bool, typer.Option("--acknowledge", help="An alarm: seen.")] = False,
    approve_plugin: Annotated[
        bool, typer.Option("--approve-plugin", help="A plugin: approve it.")
    ] = False,
    text: Annotated[str, typer.Option("--note", help="Why, for the log.")] = "",
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """Answer one request as a person, through the same entry point every answerer uses."""
    from habitat_control.shell.contexts import operator
    from habitat_control.shell.people import answer_in_run

    answer = _answer_of(
        approve, decline, review_verdict, keep, roll_back, acknowledge, approve_plugin, text
    )
    store, routing = _run(workspace, run)
    result = answer_in_run(store, request, answer, operator(), routing)
    if isinstance(result, str):
        typer.echo(f"refused: {result}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"answered the request at seq {request}: {answer.kind} (seq {result})")


@person_app.command("answer")
def person_answer(
    scripted: Annotated[Path, typer.Option(help="The scripted person's fixture file.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
) -> None:
    """The scripted person answers every open request it may, as a simulated person; requests
    only real people may answer are left, and said so."""
    from habitat_control.shell.people import RoutingError, answer_scripted, load_script

    try:
        script = load_script(scripted)
    except RoutingError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    store, routing = _run(workspace, run)
    report = answer_scripted(store, script, routing)
    typer.echo(f"{script.id} answered {len(report.answered)} request(s) as a simulated person")
    for request, why in report.refused:
        typer.echo(f"  refused at seq {request}: {why}", err=True)
    for skipped in report.skipped:
        typer.echo(f"  skipped seq {skipped.request}: {skipped.why}")
    typer.echo(f"skipped {len(report.skipped)} request(s)")
    if report.refused:
        raise typer.Exit(code=1)


# --- The simulated person in the stack (notes 083 and 084) ------------------------------------

RunsOption = Annotated[
    list[str] | None,
    typer.Option("--run", help="A run to serve (repeat); default: the workspace's own run."),
]
ScriptedOption = Annotated[
    str | None, typer.Option("--scripted", help="Scripted mode: the scripted person's fixture.")
]
PersonaOption = Annotated[
    list[str] | None,
    typer.Option("--persona", help="Model mode: a persona to answer as (repeat); default: all."),
]
IntervalOption = Annotated[float, typer.Option(min=1, max=3600, help="Seconds between ticks.")]
ProfileOption = Annotated[str, typer.Option(help="Model profile (models.yaml).")]
DirectOption = Annotated[
    bool, typer.Option("--direct", help="Call models without the gateway (development only).")
]


def _answerer(
    workspace: Path, loaded: "Workspace", scripted: str | None, personas: list[str] | None,
    profile: str, direct: bool,
) -> "tuple[Answerer, Mind | None]":  # fmt: skip
    """The scripted person, or the workspace's personas with their endpoints (notes 083, 084)."""
    from habitat_core.people import script_digest
    from habitat_core.simulated import PersonaAnswerer, ScriptAnswerer, Voice, persona_digest

    from habitat_control.cli import _settings
    from habitat_control.shell import services
    from habitat_control.shell.judges import JudgesError, department_policies
    from habitat_control.shell.people import RoutingError, load_script
    from habitat_control.shell.persons import (
        Mind,
        PersonaError,
        chosen_personas,
        model_complete,
        policies_from,
        route_of,
    )
    from habitat_control.shell.runner import EpisodeError, resolve

    if scripted is not None:
        if personas:
            typer.echo("answer from a script or as personas, not both", err=True)
            raise typer.Exit(code=2)
        try:
            script = load_script(Path(scripted))
        except RoutingError as error:
            typer.echo(str(error), err=True)
            raise typer.Exit(code=2) from error
        return ScriptAnswerer(script=script, digest=script_digest(script)), None
    try:
        chosen = chosen_personas(workspace.resolve(), loaded, personas or ())
    except PersonaError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    settings = _settings(workspace, profile, direct)
    try:
        endpoints = {p.role: resolve(settings, p.role) for p in chosen}
    except EpisodeError as error:
        typer.echo(f"a persona's role has no endpoint: {error}", err=True)
        raise typer.Exit(code=2) from error

    def fetch() -> dict[str, str]:
        registry = services.from_environment(settings.environ) or services.read_registry(
            settings.data_dir
        )
        if registry is None or "env" not in registry.services:
            return {}
        try:
            with httpx.Client(timeout=10) as http:
                return department_policies(http, registry)
        except JudgesError:
            return {}

    voices = tuple(
        Voice(persona=p, digest=persona_digest(p, route_of(loaded, profile, p.role)))
        for p in chosen
    )
    mind = Mind(
        personas={p.name: p for p in chosen},
        complete=model_complete(endpoints),
        policies=policies_from(fetch),
        profile=profile,
    )
    return PersonaAnswerer(voices=voices), mind


@person_app.command("serve")
def person_serve(
    runs: RunsOption = None,
    scripted: ScriptedOption = None,
    persona: PersonaOption = None,
    interval: IntervalOption = 15.0,
    once: Annotated[bool, typer.Option("--once", help="One tick, then exit.")] = False,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """Answer, as a simulated person, every open request in the runs that a simulated person
    may answer, tick after tick, through the one entry point (note 083). Stopped by a signal
    it exits 75, so as a job it starts again; requests only real people may answer are left."""
    import time

    from habitat_control.cli import EX_TEMPFAIL, _data_dir, _stop_on_signals, _workspace_or_exit
    from habitat_control.shell.people import RoutingError, load_routing
    from habitat_control.shell.persons import store_for, tick

    loaded = _workspace_or_exit(workspace)
    try:
        routing = load_routing(workspace.resolve() / loaded.habitat.constitution)
    except RoutingError as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(code=2) from error
    answerer, mind = _answerer(workspace, loaded, scripted, persona, profile, direct)
    served = tuple(runs or (loaded.habitat.name,))
    who = (
        f"{answerer.script.id} (scripted)"
        if isinstance(answerer, ScriptAnswerer)
        else ", ".join(v.persona.actor_id for v in answerer.voices)
    )
    typer.echo(f"simulated person {who} serving {', '.join(served)}")
    sys.stdout.flush()
    stopping = _stop_on_signals() if not once else (lambda: False)
    said: dict[str, set[str]] = {run: set() for run in served}
    while True:
        for run in served:
            if stopping():
                break
            report = tick(
                _data_dir() / run, store_for(_data_dir(), run), answerer, routing, mind,
                stop=stopping,
            )  # fmt: skip
            for line in _tick_lines(run, report):
                if line not in said[run]:
                    typer.echo(line)
                    if "leaves seq" in line or "held by" in line or "not started" in line:
                        said[run].add(line)
            sys.stdout.flush()  # a job's log shows each tick as it happens
        if once:
            return
        end = time.monotonic() + interval
        while time.monotonic() < end and not stopping():
            time.sleep(0.2)
        if stopping():
            # Stopped, not finished (note 083): as a job it is interrupted and started again.
            raise typer.Exit(code=EX_TEMPFAIL)


def _tick_lines(run: str, report: "TickReport") -> list[str]:
    if report.missing:
        return [f"{run}: not started yet"]
    if report.held:
        return [f"{run}: held by a working day; skipped until it lets go"]
    return [
        *(f"{run}: answered seq {r} as {who} (seq {s})" for r, s, who in report.answered),
        *(f"{run}: seq {r} was answered or withdrawn first; nothing recorded" for r in report.lost),
        *(f"{run}: no answer to seq {r} ({o}): {why}" for r, o, why in report.failed),
        *(f"{run}: leaves seq {s.request}: {s.why}" for s in report.skipped),
    ]


@person_app.command("check")
def person_check(workspace: WorkspaceOption = Path("examples/commerce-demo")) -> None:
    """Check the workspace's personas (note 084): each parses, is named after its file, names a
    declared `person.*` role and never the plugins route."""
    from habitat_control.cli import _workspace_or_exit

    loaded = _workspace_or_exit(workspace)
    personas_check_or_exit(workspace.resolve(), loaded)


def personas_check_or_exit(root: Path, loaded: "Workspace") -> None:
    """The personas stage of `habitat validate` (B084.1)."""
    from habitat_control.shell.persons import check_lines

    ok, lines = check_lines(root, loaded)
    for line in lines:
        typer.echo(line, err=not ok and not line.startswith("FAIL"))
    if not ok:
        raise typer.Exit(code=2)


def submit_person(
    runs: RunsOption = None,
    scripted: ScriptedOption = None,
    persona: PersonaOption = None,
    interval: IntervalOption = 15.0,
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    profile: ProfileOption = "local",
    direct: DirectOption = False,
) -> None:
    """The simulated person as a job (note 083): it answers until it is cancelled, and a
    restart of the stack interrupts it and the next orchestrator starts it again. Nothing is
    submitted when a person job already serves one of the runs."""
    from habitat_core.jobs import PersonJob, fold_jobs
    from pydantic import ValidationError

    from habitat_control.cli import _data_dir, _submit, _workspace_or_exit
    from habitat_control.shell.jobstore import job_store

    loaded = _workspace_or_exit(workspace)
    served = tuple(runs or (loaded.habitat.name,))
    try:
        spec = PersonJob(
            runs=served, script=scripted, personas=tuple(persona or ()), interval=interval
        )
    except ValidationError as error:
        typer.echo(f"refused: {error.errors()[0]['msg']}", err=True)
        raise typer.Exit(code=2) from error
    serving = [
        (view, view.job.spec)
        for view in fold_jobs(job_store(_data_dir()).read()).jobs
        if isinstance(view.job.spec, PersonJob)
        and view.status in ("queued", "running", "paused")
        and set(view.job.spec.runs) & set(served)
    ]
    if serving:
        found, person = serving[0]
        typer.echo(
            f"a simulated person already serves {', '.join(person.runs)}: {found.job.id} "
            f"({found.status}); nothing submitted"
        )
        return
    _submit([spec], workspace, profile, direct, 0, None)


def _people(value: tuple[float | None, float | None], percent: bool = True) -> str:
    def one(found: float | None) -> str:
        if found is None:
            return "-"
        return f"{found:.0%}" if percent else f"{found:,.0f}s"

    return f"{one(value[0])} (real people {one(value[1])})"


def _people_cost_lines(card: "Scorecard") -> list[str]:
    """The simulated people's model calls on the scope's requests (note 093), apart from the
    agent's tokens and cost; nothing when there were none, so runs without them read as
    before."""
    found = card.people_cost
    if found is None or not found.calls:
        return []
    cost = "-" if found.cost_usd is None else f"${found.cost_usd:,.4f}"
    return [
        f"  simulated people: {found.calls} calls, tokens {found.total:,} (input "
        f"{found.input:,}, cached {found.cached_input:,}, output {found.output:,}); cost {cost}"
    ]


def _scorecard_lines(card: "Scorecard") -> list[str]:
    def rate(value: float | None) -> str:
        return "-" if value is None else f"{value:.0%}"

    tokens = card.tokens
    per = "-" if tokens.per_resolved is None else f"{tokens.per_resolved:,.0f}"
    return [
        f"{card.scope} {card.id}: {card.episodes} episodes, success {rate(card.success)}, "
        f"completion {rate(card.completion.mean)}, quality {rate(card.quality.mean)}, "
        f"closure {rate(card.closure)}",
        f"  tokens {tokens.total:,} (input {tokens.input:,}, cached {tokens.cached_input:,}, "
        f"output {tokens.output:,}); per resolved task {per}; cost "
        f"{'-' if card.cost_usd is None else f'${card.cost_usd:,.4f}'}; waiting for a person "
        f"{_people((card.waiting.all, card.waiting.real), percent=False)}",
        *_people_cost_lines(card),
        f"  rework {rate(card.rework)}, verification "
        f"{_people((card.verification.all, card.verification.real))}, agreement "
        f"{_people((card.agreement.all, card.agreement.real))}, decided by people "
        f"{_people((card.decided.all, card.decided.real))}",
        *(
            f"  {r.route}/{r.loop}: {r.raised} raised, {r.answered_real} answered by real "
            f"people, {r.answered_simulated} by simulated, {r.withdrawn} withdrawn, {r.open} open"
            for r in card.requests
        ),
    ]


def scorecard_command(
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
    run: RunOption = None,
    as_json: Annotated[bool, typer.Option("--json", help="The whole scorecard as JSON.")] = False,
) -> None:
    """The scorecard per agent, per department and for the environment (note 062), with the
    simulated people's tokens and cost from the attempts beside the run's log (note 093)."""
    from habitat_core.events import RunStarted
    from habitat_core.prices import person_calls
    from habitat_core.scorecard import scorecard

    from habitat_control.cli import _data_dir, _workspace_or_exit
    from habitat_control.shell.persons import read_attempts

    loaded = _workspace_or_exit(workspace)
    store, _ = _run(workspace, run)
    log = store.read()
    profile = next((e.payload.profile for e in log if isinstance(e.payload, RunStarted)), "")
    # The attempts stay beside the run in the data directory on every store (note 093).
    attempts = read_attempts(_data_dir() / (run or loaded.habitat.name))
    calls = person_calls(loaded, profile, attempts)
    view = scorecard(log, people=calls)
    if as_json:
        typer.echo(view.model_dump_json(indent=2))
        return
    for card in (view.environment, *view.departments, *view.agents):
        for line in _scorecard_lines(card):
            typer.echo(line)


def rescore(
    log: Annotated[Path, typer.Option(help="A run's events.jsonl.")],
    decision: Annotated[int, typer.Option(help="The seq of a recorded gate decision.")],
    workspace: WorkspaceOption = Path("examples/commerce-demo"),
) -> None:
    """Decide a recorded gate decision again under the workspace's gate.yaml, from its recorded
    aggregates alone (note 059): no episode runs and no sealed task id is read. The completion
    guard reads the judge's calibration from the log before the decision (note 081)."""
    import yaml
    from habitat_core.events import GateDecided
    from habitat_core.gate import Evidence, GatePolicy, decide, rescored
    from habitat_core.jsonl import Rejected

    from habitat_control.cli import _workspace_or_exit
    from habitat_control.shell.judges import workspace_calibration
    from habitat_control.shell.store import load_log

    loaded = _workspace_or_exit(workspace)
    found = load_log(log)  # a named file, not the store
    if isinstance(found, Rejected):
        typer.echo(f"{log}: {found.problems[0].render()}", err=True)
        raise typer.Exit(code=1)
    recorded = next(
        (e.payload for e in found.log if e.seq == decision and isinstance(e.payload, GateDecided)),
        None,
    )
    if recorded is None:
        typer.echo(f"seq {decision} is not a gate decision in {log}", err=True)
        raise typer.Exit(code=1)
    gate_file = workspace.resolve() / loaded.habitat.constitution / "gate.yaml"
    policy = GatePolicy.model_validate(yaml.safe_load(gate_file.read_text(encoding="utf-8")))
    evidence = Evidence(validation=recorded.validation, sealed=recorded.sealed)
    ceiling = loaded.budgets.episode if policy.cost.ceiling_from else None
    # Note 081, amended 10 Oct 2026: the labels the gate could have read when it decided, so a
    # re-score gives the same answer however many reviews arrive later.
    before = tuple(e for e in found.log if e.seq < decision)
    calibration = workspace_calibration(workspace.resolve(), loaded, before)
    again = decide(policy, rescored(evidence), (), calibration=calibration, ceiling=ceiling)
    typer.echo(
        f"recorded: {recorded.outcome} ({recorded.layer} {recorded.candidate[7:19]}, "
        f"seq {decision})"
    )
    for reason in recorded.reasons:
        typer.echo(f"  {reason.verdict:6} {reason.rule:10} {reason.text}")
    typer.echo(f"re-scored under gate.yaml version {policy.version}: {again.outcome}")
    for reason in again.reasons:
        typer.echo(f"  {reason.verdict:6} {reason.rule:10} {reason.text}")
    typer.echo(
        "from the recorded aggregates: passes are the rate times the episodes and tokens the "
        "mean times the episodes (exact when every task ran the same repeats)"
    )
