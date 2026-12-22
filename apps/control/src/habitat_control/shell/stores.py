"""Where the record lives (design note 150 §8): the one place that decides the store.

`HABITAT_STORE` names it: `postgres` (the default since 20 Nov 2026) is the database at
`HABITAT_DATABASE_URL` and nothing of a run's log, archives or artefacts is a file; `files` is
the data directory as before. Every reader and writer of a run's log, its episodes' archives
and the artefacts takes them from here, through the ports (`habitat_control.ports`), and never
builds a file store from a data directory itself.

A data directory is the address the rest of control already passes around, so the store is
looked up by it: `stores_at(data_dir)`. A run directory (`<data>/<run>`) is an address too,
`(stores_at(<data>), <run>)`, whether or not anything is on disk there.

A writer that holds a run for its lifetime (`held_log`) holds the file's lock on the file store
and the lease `run:<run>` on the others, renewed while it holds; "this run is running" is then
"its lease has not lapsed" (note 150 §3). A process that writes a run without holding it
(`mark_running`) marks it as the writer file did: on the file store `writer.json`, elsewhere a
lease of the process's, renewed while the process lives.

A test may put stores of its own at a data directory (`injected`): that is how in-memory stores
play the lab's and the baselines' paths offline. It is no setting.
"""

import fcntl
import os
import socket
import threading
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Protocol

from habitat_core.events import Actor, Envelope, Log, Payload

from habitat_control.ports import ArchiveStore, Due, EventStore, Leases, Stores
from habitat_control.shell.files import FileRuns, file_stores
from habitat_control.shell.store import (
    HeldLog,
    StoreError,
    TrajectoryStore,
    followed_run,
    mark_writer,
)

STORE_SETTING = "HABITAT_STORE"
FILES = "files"
POSTGRES = "postgres"
# 20 Nov 2026: "make HABITAT_STORE default value postgres".
DEFAULT_STORE = POSTGRES
RUN_LEASE = "run:"
# Note 150 §3: a held log's lease is renewed every 10 seconds and lapses after 30.
LEASE_SECONDS = 30.0
RENEW_SECONDS = 10.0
TRAJECTORIES = "trajectories"
# The workspace's log of baseline versions and conditions (note 119): a file on every store
# until note 150 §8 step 2 moves it, as the scheduler's log is.
BASELINES_LOG = Path("baselines") / "events.jsonl"

_injected: dict[Path, Stores] = {}


def store_kind(environ: Mapping[str, str] | None = None) -> str:
    """The store `HABITAT_STORE` names: in `environ`, else in the process's environment (a
    test's settings that name none take the one its suite pins), else Postgres."""
    for found in (environ, os.environ):
        if found is not None and found.get(STORE_SETTING):
            return found[STORE_SETTING]
    return DEFAULT_STORE


def on_postgres(environ: Mapping[str, str] | None = None) -> bool:
    return store_kind(environ) == POSTGRES


@contextmanager
def injected(data_dir: Path, stores: Stores) -> Generator[Stores]:
    """Tests only: `stores` are the store at `data_dir` while the block runs."""
    _injected[data_dir] = stores
    try:
        yield stores
    finally:
        _injected.pop(data_dir, None)


def stores_at(data_dir: Path, environ: Mapping[str, str] | None = None) -> Stores:
    """The record's stores for the data directory `data_dir`, as `HABITAT_STORE` names them.
    Raises `StoreError` with the reason when the database cannot be reached or its schema is
    not the one expected; nothing is written to disk in its place (B150.7)."""
    found = _injected.get(data_dir)
    if found is not None:
        return found
    kind = store_kind(environ)
    if kind == FILES:
        return file_stores(data_dir)
    if kind == POSTGRES:
        from habitat_control.shell.pg import postgres_stores  # the driver loads when asked for

        return postgres_stores({**os.environ, **(environ or {})})
    raise StoreError(f"{STORE_SETTING} is {kind!r}: it is `{FILES}` or `{POSTGRES}`")


def baselines_log(data_dir: Path) -> Path:
    """Where the baselines log is, on every store (note 150 §8, step 2 moves it)."""
    return data_dir / BASELINES_LOG


def run_at(run_dir: Path, environ: Mapping[str, str] | None = None) -> tuple[Stores, str]:
    """A run directory as an address: the stores of its data directory and the run's name."""
    return stores_at(run_dir.parent, environ), run_dir.name


def data_dir_of(stores: Stores) -> Path | None:
    """The data directory of the file store; None for any other."""
    return stores.runs.data_dir if isinstance(stores.runs, FileRuns) else None


def run_log(stores: Stores, run: str) -> EventStore:
    """The run's log, whether or not it holds an event yet."""
    return stores.runs.create(run)


def read_log(stores: Stores, run: str) -> Log:
    """The run's log; none when there is no such run or its log does not load (what every
    reader that skipped a missing or broken file did)."""
    found = stores.runs.log(run)
    if found is None:
        return ()
    try:
        return found.read()
    except StoreError:
        return ()


def run_archives(stores: Stores, run: str) -> ArchiveStore:
    """Where the run's archives are written and read: on the file store its own
    `trajectories/`, as before; elsewhere the archives, which are keyed by digest alone."""
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        return TrajectoryStore(data_dir / run / TRAJECTORIES)
    return stores.archives


def run_stamp(stores: Stores, run: str) -> tuple[object, ...] | None:
    """What changes when the run's log changes: the file's size and time on the file store,
    the head elsewhere. None for no such run."""
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        try:
            status = (data_dir / run / "events.jsonl").stat()
        except OSError:
            return None
        return (status.st_size, status.st_mtime_ns)
    found = stores.runs.log(run)
    return found.head() if found is not None else None


