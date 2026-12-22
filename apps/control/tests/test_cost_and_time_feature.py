"""Step definitions for features/cost_and_time.feature (design note 071). Offline: fake
services whose rollout reports the usage a scenario names."""

import dataclasses
import os
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.episodes import Usage
from habitat_core.events import EpisodeCompleted, EpisodeStarted
from habitat_core.floor_types import UsageTotals
from habitat_core.jsonl import Loaded, load
from habitat_core.requests import request_rows
from habitat_core.reward import RewardPolicy
from habitat_core.simulated import Attempt
from pytest_bdd import given, parsers, scenarios, then, when
from typer.testing import CliRunner

from habitat_control.cli import app
from habitat_control.core.episode import plan_episode
from habitat_control.shell.gate import archived_run, gating_run
from habitat_control.shell.persons import record_attempt
from habitat_control.shell.runner import (
    Finished,
    Settings,
    execute_episode,
    rollout_agent,
    run_episode,
)
from habitat_control.shell.store import TrajectoryStore
from habitat_control.shell.town import outcome_of

from .fake_services import REGISTRY, copy_reference, settings_for
from .paced_fakes import PacedFakes

scenarios("cost_and_time.feature")

RUN = "commerce-demo"
USAGE = (
    Usage(
        role="agent.ava.resolve",
        calls=1,
        input_tokens=10_000,
        cached_input_tokens=8_000,
        output_tokens=500,
    ),
)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = PacedFakes()
        self.done: Finished | None = None
        self.profile = ""
        self.outcome: Any = None
        self.output = ""

    def settings(self, profile: str) -> Settings:
        environ = {"FAKE_LLM_BASE_URL": "http://stub/v1"} if profile == "stub" else {}
        found = settings_for(self.root, self.data)
        return dataclasses.replace(found, profile=profile, environ=environ)

    def log(self) -> Loaded:
        found = load((self.data / RUN / "events.jsonl").read_text())
        assert isinstance(found, Loaded), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('fake services whose rollout reports usage for "{role}"'))
def usage_for(ctx: Ctx, role: str) -> None:
    assert USAGE[0].role == role
    ctx.fakes.usage = USAGE


def episode(ctx: Ctx, profile: str, task: str = "1") -> Finished:
    return run_episode(
        ctx.settings(profile), REGISTRY, department="retail", task_id=task, agent="ava",
        seed=0, run_id=RUN, client=ctx.fakes.client,
    )  # fmt: skip


@then(
    "its completion carries the record's agent and customer messages as turns, and its agent's "
    "calls"
)
def has_turns(ctx: Ctx) -> None:
    found = completion(ctx)
    assert ctx.done is not None
    record = ctx.done.record
    turns = sum(1 for t in record.transcript if t.kind == "message" and t.role != "system")
    calls = sum(1 for e in record.calls if e.call.side == "agent")
    assert (found.turns, found.tool_calls) == (turns, calls)
    assert found.turns is not None
    assert found.turns > 0


@when(parsers.parse('an episode runs on the "{profile}" profile'))
def runs(ctx: Ctx, profile: str) -> None:
    ctx.profile = profile
    ctx.done = episode(ctx, profile)


def completion(ctx: Ctx) -> EpisodeCompleted:
    return next(e.payload for e in ctx.log().log if isinstance(e.payload, EpisodeCompleted))


@then("its completion carries its seconds")
def has_seconds(ctx: Ctx) -> None:
    seconds = completion(ctx).seconds
    assert seconds is not None
    assert seconds >= 0


@then(parsers.parse("its completion carries a cost of {dollars:g} dollars"))
def has_cost(ctx: Ctx, dollars: float) -> None:
    assert completion(ctx).cost_usd == pytest.approx(dollars, abs=1e-9)


@then("its completion carries no cost")
def no_cost(ctx: Ctx) -> None:
    assert completion(ctx).cost_usd is None


@then(parsers.parse('its start names the profile "{profile}" and an episode id'))
def start_names(ctx: Ctx, profile: str) -> None:
    started = next(e.payload for e in ctx.log().log if isinstance(e.payload, EpisodeStarted))
    assert started.profile == profile
    assert ctx.done is not None
    assert started.episode_id == ctx.done.episode_id == completion(ctx).episode_id


@then("its archive carries the same seconds and cost")
def archive_same(ctx: Ctx) -> None:
    assert ctx.done is not None
    archive = TrajectoryStore(ctx.data / RUN / "trajectories").read(ctx.done.trajectory)
    assert archive is not None
    assert (archive.seconds, archive.cost_usd) == (
        completion(ctx).seconds,
        completion(ctx).cost_usd,
    )
    assert archive.episode_id == ctx.done.episode_id


