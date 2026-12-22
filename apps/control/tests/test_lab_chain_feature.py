"""Step definitions for features/lab_chain.feature (design note 131). Offline: the synthetic
world, through the command line's runner."""

import dataclasses
from pathlib import Path

import pytest
import typer
import yaml
from habitat_core.events import LabPlanned, LabStepped, LabStopped, Log
from habitat_core.jobs import LabJob
from habitat_core.jsonl import Loaded, load
from habitat_core.lab import PROMOTED, LabPolicy, LabSpec, decide_step, load_lab_spec, pair
from habitat_core.lab_types import PanelRun
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.lab_cli import lab_jobs, run_layers
from habitat_control.shell.improve import searches_code
from habitat_control.shell.lab import adoption, spec_file

from .fake_services import copy_reference, settings_for

scenarios("lab_chain.feature")


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.name = ""
        self.refused = ""
        self.output: list[str] = []
        self.needs: list[tuple[str, ...]] = []
        self.ids: list[str] = []

    def settings(self):  # type: ignore[no-untyped-def]
        return settings_for(self.root, self.data)

    def log(self, seed: int) -> Log:
        path = self.data / f"sim-{self.name}-s{seed}" / "events.jsonl"
        found = load(path.read_text(encoding="utf-8"))
        assert isinstance(found, Loaded)
        return found.log


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given(
    parsers.parse(
        'the layers spec "{name}" chained over seeds {first:d} and {second:d}, with frontier '
        "adoption"
    )
)
def chained_spec(ctx: Ctx, name: str, first: int, second: int) -> None:
    path = spec_file(ctx.root, "constitution", name)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["seeds"] = [first, second]
    data["chain"] = True
    data["policy"]["adoption"] = "frontier"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    ctx.name = name


def run(ctx: Ctx, seed: int | None) -> None:
    try:
        run_layers(
            ctx.settings(), ctx.name, seed=seed, report_only=False, plan_only=False,
            simulate=True, campaign=None,
        )  # fmt: skip
    except typer.Exit as error:
        ctx.refused = f"exit {error.exit_code}"


