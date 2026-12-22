"""Step definitions for features/baseline_pin.feature (design note 154 §7). Offline: runs in a
data directory, the submission's baseline step with note 134's preparation replaced by a
recorder, and two scans of fake services."""

import dataclasses
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.baseline import BaselineContent, kept_baseline
from habitat_core.events import ScenariosRan
from habitat_core.lab_types import LabConfig
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control import cli
from habitat_control.lab_cli import earlier_runs, lab_specs
from habitat_control.shell import baselines, services
from habitat_control.shell.lab import lab_run_name
from habitat_control.shell.runner import SYSTEM, Settings, ensure_run

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

scenarios("baseline_pin.feature")

NAME = "layers-commerce-workstation"


@dataclass
class Ctx:
    tmp: Path
    settings: Settings | None = None
    prepared: list[str] = field(default_factory=list[str])
    said: list[str] = field(default_factory=list[str])
    runs: tuple[str, ...] = ()
    scans: list[BaselineContent] = field(default_factory=list[BaselineContent])
    found: Any = None


@pytest.fixture
def ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Ctx:
    found = Ctx(tmp=tmp_path)

    def recorded(*_: object, **__: object) -> baselines.Prepared:
        found.prepared.append("brought up to date")
        return baselines.Prepared(baseline="commerce-demo", generated=None, measure=None, missing=0)

    monkeypatch.setattr(baselines, "experiment_baseline", recorded)
    monkeypatch.setattr(services, "require", lambda *_: REGISTRY)
    del capsys
    return found


def _settings(ctx: Ctx) -> Settings:
    assert ctx.settings is not None
    return ctx.settings


def _start(settings: Settings, run: str, source: str, seed: int) -> None:
    store = ensure_run(settings, run, seed)
    store.append(
        ScenariosRan(
            purpose="start", layout="scenarios", config=LabConfig(agents={}), journeys=(),
            source=source,
        ),
        SYSTEM, datetime.now(UTC),
    )  # fmt: skip


@given(
    parsers.parse(
        'an experiment naming the baseline "{lineage}", whose versions 1 and 2 were measured'
    )
)
def named(ctx: Ctx, lineage: str) -> None:
    root = copy_reference(ctx.tmp)
    path = root / "constitution" / "experiments" / f"{NAME}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["baseline"] = {"lineage": lineage, "budget_eur": 15}
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    ctx.settings = dataclasses.replace(
        settings_for(root, ctx.tmp / "runs"), profile="workstation_fast"
    )
    for number in (1, 2):
        ensure_run(ctx.settings, f"baseline-{lineage}-v{number}", 0)


@given("its first loop has not recorded its start")
def not_started(ctx: Ctx) -> None:
    spec = lab_specs(_settings(ctx), NAME, "layers")[0]
    ensure_run(_settings(ctx), lab_run_name(NAME, spec.seeds[0]), spec.seeds[0])


@given("its first loop started from version 1's run")
def started_v1(ctx: Ctx) -> None:
    spec = lab_specs(_settings(ctx), NAME, "layers")[0]
    first = spec.seeds[0]
    _start(_settings(ctx), lab_run_name(NAME, first), "baseline-commerce-demo-v1", first)


def _submit(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    cli._with_baseline(_settings(ctx), NAME, (), str(_settings(ctx).root), True)  # pyright: ignore[reportPrivateUsage]
    ctx.said = capsys.readouterr().out.splitlines()


@when("the experiment is submitted")
def submitted(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    _submit(ctx, capsys)


@when("the experiment is submitted again under the same name")
def submitted_again(ctx: Ctx, capsys: pytest.CaptureFixture[str]) -> None:
    _submit(ctx, capsys)


@then("its baseline is brought up to date as note 134 says")
def up_to_date(ctx: Ctx) -> None:
    assert ctx.prepared == ["brought up to date"]


@then("its baseline is not brought up to date, and the submission says it is pinned at version 1")
def pinned(ctx: Ctx) -> None:
    assert ctx.prepared == []
    assert any("pinned at v1 for this experiment" in line for line in ctx.said), ctx.said


@when("the second loop's earlier runs are read")
def second_reads(ctx: Ctx) -> None:
    spec = lab_specs(_settings(ctx), NAME, "layers")[0]
    ctx.runs = earlier_runs(_settings(ctx), NAME, spec, spec.seeds[1], simulate=False)


@then("they are the first loop's run and version 1's run, not version 2's")
def reads_v1(ctx: Ctx) -> None:
    spec = lab_specs(_settings(ctx), NAME, "layers")[0]
    assert ctx.runs == (lab_run_name(NAME, spec.seeds[0]), "baseline-commerce-demo-v1")


@given(parsers.parse('a version 1 of the baseline "{lineage}" scanned with the rollout\'s code'))
def scanned(ctx: Ctx, lineage: str) -> None:
    del lineage
    root = copy_reference(ctx.tmp)
    ctx.settings = settings_for(root, ctx.tmp / "runs")
    fakes = FakeServices()
    fakes.codes = {"env": "e" * 64, "rollout": "r" * 64}
    ctx.found = fakes
    ctx.scans = [baselines.current_content(ctx.settings, REGISTRY, fakes.client)]


@when("the rollout is rebuilt and a loop pinned to version 1 reads its baseline")
def rebuilt(ctx: Ctx) -> None:
    fakes: FakeServices = ctx.found
    fakes.codes = {**fakes.codes, "rollout": "s" * 64}
    ctx.scans.append(baselines.current_content(_settings(ctx), REGISTRY, fakes.client))


@then(
    parsers.parse(
        'it records that it keeps version 1 of "{lineage}", naming the episode code as changed'
    )
)
def keeps(ctx: Ctx, lineage: str) -> None:
    pinned, observed = ctx.scans
    kept = kept_baseline(lineage, 1, f"baseline-{lineage}-v1", pinned, observed)
    assert kept is not None
    assert kept.version == 1
    assert kept.run == f"baseline-{lineage}-v1"
    assert any("episode_code" in changed for changed in kept.changed), kept.changed


@then("a loop on an unchanged workspace records nothing")
def unchanged(ctx: Ctx) -> None:
    pinned = ctx.scans[0]
    assert kept_baseline("commerce-demo", 1, "baseline-commerce-demo-v1", pinned, pinned) is None


@given(parsers.parse('its spec names the start run "{run}", which exists'))
def names_start(ctx: Ctx, run: str) -> None:
    path = _settings(ctx).root / "constitution" / "experiments" / f"{NAME}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["start"] = run
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    ensure_run(_settings(ctx), run, 7)


@when("the first loop's earlier runs are read")
def first_reads(ctx: Ctx) -> None:
    spec = lab_specs(_settings(ctx), NAME, "layers")[0]
    ctx.runs = earlier_runs(_settings(ctx), NAME, spec, spec.seeds[0], simulate=False)


@then(parsers.parse('they are "{run}" alone'))
def start_alone(ctx: Ctx, run: str) -> None:
    assert ctx.runs == (run,)
