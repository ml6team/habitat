"""Step definitions for features/review.feature (design notes 059, 061 and 063). Offline."""

from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from habitat_core.context import AgentContext, context_id
from habitat_core.demand import FloorSettings
from habitat_core.episodes import Outcome
from habitat_core.events import EpisodeGraded, EpisodeReviewed, Log, PersonRequested
from habitat_core.floor import verify_run
from habitat_core.jsonl import Loaded, load
from habitat_core.registry import active_artefact, registry
from habitat_core.requests import request_rows
from habitat_core.scorecard import scorecard
from habitat_core.state import check
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner, Result

from habitat_control.api import create_app
from habitat_control.cli import app
from habitat_control.shell.approvals import PERSON_HEADER
from habitat_control.shell.contexts import operator, propose
from habitat_control.shell.gate import run_gate
from habitat_control.shell.people import RequestDesk, load_routing
from habitat_control.shell.runner import run_episode
from habitat_control.shell.town import TownRun, prepare_floor, run_town, synthetic_executor

from .fake_services import (
    DEFAULTS,
    HARNESS,
    REGISTRY,
    FakeServices,
    copy_reference,
    sealed_summary,
    settings_for,
)

scenarios("review.feature")

RUN = "commerce-demo"
TOKEN = "a-person-only-token"  # pragma: allowlist secret
SEED = AgentContext(agent="ava", harness=HARNESS, instructions=DEFAULTS)
CANDIDATE = AgentContext(
    agent="ava",
    harness=HARNESS,
    instructions={**DEFAULTS, "resolve": "Follow the policy. Quote order ids with their #."},
)
SCRIPT = {
    "version": 0,
    "id": "person.scripted",
    "rules": [
        {"route": "review_desk", "answer": {"kind": "review", "verdict": "ok", "note": "fine"}},
        {"route": "gate", "answer": {"kind": "approve", "reason": "within every bound"}},
    ],
}


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = FakeServices()
        self.episode = ""
        self.before = ""
        self.client: TestClient | None = None
        self.status = 0
        self.cli: Result | None = None
        self.town: Log = ()

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def path(self) -> Path:
        return self.data / RUN / "events.jsonl"

    def log(self) -> Log:
        loaded = load(self.path().read_text(encoding="utf-8"))
        assert isinstance(loaded, Loaded), loaded
        return loaded.log

    def people(self, change: dict[str, object]) -> None:
        path = self.root / "constitution" / "people.yaml"
        routing = yaml.safe_load(path.read_text(encoding="utf-8"))
        routing["routes"]["review_desk"].update(change)
        path.write_text(yaml.safe_dump(routing), encoding="utf-8")


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ctx:
    monkeypatch.setenv("HABITAT_DATA_DIR", str(tmp_path / "runs"))
    return Ctx(tmp_path)


