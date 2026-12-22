"""The Overview's lab cards in control (design note 055, amendment of 21 Oct 2026): a card
per run of the record, each folded again only when its log changed, and the workspace's
baseline lineages with their conditions on the profile on screen.

Design note 150 §8: the runs, their logs and the followed run come from the store
`HABITAT_STORE` names (`shell.stores`), never from the data directory's files. The baselines
log stays a file on every store until note 150 §8 step 2 moves it (`_baselines`).

Both are read-only: nothing here plays, adopts, measures or writes.
"""

import json
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml
from habitat_core.baseline import (
    SETTINGS_FILE,
    BaselineRef,
    BaselinesView,
    ConditionSettings,
    NeededTask,
    baseline_accounts,
    baselines_view,
    condition_needs,
    condition_settings,
    held_out_draw,
)
from habitat_core.events import Log
from habitat_core.runs import RunCard, RunsView, run_card, visit_runs
from habitat_core.splits import LOCK_FILE, SplitLock

from habitat_control.core.run_detail import RunDetail, reused_from, run_detail
from habitat_control.ports import Stores
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import (
    baselines_log,
    followed,
    read_log,
    run_stamp,
    stores_at,
)


def _baselines(data_dir: Path) -> Log:
    """The baselines log (design note 119); none when it is missing or does not load. It is
    opened where the baselines are (`shell.baselines.baselines_file`), the one place."""
    from habitat_control.shell.baselines import baselines_file

    try:
        return baselines_file(baselines_log(data_dir)).read()
    except StoreError:
        return ()


def log_of(stores: Stores, name: str) -> Log | None:
    """A run's log, only for a run of the record (B055.20, note 135): the name is looked up
    among the runs, never joined to a path. Empty when its log does not load."""
    found = stores.runs.log(name)
    if found is None:
        return None
    try:
        return found.read()
    except StoreError:
        return ()


@dataclass(frozen=True, slots=True)
class _Cached:
    stamp: tuple[object, bool]
    card: RunCard


class RunCards:
    """The record's runs as cards. A card is kept while its log's change marker (`run_stamp`:
    a file's size and time, else the log's head), and whether a baseline version names the
    run, are unchanged (B055.15). `stores` are the record's; without them, the store
    `HABITAT_STORE` names at `data_dir`, looked up on first use. `data_dir` is where the
    baselines log is."""

    def __init__(self, data_dir: Path, stores: Stores | None = None) -> None:
        self._data_dir = data_dir
        self._stores = stores
        self._cards: dict[str, _Cached] = {}
        self.folds = 0

    @property
    def stores(self) -> Stores:
        if self._stores is None:
            self._stores = stores_at(self._data_dir)
        return self._stores

    def accounts(self) -> dict[str, BaselineRef]:
        return baseline_accounts(_baselines(self._data_dir))

    def view(self) -> RunsView:
        stores = self.stores
        accounts = self.accounts()
        cards: list[RunCard] = []
        names = stores.runs.names()
        for name in names:
            marker = run_stamp(stores, name)
            stamp = (marker, name in accounts)
            cached = self._cards.get(name)
            if cached is None or marker is None or cached.stamp != stamp:
                self.folds += 1
                log = read_log(stores, name)
                card = run_card(name, log, accounts, _visit_sources(stores, name, log, names))
                cached = _Cached(stamp=stamp, card=card)
                self._cards[name] = cached
            cards.append(cached.card)
        return RunsView(following=followed(stores), runs=tuple(cards))

    def log(self, name: str) -> Log | None:
        """Design note 135: a run's log, only for a run of the record."""
        return log_of(self.stores, name)

    def detail(self, name: str) -> RunDetail | None:
        """A run's drill-down, only for a run of the record (B055.20): the name is looked up
        among them, never joined to a path."""
        stores = self.stores
        log = log_of(stores, name)
        if log is None:
            return None
        names = stores.runs.names()
        card = run_card(name, log, self.accounts(), _visit_sources(stores, name, log, names))
        # Design note 138 §7: the runs this one's steps reused episodes from, by name among
        # the record's runs.
        sources = {
            source: found
            for source in (reused_from(log) if card.kind == "experiment" else ())
            if source in names and (found := log_of(stores, source)) is not None
        }
        return run_detail(card, log, following=name == followed(stores), sources=sources)


def _visit_sources(stores: Stores, run: str, log: Log, names: tuple[str, ...]) -> dict[str, Log]:
    """Design note 144 §7a: the logs holding a finished scenarios loop's visits' episodes, by
    name among the record's runs (a start's are the run it was copied from)."""
    return {
        name: found
        for name in visit_runs(log)
        if name != run and name in names and (found := log_of(stores, name)) is not None
    }


class FollowedRunLog:
    """The followed run's log for the page (note 128 §1, §6), read again only when the
    followed run or its log's change marker (`run_stamp`) changes; every request shares that
    read. It replaces the file store's `FollowedLog` on every store (design note 150 §8)."""

    def __init__(self, stores: Stores) -> None:
        self._stores = stores
        self._lock = threading.Lock()
        self._stamp: tuple[str, object] | None = None
        self._log: Log = ()

    def __call__(self) -> Log:
        run = followed(self._stores)
        if run is None:
            return ()
        marker = run_stamp(self._stores, run)
        if marker is None:
            return ()
        stamp = (run, marker)
        with self._lock:
            if stamp != self._stamp:
                self._log = read_log(self._stores, run)
                self._stamp = stamp
            return self._log

    def running(self) -> bool:
        """Whether the followed run's writer is alive (note 128 §2)."""
        run = followed(self._stores)
        return run is not None and self._stores.runs.running(run)


def served_runs(run_id: str, log: Log) -> RunsView:
    """A replay of one log: that run alone, followed (B055.11)."""
    return RunsView(following=run_id, runs=(run_card(run_id, log, {}),))


def served_detail(run_id: str, log: Log, name: str) -> RunDetail | None:
    """A replay of one log: the drill-down of that run alone (B055.20)."""
    if name != run_id:
        return None
    return run_detail(run_card(run_id, log, {}), log, following=True)


def _settings(constitution: Path) -> ConditionSettings:
    path = constitution / SETTINGS_FILE
    if not path.is_file():
        return ConditionSettings()
    found = condition_settings(yaml.safe_load(path.read_text(encoding="utf-8")))
    return ConditionSettings() if isinstance(found, tuple) else found


def _needed(settings: ConditionSettings, constitution: Path) -> dict[str, tuple[NeededTask, ...]]:
    """The tasks each lineage's condition holds, from the split lock. A lineage drawn from a
    pool needs the env runtime's listing, which a read-only page does not ask for: none."""
    path = constitution / LOCK_FILE
    if not path.is_file():
        return {}
    lock = SplitLock.model_validate(json.loads(path.read_text(encoding="utf-8")))
    found: dict[str, tuple[NeededTask, ...]] = {}
    for name, chosen in settings.baselines.items():
        if chosen.held_out.pool is not None or chosen.held_out.journeys is not None:
            continue
        drawn = held_out_draw(chosen, lock)
        if isinstance(drawn, tuple):
            continue
        needed = condition_needs(chosen, lock, drawn)
        if isinstance(needed, tuple):
            found[name] = needed
    return found


def workspace_baselines(constitution: Path, data_dir: Path, profile: str | None) -> BaselinesView:
    """The workspace's lineages and their conditions on `profile` (B055.14); no lineage card
    without a profile, since a condition is a version measured on one."""
    if profile is None:
        return BaselinesView()
    settings = _settings(constitution)
    log = _baselines(data_dir)
    return baselines_view(log, settings, profile, _needed(settings, constitution))