@when(parsers.parse('a case is executed live on the "{profile}" profile'))
def live_case(ctx: Ctx, profile: str) -> None:
    settings = ctx.settings(profile)
    plan = plan_episode(settings.workspace, "retail", "1", "ava")
    assert not hasattr(plan, "code"), plan
    with ctx.fakes.client() as http:
        executed = execute_episode(
            settings, REGISTRY, http, plan=plan, seed=0,  # type: ignore[arg-type]
            run_dir=ctx.data / "floor", act=rollout_agent(settings, REGISTRY, plan),  # type: ignore[arg-type]
            governed=False,
        )  # fmt: skip
    ctx.outcome = outcome_of(plan, executed, "case-1", RewardPolicy(version=0))  # type: ignore[arg-type]


@then(parsers.parse("its outcome carries its seconds and a cost of {dollars:g} dollars"))
def outcome_cost(ctx: Ctx, dollars: float) -> None:
    assert ctx.outcome.seconds is not None
    assert ctx.outcome.cost_usd == pytest.approx(dollars, abs=1e-9)


@given(parsers.parse('two episodes ran on the "{profile}" profile'))
def two_episodes(ctx: Ctx, profile: str) -> None:
    episode(ctx, profile, "1")
    episode(ctx, profile, "2")


def invoke(ctx: Ctx, *arguments: str) -> None:
    result = CliRunner().invoke(
        app, list(arguments), env={**os.environ, "HABITAT_DATA_DIR": str(ctx.data)}
    )
    assert result.exit_code == 0, result.output
    ctx.output = result.output


@when(parsers.parse('"habitat spend" runs on the run'))
def spend(ctx: Ctx) -> None:
    invoke(ctx, "spend", "--workspace", str(ctx.root), "--run", RUN)


@then(parsers.parse('it reports "{role}" with {calls:d} calls and {dollars} dollars'))
def reports(ctx: Ctx, role: str, calls: int, dollars: str) -> None:
    line = next(line for line in ctx.output.splitlines() if line.strip().startswith(role))
    assert f" {calls:>7,} " in f" {line} "
    assert line.split()[-1] == dollars


@then("it says the run is offline: not for the post")
def offline(ctx: Ctx) -> None:
    assert "profile stub: 2 episodes; offline: not for the post" in ctx.output


@when(parsers.parse('"habitat prices" runs for the "{profile}" profile'))
def prices(ctx: Ctx, profile: str) -> None:
    invoke(ctx, "prices", "--workspace", str(ctx.root), "--profile", profile)


@then(parsers.parse('it lists "{role}" with "{model}" at {a}, {b} and {c}'))
def lists(ctx: Ctx, role: str, model: str, a: str, b: str, c: str) -> None:
    line = next(line for line in ctx.output.splitlines() if line.startswith(role))
    assert model in line
    assert line.endswith(f"{a} / {b} / {c}")


@then(parsers.parse('it lists "{role}" with no price'))
def lists_unpriced(ctx: Ctx, role: str) -> None:
    line = next(line for line in ctx.output.splitlines() if line.startswith(role))
    assert line.endswith("no price")
    assert "retrieved 2026-10-09" in ctx.output


# --- Design note 093 ---------------------------------------------------------------------------

CUSTOMER = Usage(role="customer.retail", calls=2, input_tokens=400, output_tokens=40)
AT = "2026-10-10T09:00:00Z"


@given(parsers.parse('whose env runtime reports the customer\'s usage for "{role}"'))
def customer_usage(ctx: Ctx, role: str) -> None:
    assert CUSTOMER.role == role
    ctx.fakes.inner.customer_usage = CUSTOMER


@then(parsers.parse('it reports no role but "{role}"'))
def only_role(ctx: Ctx, role: str) -> None:
    lines = [line for line in ctx.output.splitlines() if line.startswith("  ")]
    found = [line.split()[0] for line in lines if line.split()[0] not in ("role", "total")]
    assert found == [role], ctx.output
    assert "simulated-person" not in ctx.output


@then("its completion's usage is the agent's alone")
def agent_usage_alone(ctx: Ctx) -> None:
    agent = USAGE[0]
    assert completion(ctx).usage == UsageTotals(
        calls=agent.calls,
        input_tokens=agent.input_tokens,
        cached_input_tokens=agent.cached_input_tokens,
        output_tokens=agent.output_tokens,
    )


@then(parsers.parse("its archive's record carries the customer's usage on \"{role}\""))
def archive_customer(ctx: Ctx, role: str) -> None:
    assert ctx.done is not None
    archive = TrajectoryStore(ctx.data / RUN / "trajectories").read(ctx.done.trajectory)
    assert archive is not None
    found = archive.record.customer_usage
    assert found is not None
    assert (found, found.role) == (CUSTOMER, role)


# --- Design note 100 ---------------------------------------------------------------------------