def episode(ctx: Ctx, task: str, outcome: Outcome, handed_off: bool) -> str:
    ctx.fakes.behaviour = lambda resolve, department, t: (outcome, handed_off)
    done = run_episode(
        ctx.settings(), REGISTRY, department="retail", task_id=task, agent="ava", seed=0,
        run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip
    return done.episode_id


def invoke(*arguments: str) -> Result:
    return CliRunner().invoke(app, list(arguments))


def handoff_request(ctx: Ctx) -> int:
    return next(
        e.seq
        for e in ctx.log()
        if isinstance(e.payload, PersonRequested) and e.payload.reason == "handoff"
    )


# --- Given -----------------------------------------------------------------------------------


@given("the workspace's routing lets only real people answer the review desk")
def only_real(ctx: Ctx) -> None:
    ctx.people({"simulated": False})


@given(
    parsers.parse("the workspace's routing samples every one of \"{agent}\"'s episodes for review")
)
def sample_all(ctx: Ctx, agent: str) -> None:
    ctx.people({"sample": {"default": 0.0, "agents": {agent: 1.0}}})


@given(parsers.parse('a workspace run where "{agent}" handed off an episode'))
def handed_off(ctx: Ctx, agent: str) -> None:
    assert agent == "ava"
    ctx.episode = episode(ctx, "1", "fail", True)
    assert check(ctx.log()) == ()
    assert handoff_request(ctx) >= 0
    ctx.before = ctx.path().read_text(encoding="utf-8")


@given(parsers.parse('a workspace run where "{agent}" completed an episode without a handoff'))
def plain_episode(ctx: Ctx, agent: str) -> None:
    assert agent == "ava"
    ctx.episode = episode(ctx, "2", "pass", False)
    assert not [e for e in ctx.log() if isinstance(e.payload, PersonRequested)]


@given(parsers.parse('"{agent}" completed two more episodes without a handoff'))
def two_more(ctx: Ctx, agent: str) -> None:
    episode(ctx, "2", "pass", False)
    episode(ctx, "3", "fail", False)


def recommendation_waits(ctx: Ctx) -> None:
    """A context candidate the gate recommends, deferred: its request stays open."""
    if not ctx.path().is_file():
        episode(ctx, "1", "fail", False)
    propose(
        ctx.settings(), RUN, "ava", CANDIDATE, parent=context_id(SEED), improver="gepa",
        round_id="r1",
    )  # fmt: skip

    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        better = resolve == CANDIDATE.instructions["resolve"] and task == "7"
        return ("pass" if better else "fail"), False

    ctx.fakes.behaviour = behaviour
    ctx.fakes.sealed = sealed_summary(0.62, 0.60)
    ran = run_gate(
        ctx.settings(), REGISTRY, agent="ava", candidate=context_id(CANDIDATE), run_id=RUN,
        approve=lambda _: None, person=operator(), client=ctx.fakes.client,
    )  # fmt: skip
    assert ran.decision.outcome == "promote", ran.decision.reasons


@given(parsers.parse('a supervised recommendation for "{agent}" waits with its request'))
def waits(ctx: Ctx, agent: str) -> None:
    recommendation_waits(ctx)


@given(
    parsers.parse('a workspace run with a supervised recommendation for "{agent}" and its request')
)
def recommendation_with_request(ctx: Ctx, agent: str) -> None:
    recommendation_waits(ctx)
    assert [r for r in request_rows(ctx.log()) if r.subject.kind == "decision"]


@given("control serves it live with a decisions token")
def live(ctx: Ctx) -> None:
    routing = load_routing(ctx.root / "constitution")
    desk = RequestDesk(lambda: ctx.path().parent, TOKEN, operator({}), lambda: routing)
    ctx.client = TestClient(create_app(ctx.log, web_dir=None, requests=desk))


@given("a synthetic town day for the workspace in which cases are handed off")
def town_day(ctx: Ctx) -> None:
    """The synthetic executor hands off a quarter of the failed cases (note 031)."""


# --- When ------------------------------------------------------------------------------------


@when("the scripted person answers the run's requests")
def scripted(ctx: Ctx) -> None:
    fixture = ctx.tmp / "scripted.yaml"
    fixture.write_text(yaml.safe_dump(SCRIPT), encoding="utf-8")
    ctx.cli = invoke(
        "person", "answer", "--scripted", str(fixture), "--workspace", str(ctx.root), "--run", RUN
    )


def review_body(ctx: Ctx) -> dict[str, object]:
    return {"run": RUN, "answer": {"kind": "review", "verdict": "rework", "note": "missed it"}}


@when("a client posts a review answer to a replay of it")
def post_to_replay(ctx: Ctx) -> None:
    client = TestClient(create_app(ctx.log(), web_dir=None))
    response = client.post(f"/api/requests/{handoff_request(ctx)}/answer", json=review_body(ctx))
    ctx.status = response.status_code


@when(parsers.parse("a client posts a review answer to the handoff's request {how} the token"))
def post_live(ctx: Ctx, how: str) -> None:
    assert ctx.client is not None
    headers = {PERSON_HEADER: TOKEN} if how == "with" else {}
    response = ctx.client.post(
        f"/api/requests/{handoff_request(ctx)}/answer", json=review_body(ctx), headers=headers
    )
    ctx.status = response.status_code


@when(
    parsers.parse(
        'habitat review runs on the handed-off episode with the verdict "{verdict}" and the note '
        '"{note}"'
    )
)
def cli_review_handed_off(ctx: Ctx, verdict: str, note: str) -> None:
    ctx.cli = invoke(
        "review", ctx.episode, "--verdict", verdict, "--note", note, "--workspace",
        str(ctx.root), "--run", RUN,
    )  # fmt: skip


@when(
    parsers.parse(
        'habitat review runs on that episode with the verdict "{verdict}" and the note "{note}"'
    )
)
def cli_review(ctx: Ctx, verdict: str, note: str) -> None:
    cli_review_handed_off(ctx, verdict, note)


@when(parsers.parse('habitat approve runs for "{agent}" on the context layer'))
def cli_approve(ctx: Ctx, agent: str) -> None:
    ctx.cli = invoke(
        "approve", "--agent", agent, "--layer", "context", "--workspace", str(ctx.root), "--run",
        RUN,
    )  # fmt: skip


@when("habitat requests list runs on it")
def cli_list(ctx: Ctx) -> None:
    ctx.cli = invoke("requests", "list", "--workspace", str(ctx.root), "--run", RUN)


@when("the day runs")
def day_runs(ctx: Ctx) -> None:
    settings = ctx.settings()
    floor = prepare_floor(settings)
    town = TownRun(
        run_id="town-people", regime="dispatcher", executor="synthetic",
        floor=settings.workspace.floor or FloorSettings(),
    )  # fmt: skip
    run_town(settings, town, floor, synthetic_executor(0))
    loaded = load((ctx.data / "town-people" / "events.jsonl").read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    ctx.town = loaded.log


# --- Then ------------------------------------------------------------------------------------


@then(parsers.parse("it exits 0 saying it skipped {count:d} request"))
def skipped(ctx: Ctx, count: int) -> None:
    assert ctx.cli is not None
    assert ctx.cli.exit_code == 0, ctx.cli.output
    assert f"skipped {count} request(s)" in ctx.cli.output
    assert "only a real person may answer it" in ctx.cli.output


@then("the handoff's request is open")
def still_open(ctx: Ctx) -> None:
    rows = request_rows(ctx.log())
    assert [r.state for r in rows if r.reason == "handoff"] == ["open"]


@then(parsers.parse("the answer is {status:d}"))
def answer_status(ctx: Ctx, status: int) -> None:
    assert ctx.status == status


@then("the run's log is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.path().read_text(encoding="utf-8") == ctx.before


@then("it exits 0")
def exits_zero(ctx: Ctx) -> None:
    assert ctx.cli is not None
    assert ctx.cli.exit_code == 0, ctx.cli.output


@then(parsers.parse("the run's log gains {event} by a person naming {what} and checks clean"))
def gains(ctx: Ctx, event: str, what: str) -> None:
    log = ctx.log()
    assert check(log) == ()
    found = [e for e in log if e.payload.type == event and e.actor.kind == "human"]
    assert len(found) == 1, [e.payload.type for e in log]
    named = getattr(found[0].payload, "request", None)
    if what == "no request":
        assert named is None
    else:
        assert named is not None
        assert isinstance(log[named].payload, PersonRequested)
        (row,) = [r for r in request_rows(log) if r.seq == named]
        assert (row.state, row.answered_by) == ("answered", "human")


@then("it lists the handoff's request on the review desk, in the loop, open")
def lists(ctx: Ctx) -> None:
    assert ctx.cli is not None
    line = next(row for row in ctx.cli.output.splitlines() if row.startswith("seq "))
    assert f"seq {handoff_request(ctx):5}" in line
    assert "open" in line
    assert "review_desk" in line
    assert " in " in line


@then("every handed-off case has one request on the review desk, in the loop")
def town_requests(ctx: Ctx) -> None:
    handed = [e.payload.case for e in ctx.town if e.payload.type == "CaseHandedOff"]
    assert handed, "the synthetic day handed off no case"
    raised = [
        e.payload.subject.id
        for e in ctx.town
        if isinstance(e.payload, PersonRequested) and e.payload.reason == "handoff"
    ]
    assert sorted(raised) == sorted(c for c in handed if c is not None)
    assert all(
        e.payload.route == "review_desk" and e.payload.loop == "in"
        for e in ctx.town
        if isinstance(e.payload, PersonRequested) and e.payload.reason == "handoff"
    )
    assert check(ctx.town) == ()


@then("every day's replay still matches the log")
def replay_matches(ctx: Ctx) -> None:
    assert verify_run(ctx.town) == ()


@then(
    parsers.parse(
        'every request on the review desk and the gate is answered by "{who}" as a simulated person'
    )
)
def all_answered(ctx: Ctx, who: str) -> None:
    rows = [r for r in request_rows(ctx.log()) if r.route in ("review_desk", "gate")]
    kinds = {r.reason for r in rows}
    assert {"handoff", "autonomy_sample", "supervised_gate"} <= kinds, kinds
    for row in rows:
        assert row.state == "answered", row
        assert (row.answered_by, row.answerer) == ("simulated_person", who)


@then(parsers.parse('the gate\'s candidate is the active context of "{agent}"'))
def candidate_active(ctx: Ctx, agent: str) -> None:
    assert active_artefact(registry(ctx.log()), agent, "context") == context_id(CANDIDATE)


@then("the run's log checks clean")
def checks_clean(ctx: Ctx) -> None:
    assert check(ctx.log()) == ()


@then("the scorecard counts the answers as simulated, not as real people's")
def simulated_count(ctx: Ctx) -> None:
    view = scorecard(ctx.log())
    environment = view.environment
    assert environment.verification.all is not None
    assert environment.verification.all > 0
    assert environment.verification.real == 0
    assert environment.decided.all == 1.0
    assert environment.decided.real == 0.0
    reviews = [e for e in ctx.log() if isinstance(e.payload, EpisodeReviewed)]
    assert reviews
    assert all(e.actor.kind == "simulated_person" for e in reviews)
    assert [e for e in ctx.log() if isinstance(e.payload, EpisodeGraded)]
