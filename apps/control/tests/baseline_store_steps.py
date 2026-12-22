"""Step definitions for the scenario "B150.52 A baseline condition is measured through the
store" of features/record_one_store_paths.feature (design note 150 §8, amendment of 20 Nov
2026). Offline: the reference workspace and the fake env, rollout and grader, as
`test_baseline_feature` measures a condition, on the store a suite names by defining the
fixture `on_store` (an `OnStore`): in-memory stores, or a throwaway Postgres under `docker`.

The condition's run, its log and its episodes' archives are the store's. What stays in the data
directory is what note 150 §8 leaves there until its later steps: the baselines log and the
lock a measurement takes beside it, and nothing else."""

import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
import yaml
from habitat_core.episodes import Outcome
from habitat_core.events import Actor, ConditionItemRecorded, EpisodeGraded
from pytest_bdd import given, then, when

from habitat_control.ports import Stores
from habitat_control.shell.baselines import Measured, adopt, baselines_log, measure_condition
from habitat_control.shell.runner import Settings
from habitat_control.shell.stores import BASELINES_LOG, read_log, run_archives

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for

BASELINE = "retail"
PERSON = Actor(kind="human", id="tester")
# What the data directory holds after a measurement on a store other than the files (note 150
# §8, moved by its step 2): the baselines log, and the lock one measurement of a condition
# takes beside it.
WRITERS = "baselines/writers/"


def _everyone_passes(resolve: str, department: str, task: str) -> tuple[Outcome, bool]:
    return "pass", False


def _no_wait(seconds: float) -> None:
    return None


class _Fakes(FakeServices):
    """The fakes, one request at a time (as `test_baseline_feature`'s)."""

    def __init__(self) -> None:
        super().__init__(behaviour=_everyone_passes)
        self.lock = threading.Lock()

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            return super().handle(request)


@dataclass
class OnStore:
    """The store a suite plays on: its stores, the settings that name it, and what puts it at
    a data directory for the scenario's duration (none for a store the settings name)."""

    name: str
    stores: Stores
    settings: Callable[[Settings], Settings]
    at: Callable[[Path], AbstractContextManager[object]]


@dataclass
class Ctx:
    settings: Settings | None = None
    data: Path | None = None
    fakes: _Fakes = field(default_factory=_Fakes)
    measured: Measured | None = None


@pytest.fixture
def ctx(on_store: OnStore, tmp_path: Path) -> Iterator[Ctx]:
    found = Ctx()
    with on_store.at(tmp_path / "ws" / "runs"):
        yield found


def _lineage(root: Path) -> None:
    """Retail's lineage with a held-out draw of three tasks, played twice, and no selection
    part: `test_baseline_feature`'s smallest condition."""
    path = root / "constitution" / "baseline-conditions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["baselines"] = {
        BASELINE: {
            "department": "retail",
            "agent": "gus",
            "selection": False,
            "held_out": {"split": "evaluation"},
            "draw": {"seed": 7, "size": 3, "block": 3},
        }
    }
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


def _settings(ctx: Ctx) -> Settings:
    assert ctx.settings is not None
    return ctx.settings


def _data(ctx: Ctx) -> Path:
    assert ctx.data is not None
    return ctx.data


def _items(ctx: Ctx) -> list[ConditionItemRecorded]:
    log = baselines_log(_settings(ctx))
    return [e.payload for e in log if isinstance(e.payload, ConditionItemRecorded)]


@given("the reference workspace with the fake services on the store")
def workspace_on_store(ctx: Ctx, on_store: OnStore, tmp_path: Path) -> None:
    root = copy_reference(tmp_path / "ws")
    _lineage(root)
    ctx.data = tmp_path / "ws" / "runs"
    ctx.settings = on_store.settings(settings_for(root, ctx.data))
    adopt(ctx.settings, REGISTRY, BASELINE, "new_scan", actor=PERSON, client=ctx.fakes.client)


@when("a baseline condition is measured")
def condition_measured(ctx: Ctx) -> None:
    ctx.measured = measure_condition(
        _settings(ctx), REGISTRY, BASELINE, budget_eur=5.0, client=ctx.fakes.client,
        sleep=_no_wait,
    )  # fmt: skip
    assert ctx.measured.coverage.covered


@then("the condition's run, its log and its episodes' archives are in the store")
def in_the_store(ctx: Ctx, on_store: OnStore) -> None:
    measured = ctx.measured
    assert measured is not None
    stores = on_store.stores
    items = _items(ctx)
    assert len(items) == 6
    assert {i.run for i in items} == {measured.account}
    assert measured.account in stores.runs.names()
    log = read_log(stores, measured.account)
    graded = {e.payload.trajectory for e in log if isinstance(e.payload, EpisodeGraded)}
    assert {i.trajectory for i in items} <= graded
    archives = run_archives(stores, measured.account)
    for item in items:
        found = archives.read(item.trajectory)
        assert found is not None
        assert found.episode_id == item.episode_id


@then("the data directory holds no run's log, archives or artefacts, only the baselines log")
def only_the_baselines_log(ctx: Ctx) -> None:
    data = _data(ctx)
    files = sorted(p.relative_to(data).as_posix() for p in data.rglob("*") if p.is_file())
    locks = [f for f in files if f.startswith(WRITERS) and f.endswith(".lock")]
    assert len(locks) == 1, files
    assert [f for f in files if f not in locks] == [BASELINES_LOG.as_posix()], files
