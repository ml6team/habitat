"""Step definitions for features/calibration_ladder.feature (design note 145 §1, B145.3).
Offline: the reference workspace copied and control's fakes, whose grader says which tasks'
gold makes a write. No model is called."""

import dataclasses
from pathlib import Path

import pytest
import typer
import yaml
from habitat_core.calibration_ladder import RungResult
from habitat_core.comparison import comparison_run_name
from habitat_core.episodes import Outcome
from habitat_core.events import EpisodeGraded, EpisodeStarted, ExperimentStarted
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import run_comparison as cli_comparison
from habitat_control.shell.calibration_ladder import (
    LadderRefusedError,
    LoadedLadder,
    ladder_report,
    ladder_run_name,
    load_ladder,
    play_rung,
)
from habitat_control.shell.runner import Settings, event_store

from .fake_services import REGISTRY, Behaviour, copy_reference, settings_for
from .test_comparison_feature import SEED, STUB, payloads, write_calibration, write_spec
from .test_proof_run_feature import WriteAwareFakes, amend_spec, needs_write

scenarios("calibration_ladder.feature")

LADDER = "ladder-check"
COMPARISON = "proof-check"


def resolves(*tasks: str) -> Behaviour:
    def behaviour(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
        del resolve, department
        return ("pass" if task in tasks else "fail"), False

    return behaviour


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.fakes = WriteAwareFakes()
        self.fakes.behaviour = resolves()
        self.refusal = ""
        self.profile = "stub"
        self.result: RungResult | None = None
        self.out = ""
        self.err = ""
        self.exit: int | None = None

    def settings(self, profile: str) -> Settings:
        base = settings_for(self.root, self.data)
        return dataclasses.replace(base, profile=profile, environ=STUB)

    def ladder(self, profile: str = "stub") -> LoadedLadder:
        found = load_ladder(self.settings(profile), LADDER)
        assert isinstance(found, LoadedLadder), found
        return found


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(parsers.parse('a ladder over the rungs "{a}" and "{b}" on the fakes'))
def a_ladder(ctx: Ctx, a: str, b: str) -> None:
    spec = {
        "version": 0,
        "kind": "ladder",
        "agent": "gus",
        "department": "retail",
        "split": "validation",
        "seeds": [0, 1],
        "rungs": [a, b],
    }
    path = ctx.root / "constitution" / "experiments" / f"{LADDER}.yaml"
    path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")


@given(
    parsers.parse(
        'an agent that resolves task "{task}" alone, the only task whose gold makes a write'
    )
)
def resolves_one(ctx: Ctx, task: str) -> None:
    # The fakes' validation tasks are 7 and 8; the scripted grader's gold writes on odd tasks.
    assert needs_write(task)
    assert not needs_write("8")
    ctx.fakes.behaviour = resolves(task)


@given("an agent that resolves nothing")
def resolves_nothing(ctx: Ctx) -> None:
    ctx.fakes.behaviour = resolves()


@given(parsers.parse('the rung is played on the "{profile}" profile'))
@when(parsers.parse('the rung is played on the "{profile}" profile'))
def rung_played(ctx: Ctx, profile: str) -> None:
    settings = ctx.settings(profile)
    try:
        ctx.result = play_rung(settings, REGISTRY, ctx.ladder(profile), client=ctx.fakes.client)
    except LadderRefusedError as refused:
        ctx.refusal = str(refused)


@then(parsers.parse('it is refused naming the rungs "{rungs}"'))
def refused_naming(ctx: Ctx, rungs: str) -> None:
    assert rungs in ctx.refusal, ctx.refusal
    assert "'local'" in ctx.refusal


@then("no episode was played")
def nothing_played(ctx: Ctx) -> None:
    assert ctx.fakes.rollouts == []
    assert not ctx.data.exists() or not list(ctx.data.glob("exp-*"))


@then(
    parsers.parse(
        "the rung's run holds {count:d} graded episodes of the validation split, one per task "
        "and seed"
    )
)
def run_holds(ctx: Ctx, count: int) -> None:
    run_id = ladder_run_name(LADDER, "stub")
    log = event_store(ctx.settings("stub"), run_id).read()
    (started,) = payloads(log, ExperimentStarted)
    assert (started.experiment, started.arm) == (LADDER, "stub")
    assert started.overrides["ladder"] == {
        "tasks": ["7", "8"],
        "seeds": [0, 1],
        "split": "validation",
    }
    starts = payloads(log, EpisodeStarted)
    assert sorted((s.task_id, s.seed) for s in starts) == [("7", 0), ("7", 1), ("8", 0), ("8", 1)]
    assert {s.split for s in starts} == {"validation"}
    assert {(s.agent, s.department) for s in starts} == {("gus", "retail")}
    assert len(payloads(log, EpisodeGraded)) == count
    assert ctx.result is not None
    assert (ctx.result.played, ctx.result.expected, ctx.result.complete) == (count, count, True)


@then(parsers.parse('the ladder\'s report gives "{rung}" as "{text}"'))
def report_gives(ctx: Ctx, rung: str, text: str) -> None:
    report = ladder_report(ctx.settings("stub"), ctx.ladder())
    line = next(x for x in report.splitlines() if x.startswith(f"- {rung}:"))
    assert text in line, line
    assert next(x for x in report.splitlines() if x.startswith("- test:")) == "- test: not played."


@then(parsers.parse('the report\'s first line is "{line}"'))
def report_first_line(ctx: Ctx, line: str) -> None:
    # Read on another profile than the rung's: the record is the runs, not the settings.
    report = ladder_report(ctx.settings("local"), ctx.ladder())
    assert report.splitlines()[0] == line


@then(parsers.parse("{count:d} episodes were played in all"))
def played_in_all(ctx: Ctx, count: int) -> None:
    assert len(ctx.fakes.rollouts) == count
    assert ctx.result is not None
    assert ctx.result.played == count


# --- A comparison that names the ladder ------------------------------------------------------


@given(parsers.parse('a comparison spec on the "{profile}" profile that names the ladder'))
def comparison_names(ctx: Ctx, profile: str) -> None:
    write_calibration(ctx.root, COMPARISON, block=5, cap=5, candidates=1)
    write_spec(
        ctx.root, COMPARISON, layers=("prompt",), block=5, cap=5, calibration=COMPARISON,
        profile=profile,
    )  # fmt: skip
    amend_spec(ctx.root, COMPARISON, ladder=LADDER, cost_axis="tokens_priced_as_hosted")
    ctx.profile = profile


@when("the comparison's plan is asked for")
def plan_asked(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    try:
        cli_comparison(
            ctx.settings(ctx.profile), COMPARISON, seed=None, report_only=False,
            plan_only=True, simulate=False, factorial=False,
        )  # fmt: skip
    except typer.Exit as stopped:
        ctx.exit = stopped.exit_code
    captured = capsys.readouterr()
    ctx.out, ctx.err = captured.out, captured.err


@then(parsers.parse('the plan is refused at "{path}" naming "{text}"'))
def plan_refused(ctx: Ctx, path: str, text: str) -> None:
    assert ctx.exit == 2, (ctx.exit, ctx.out, ctx.err)
    line = next(
        (
            x
            for x in ctx.err.splitlines()
            if x.startswith(f"experiments/{COMPARISON}.yaml: {path}:")
        ),
        "",
    )
    assert line, ctx.err
    assert text in line, line
    assert LADDER in line, line


@then("the refusal says how a rung is played")
def refusal_says_how(ctx: Ctx) -> None:
    assert f"habitat experiment {LADDER} --profile <rung>" in ctx.err, ctx.err
    assert f"habitat experiment {LADDER} --report" in ctx.err, ctx.err


@then("no comparison was registered")
def not_registered(ctx: Ctx) -> None:
    assert not (ctx.data / comparison_run_name(COMPARISON, SEED)).exists()
    assert "Registration digest" not in ctx.out


@then("the plan is not refused, and says nothing was played or recorded")
def plan_goes_on(ctx: Ctx) -> None:
    assert ctx.exit is None, (ctx.out, ctx.err)
    assert f"Layer comparison `{COMPARISON}` on the `stub` profile" in ctx.out
    assert "refused" not in ctx.out, ctx.out
    assert "Nothing was played or recorded." in ctx.out


# --- The command line -------------------------------------------------------------------------


@when("the ladder's report is asked for on the command line")
def report_on_cli(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from habitat_control import cli

    monkeypatch.setenv("HABITAT_DATA_DIR", str(ctx.data))
    arguments = ["experiment", LADDER, "--workspace", str(ctx.root), "--profile", "stub"]
    ran = CliRunner().invoke(cli.app, [*arguments, "--report", "--direct"])
    assert ran.exit_code == 0, ran.output
    ctx.out = ran.output
    planned = CliRunner().invoke(cli.app, [*arguments, "--plan", "--direct"])
    assert planned.exit_code == 0, planned.output
    assert "Rung `stub`: run exp-ladder-check-stub-s0" in planned.output, planned.output
    assert "Nothing was played or recorded." in planned.output


@then(parsers.parse('it prints "{head}" and each rung as not played'))
def cli_report(ctx: Ctx, head: str) -> None:
    lines = ctx.out.splitlines()
    assert lines[0] == head, lines[:3]
    assert "- stub: not played." in lines
    assert "- test: not played." in lines