def followed(stores: Stores) -> str | None:
    """The run control follows for the map (B150.37); on the file store by the data volume's
    rule as before."""
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        found = followed_run(data_dir)
        return found.name if found is not None else None
    return stores.runs.followed()


class Held(Protocol):
    """A run's log held by one writer for its lifetime."""

    run: str

    def read(self, after: int | None = None) -> Log: ...
    def head(self) -> tuple[int, str]: ...
    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope: ...
    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]: ...
    def verify(self) -> None: ...
    def close(self) -> None: ...
    def __enter__(self) -> "Held": ...
    def __exit__(self, *_: object) -> None: ...


class _Keeper:
    """Renews the leases this process holds every `RENEW_SECONDS`, in one daemon thread. A
    renewal the store cannot answer now is tried again on the next pass; a lease that lapsed
    meanwhile is not taken again by a renewal."""

    def __init__(self) -> None:
        self._held: dict[tuple[int, str, str], Leases] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def keep(self, leases: Leases, name: str, holder: str) -> None:
        with self._lock:
            self._held[(id(leases), name, holder)] = leases
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._renew_forever, name="habitat-leases", daemon=True
                )
                self._thread.start()

    def kept(self, leases: Leases, name: str, holder: str) -> bool:
        with self._lock:
            return (id(leases), name, holder) in self._held

    def drop(self, leases: Leases, name: str, holder: str) -> None:
        with self._lock:
            self._held.pop((id(leases), name, holder), None)

    def _renew_forever(self) -> None:
        while True:
            time.sleep(RENEW_SECONDS)
            with self._lock:
                held = list(self._held.items())
            for (_, name, holder), leases in held:
                try:
                    leases.renew(name, holder)
                except Exception:
                    continue


_keeper = _Keeper()
# The holder of the leases a process takes for the runs it writes without holding them.
PROCESS_HOLDER = f"{socket.gethostname()}:{os.getpid()}"


class LeasedLog:
    """A run's log held by one writer for its lifetime on a store with leases (note 150 §3):
    the lease `run:<run>` is taken when it opens, renewed while it holds, and released when it
    closes. A run another writer holds is refused, as the file's lock refuses it."""

    def __init__(
        self,
        store: EventStore,
        leases: Leases,
        run: str,
        *,
        holder: str | None = None,
        seconds: float = LEASE_SECONDS,
    ) -> None:
        self.run = run
        self._store = store
        self._leases = leases
        self._name = f"{RUN_LEASE}{run}"
        self._holder = holder or f"{PROCESS_HOLDER}:{uuid.uuid4().hex[:12]}"
        if not leases.take(self._name, self._holder, seconds):
            raise StoreError(f"{run} is held by another writer")
        try:
            store.verify()
            self.log: Log = store.read()
        except BaseException:
            leases.release(self._name, self._holder)
            raise
        self._open = True
        _keeper.keep(leases, self._name, self._holder)

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        added = self._store.append(payload, actor, at)
        self.log = (*self.log, added) if added.seq == len(self.log) else self._store.read()
        return added

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        added = self._store.append_due(due, actor, at)
        if added:
            self.log = self._store.read()
        return added

    def read(self, after: int | None = None) -> Log:
        return self.log if after is None else tuple(e for e in self.log if e.seq > after)

    def head(self) -> tuple[int, str]:
        return self._store.head()

    def verify(self) -> None:
        self._store.verify()

    def stop_renewing(self) -> None:
        """Stop renewing the lease without releasing it: what a writer that died leaves."""
        _keeper.drop(self._leases, self._name, self._holder)

    def close(self) -> None:
        if self._open:
            self._open = False
            _keeper.drop(self._leases, self._name, self._holder)
            self._leases.release(self._name, self._holder)

    def __enter__(self) -> "LeasedLog":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def held_log(stores: Stores, run: str) -> Held:
    """The run's log held by this writer for its lifetime: the file's lock on the file store,
    the run's lease elsewhere. Raises `StoreError` when another writer holds it."""
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        return HeldLog(data_dir / run / "events.jsonl", run)
    if stores.leases is None:
        raise StoreError(f"{run}: this store keeps no leases, so no writer can hold a run")
    return LeasedLog(stores.runs.create(run), stores.leases, run)


def mark_running(stores: Stores, run: str) -> None:
    """Mark this process as a writer of the run (note 128 §2): the writer file on the file
    store; elsewhere the process's lease of the run, renewed while the process lives. A run
    another writer holds already reads as running, and is left to it."""
    data_dir = data_dir_of(stores)
    if data_dir is not None:
        mark_writer(data_dir / run)
        return
    leases = stores.leases
    if leases is None:
        return
    name = f"{RUN_LEASE}{run}"
    if _keeper.kept(leases, name, PROCESS_HOLDER):
        return
    if leases.take(name, PROCESS_HOLDER, LEASE_SECONDS):
        _keeper.keep(leases, name, PROCESS_HOLDER)


def _locked(events: Path) -> bool:
    """Whether a writer holds the log file's lock: tried without waiting, let go at once."""
    if not events.is_file():
        return False
    with events.open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle, fcntl.LOCK_UN)
    return False


def log_held(stores: Stores, run: str) -> bool:
    """Whether a writer holds the run's log for its lifetime (a working day, note 031;
    B083.6): on the file store its lock. Elsewhere a held log's lease is the same `run:<run>`
    that marks any running writer (note 150 §3), so it says nothing of a lifetime holder and
    none is reported: an answer is chained to the log's head between the holder's appends."""
    data_dir = data_dir_of(stores)
    return data_dir is not None and _locked(data_dir / run / "events.jsonl")