@when("only its second iteration runs on the synthetic world")
def second_only(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    run(ctx, 1)
    ctx.refused += capsys.readouterr().err


@when("it runs on the synthetic world")
def run_all(ctx: Ctx) -> None:
    run(ctx, None)
    assert not ctx.refused, ctx.refused


@then(parsers.parse('it is refused naming "{previous}"'))
def refused(ctx: Ctx, previous: str) -> None:
    assert "exit 2" in ctx.refused
    assert previous in ctx.refused


@then("nothing was recorded for the second iteration")
def nothing_recorded(ctx: Ctx) -> None:
    assert not (ctx.data / f"sim-{ctx.name}-s1").exists()


def steps(log: Log) -> list[LabStepped]:
    return [e.payload for e in log if isinstance(e.payload, LabStepped)]


@then("no probe step was promoted at once")
def no_probe_promoted(ctx: Ctx) -> None:
    for seed in (0, 1):
        for s in steps(ctx.log(seed)):
            if s.phase == "probe":
                assert s.outcome not in PROMOTED, s


@then("each iteration adopted at most one probe, the eligible one with the largest frontier gain")
def adopted_largest(ctx: Ctx) -> None:
    for seed in (0, 1):
        found = steps(ctx.log(seed))
        adopted = [s for s in found if s.phase == "adopt"]
        eligible = [s for s in found if s.outcome == "eligible"]
        assert len(adopted) <= 1
        if eligible:
            assert len(adopted) == 1
            best = max(s.frontier.gain for s in eligible if s.frontier is not None)
            assert adopted[0].frontier is not None
            assert adopted[0].frontier.gain == best
            assert adopted[0].candidate in [s.candidate for s in eligible]


def planned(log: Log) -> LabPlanned:
    found = next(e.payload for e in log if isinstance(e.payload, LabPlanned))
    assert isinstance(found, LabPlanned)
    return found


@then(parsers.parse('the second iteration\'s plan records what it carried from "{previous}"'))
def carried_from(ctx: Ctx, previous: str) -> None:
    second = planned(ctx.log(1))
    assert second.carried is not None
    assert second.carried.previous == previous
    assert second.carried.iteration == 2
    assert set(second.carried.priors) == set(second.layers)
    assert planned(ctx.log(0)).carried is None


@then("the second iteration's start is the carried start")
def start_is_carried(ctx: Ctx) -> None:
    second = planned(ctx.log(1))
    assert second.carried is not None
    assert second.baseline == second.carried.start
    baseline = next(s for s in steps(ctx.log(1)) if s.layer == "baseline")
    assert baseline.candidate == second.carried.start


@then("every layer probed or stopped before any stepped twice in each iteration")
def probed_each(ctx: Ctx) -> None:
    for seed in (0, 1):
        log = ctx.log(seed)
        layers = set(planned(log).layers)
        seen: set[str] = set()
        for envelope in log:
            payload = envelope.payload
            if isinstance(payload, LabStopped) and payload.layer is not None:
                seen.add(payload.layer)
            if isinstance(payload, LabStepped) and payload.phase in ("probe", "thompson"):
                if payload.layer in seen and payload.phase == "thompson":
                    assert seen >= layers, (seed, seen)
                seen.add(payload.layer)
        assert seen >= layers


@then("the chain's report lists two iterations and the trajectory of the panel's pass rate")
def chain_written(ctx: Ctx) -> None:
    text = (ctx.data / f"sim-chain-{ctx.name}" / "report.md").read_text(encoding="utf-8")
    assert "2 iteration(s)" in text
    assert "from the start of iteration 1 to the end of iteration 2" in text
    rows = [
        line for line in text.splitlines() if line.startswith("| 1 |") or line.startswith("| 2 |")
    ]
    assert len(rows) == 2


@then(parsers.parse('a round asked to search code with components "{named}" searches no code'))
def no_code(named: str) -> None:
    assert not searches_code(True, tuple(n.strip() for n in named.split(",")))


@then(parsers.parse('a round asked to search code with components "{named}" searches code'))
def code(named: str) -> None:
    assert searches_code(True, tuple(n.strip() for n in named.split(",")))


@then("a round asked to search code with no components searches code")
def code_by_default() -> None:
    assert searches_code(True, ())


@when("its jobs are submitted")
def submitted(ctx: Ctx) -> None:
    # The spec is for the `fast` profile (note 123): its jobs are submitted on it.
    settings = dataclasses.replace(ctx.settings(), profile="fast")
    jobs = lab_jobs(settings, ctx.name, "layers", workspace=str(ctx.root), direct=True)
    ctx.ids = [j.id for j in jobs]
    ctx.needs = [j.needs for j in jobs]
    assert all(isinstance(j.spec, LabJob) for j in jobs)


@then("the second job needs the first")
def second_needs_first(ctx: Ctx) -> None:
    assert len(ctx.ids) == 2
    assert ctx.needs == [(), (ctx.ids[0],)]


# --- B131.11 and B131.13 --------------------------------------------------------------------


def local(passes: int, seconds: float, tokens: int) -> tuple[PanelRun, ...]:
    return tuple(
        PanelRun(
            department="retail", task_id=str(i), seed=0, passed=i < passes, spend_usd=None,
            tokens=tokens, seconds=seconds, episode_id=f"e{i}",
        )
        for i in range(10)
    )  # fmt: skip


def frontier_spec(adoption: str) -> LabSpec:
    found = load_lab_spec(
        {
            "version": 0, "kind": "layers", "agent": "gus", "departments": ["retail"],
            "seeds": [0], "budget": {"tokens": 1_000_000}, "layers": {"prompt": {}},
            "policy": {"adoption": adoption},
        },
        "x",
    )  # fmt: skip
    assert isinstance(found, LabSpec)
    return found


@then('under frontier adoption a dominated candidate the rule promotes is recorded as "no_gain"')
def dominated(ctx: Ctx) -> None:
    paired = pair(local(5, 30.0, 100_000), local(5, 60.0, 50_000))
    assert decide_step(paired, LabPolicy()).outcome == "promoted_efficiency"
    outcome, reasons, found = adoption(
        "promoted_efficiency", paired, frontier_spec("frontier"), "probe"
    )
    assert outcome == "no_gain"
    assert found is not None
    assert not found.eligible
    assert any("dominated" in r for r in reasons)


@then(parsers.parse('under frontier adoption an eligible {phase} is recorded as "{expected}"'))
def eligible(ctx: Ctx, phase: str, expected: str) -> None:
    paired = pair(local(9, 60.0, 50_000), local(4, 60.0, 50_000))
    which = "probe" if phase == "probe" else "thompson"
    outcome, _, found = adoption("promoted", paired, frontier_spec("frontier"), which)
    assert outcome == expected
    assert found is not None
    assert found.eligible


@then(
    'under stepwise adoption a candidate the rule promotes is recorded as "promoted" with no '
    "frontier"
)
def stepwise(ctx: Ctx) -> None:
    paired = pair(local(9, 60.0, 50_000), local(4, 60.0, 50_000))
    outcome, reasons, found = adoption("promoted", paired, frontier_spec("stepwise"), "probe")
    assert (outcome, reasons, found) == ("promoted", (), None)