def gating(ctx: Ctx) -> float | None:
    assert ctx.done is not None
    run = gating_run(ctx.done, "candidate", RewardPolicy(version=0), ctx.settings(ctx.profile))
    return run.spend_usd


@then(parsers.parse("its gating run carries a spend of {dollars:g} dollars"))
def gating_spend(ctx: Ctx, dollars: float) -> None:
    # The agent's 0.002299 dollars (note 071) and the customer's 400 and 40 tokens at
    # gemini-3.1-flash-lite's prices, 0.000176 dollars.
    assert gating(ctx) == pytest.approx(dollars, abs=1e-9)


@then("its gating run read back from its archive carries the same spend")
def archived_spend(ctx: Ctx) -> None:
    assert ctx.done is not None
    archive = TrajectoryStore(ctx.data / RUN / "trajectories").read(ctx.done.trajectory)
    assert archive is not None
    found = archived_run(
        archive, "retail", "1", "candidate", RewardPolicy(version=0), {},
        ctx.settings(ctx.profile),
    )  # fmt: skip
    assert found.spend_usd == gating(ctx)
    assert found.spend_usd is not None


@then("its gating run carries no spend")
def gating_no_spend(ctx: Ctx) -> None:
    assert gating(ctx) is None


@then(parsers.parse("it reports a total of {dollars} dollars"))
def reports_total(ctx: Ctx, dollars: str) -> None:
    line = next(line for line in ctx.output.splitlines() if line.strip().startswith("total"))
    assert line.split()[-1] == dollars, ctx.output


@given("the agent hands every case to a person")
def hands_off(ctx: Ctx) -> None:
    ctx.fakes.inner.behaviour = lambda resolve, department, task: ("fail", True)


@given("the workspace prices the person's model on the stub profile")
def person_priced(ctx: Ctx) -> None:
    path = ctx.root / "prices.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["priced_as"]["stub-person"] = "gemini-3.5-flash"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def attempt(request: int, **fields: object) -> Attempt:
    return Attempt.model_validate(
        {"request": request, "digest": "sha256:persona", "outcome": "unparsed", "at": AT, **fields}
    )


@given(
    parsers.parse(
        'the simulated person\'s model was asked about each request on "{role}" with {total:d} '
        'input and {output:d} output tokens on the "{profile}" profile'
    )
)
def asked_each(ctx: Ctx, role: str, total: int, output: int, profile: str) -> None:
    rows = request_rows(ctx.log().log)
    assert len(rows) == 2, rows
    used = UsageTotals(calls=1, input_tokens=total, output_tokens=output).model_dump()
    for row in rows:
        record_attempt(
            ctx.data / RUN,
            attempt(
                row.seq, answerer="person.desk_reviewer", usage=used, role=role, profile=profile
            ),
        )


@given(
    parsers.parse(
        'a scripted attempt without usage, and an attempt by "{answerer}" recorded before roles '
        "were, with {total:d} input and {output:d} output tokens"
    )
)
def older_attempts(ctx: Ctx, answerer: str, total: int, output: int) -> None:
    first = request_rows(ctx.log().log)[0].seq
    used = UsageTotals(calls=1, input_tokens=total, output_tokens=output).model_dump()
    record_attempt(ctx.data / RUN, attempt(first, answerer="person.scripted", outcome="answered"))
    record_attempt(ctx.data / RUN, attempt(first, answerer=answerer, usage=used))


@then(parsers.parse('it reports "{role}" with {calls:d} calls and no price'))
def reports_unpriced(ctx: Ctx, role: str, calls: int) -> None:
    line = next(line for line in ctx.output.splitlines() if line.strip().startswith(role))
    assert f" {calls:>7,} " in f" {line} "
    assert line.endswith("no price"), line
    assert role in ctx.output.split("roles without a price:")[-1]


@then(parsers.parse('it says "{text}"'))
def says(ctx: Ctx, text: str) -> None:
    assert text in ctx.output, ctx.output


@when('"habitat scorecard" runs on the run')
def scorecard_runs(ctx: Ctx) -> None:
    invoke(ctx, "scorecard", "--workspace", str(ctx.root), "--run", RUN)


def environment_lines(ctx: Ctx) -> list[str]:
    lines = ctx.output.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("environment environment:"))
    end = next(
        (i for i, line in enumerate(lines[start + 1 :], start + 1) if not line.startswith("  ")),
        len(lines),
    )
    return lines[start:end]


@then(parsers.parse('the environment shows "{text}"'))
def environment_shows(ctx: Ctx, text: str) -> None:
    assert any(line.strip() == text for line in environment_lines(ctx)), ctx.output


@then(parsers.parse('the environment\'s agent cost is "{cost}"'))
def environment_agent_cost(ctx: Ctx, cost: str) -> None:
    tokens = next(line for line in environment_lines(ctx) if line.strip().startswith("tokens"))
    assert f"; cost {cost};" in tokens, tokens
