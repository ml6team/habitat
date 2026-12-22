"""Step definitions for features/record_one_store.feature (design note 150 §3 and §8,
amendment of 20 Nov 2026). A test module names the store by defining the fixture `chosen` (a
`Chosen`): in-memory stores offline, a throwaway Postgres under `docker`. Both are given a
clock the test moves, so a lease lapses without waiting."""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.events import Envelope
from pytest_bdd import given, then, when

from habitat_control.ports import Stores
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import (
    DEFAULT_STORE,
    LeasedLog,
    held_log,
    injected,
    store_kind,
    stores_at,
)

from .port_steps import recorded_archive, recorded_log

RUN = "one-store"
SOURCE = Path(__file__).resolve().parents[1] / "src" / "habitat_control"
T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)

# B150.46: what builds a run's files from a path, and the modules allowed to, each with why.
OPENS_FILES = (
    r"\bJsonlEventStore\(",
    r"\bHeldLog\(",
    r"\bTrajectoryStore\(",
    r"\bFileArtefactStore\(",
)
JOINS_RUN_FILES = (
    r'"events\.jsonl"',
    r'"trajectories"',
    r"\bload_log\(",
    r"\brun_dirs\(",
    r"\blatest_run\(",
    r"\bfollowed_run\(",
    r"\brun_running\(",
    r"\bmark_writer\(",
)
ALLOWED = {
    "shell/store.py": "the file adapters",
    "shell/files.py": "the file adapters",
    "shell/artefacts.py": "the file adapter of the artefacts",
    "shell/stores.py": "the one place that chooses the store",
    "shell/export.py": "an export is a directory (note 150 §8)",
    "shell/transfer.py": "import from a data volume or an export, export to a directory",
    "shell/jobstore.py": "the scheduler's log, moved by note 150 §8 step 2",
}
# A line that reads a file a person named (a log on the command line, a fixture), not a run of
# the data directory, says so; the guard leaves it to review.
NAMED_FILE = "# a named file, not the store"


def _next(chosen: "Chosen") -> Envelope:
    """The recorded loop's next envelope: what the run's log can take after what it holds."""
    found = chosen.open().runs.log(RUN)
    held = len(found.read()) if found is not None else 0
    return recorded_log("loop-1.events.jsonl")[held]


def _append_next(chosen: "Chosen", held: "LeasedLog") -> Envelope:
    found = _next(chosen)
    return held.append(found.payload, found.actor, found.at)


@dataclass
class Clock:
    at: datetime = T0

    def __call__(self) -> datetime:
        return self.at


@dataclass
class Chosen:
    """The store the scenarios play on, its clock, and the data directory it must leave empty."""

    name: str
    make: Callable[[Callable[[], datetime]], Stores]
    data_dir: Path
    clock: Clock = field(default_factory=Clock)
    stores: Stores | None = None

    def open(self) -> Stores:
        if self.stores is None:
            self.stores = self.make(self.clock)
        return self.stores


@dataclass
class Ctx:
    first: LeasedLog | None = None
    second: LeasedLog | None = None
    refused: StoreError | None = None
    environ: dict[str, str] = field(default_factory=dict[str, str])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _hits(patterns: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for path in sorted(SOURCE.rglob("*.py")):
        name = path.relative_to(SOURCE).as_posix()
        if name in ALLOWED:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if NAMED_FILE in line or line.lstrip().startswith("#"):
                continue
            found += [f"{name}:{number}: {line.strip()}" for p in patterns if re.search(p, line)]
    return found


@given("the modules of control")
def modules() -> None:
    assert (SOURCE / "shell" / "stores.py").is_file()


@then(
    "none outside the file adapters and the stores not yet moved builds a log, archive or "
    "artefact store from a path"
)
def no_file_stores() -> None:
    assert _hits(OPENS_FILES) == []


@then("none joins a run's directory to its log or its archives, or lists the data directory's runs")
def no_run_files() -> None:
    assert _hits(JOINS_RUN_FILES) == []


def _hold(chosen: Chosen, seconds: float = 30.0) -> LeasedLog:
    stores = chosen.open()
    assert stores.leases is not None
    return LeasedLog(stores.runs.create(RUN), stores.leases, RUN, seconds=seconds)


@given("a run held by a first writer on the store")
def held_first(ctx: Ctx, chosen: Chosen) -> None:
    held = held_log(chosen.open(), RUN)
    assert isinstance(held, LeasedLog)
    ctx.first = held
    _append_next(chosen, held)


@given("a run held by a first writer on the store, with a lease of a second")
def held_short(ctx: Ctx, chosen: Chosen) -> None:
    ctx.first = _hold(chosen, seconds=1.0)
    _append_next(chosen, ctx.first)


@when("a second writer tries to hold it")
def second_tries(ctx: Ctx, chosen: Chosen) -> None:
    with pytest.raises(StoreError) as refused:
        _hold(chosen)
    ctx.refused = refused.value


@then("it is refused, naming that another writer holds it")
def refused(ctx: Ctx) -> None:
    assert ctx.refused is not None
    assert "held by another writer" in str(ctx.refused)


@then("the run reads as running")
def running(chosen: Chosen) -> None:
    assert chosen.open().runs.running(RUN)


@when("the first writer stops renewing and its lease lapses")
def lapses(ctx: Ctx, chosen: Chosen) -> None:
    assert ctx.first is not None
    ctx.first.stop_renewing()
    chosen.clock.at += timedelta(seconds=2)


@when("the first writer lets go of it")
def lets_go(ctx: Ctx) -> None:
    assert ctx.first is not None
    ctx.first.close()


@then("the run reads as not running")
def not_running(chosen: Chosen) -> None:
    assert not chosen.open().runs.running(RUN)


@then("a second writer may hold it and append to its log, chained to the first's")
def second_holds(ctx: Ctx, chosen: Chosen) -> None:
    ctx.second = _hold(chosen)
    with ctx.second as held:
        before = held.head()
        added = _append_next(chosen, held)
        assert (added.seq, added.prev) == (before[0] + 1, before[1])
    log = chosen.open().runs.log(RUN)
    assert log is not None
    log.verify()
    assert len(log.read()) == 2


@when("the writer appends to its log, and an archive and an artefact are written")
def writes(ctx: Ctx, chosen: Chosen) -> None:
    assert ctx.first is not None
    stores = chosen.open()
    with injected(chosen.data_dir, stores):
        found = stores_at(chosen.data_dir)
        _append_next(chosen, ctx.first)
        digest = found.archives.write(recorded_archive())
        assert found.archives.read(digest) is not None
        assert found.artefacts.get(found.artefacts.put("context", 0, "{}")) is not None
    ctx.first.close()


@then("the data directory holds nothing")
def nothing(chosen: Chosen) -> None:
    assert not chosen.data_dir.exists() or not any(chosen.data_dir.rglob("*"))


@given("an environment that does not set HABITAT_STORE")
def unset(ctx: Ctx, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HABITAT_STORE", raising=False)
    ctx.environ = {}


@then('the store chosen is "postgres"')
def chosen_postgres(ctx: Ctx) -> None:
    assert DEFAULT_STORE == "postgres"
    assert store_kind(ctx.environ) == "postgres"


@then("a store it does not know is refused, naming the two it takes")
def unknown(tmp_path: Path) -> None:
    with pytest.raises(StoreError) as refused:
        stores_at(tmp_path, {"HABITAT_STORE": "sqlite"})
    assert "`files` or `postgres`" in str(refused.value)
    assert not any(tmp_path.iterdir())
