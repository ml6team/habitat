"""The run's event log as a JSONL file, and its trajectory archives (design note 016).

`EventStore` is the port; `JsonlEventStore` is Phase 1's adapter. Appends take an
exclusive lock on the file and re-check the chain, so two writers cannot interleave; an
append of what a fold of the log says is due folds the log it read under that lock (note
085). Archives are canonical JSON files named by the digest of their content.

Reads take no lock, so every reader of a log goes through `load_log`, which keeps the lines
before the last newline (B069.16, note 094).
"""

import fcntl
import json
import os
import threading
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol, cast

from habitat_core.episodes import EpisodeArchive, archive_digest, archive_json
from habitat_core.events import GENESIS, Actor, Envelope, Log, Payload, append, envelope_json
from habitat_core.jsonl import Loaded, Rejected, load
from habitat_core.record import RunFacts, followed
from pydantic import ValidationError


class EventStore(Protocol):
    def read(self) -> Log: ...
    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope: ...


# What a fold of the log says to append next (`habitat_core.people.due_requests`, note 085).
Due = Callable[[Log], Sequence[Payload]]


class StoreError(Exception):
    pass


def complete_lines(text: str) -> str:
    """The text up to its last newline: every writer appends whole lines, so anything after
    it is an append in progress."""
    return text[: text.rfind("\n") + 1]


def load_log(path: Path) -> Loaded | Rejected:
    """A log file's complete lines, loaded with the log's checks (B069.16, note 094): the one
    way control reads a run's log. A complete line that does not parse is refused."""
    return load(complete_lines(path.read_text(encoding="utf-8")))


class JsonlEventStore:
    def __init__(self, path: Path, run: str) -> None:
        self.path = path
        self.run = run

    def read(self, after: int | None = None) -> Log:
        """The complete lines: reads take no lock, so a last line still being appended waits
        for the next read (B069.16). With `after`, the envelopes after that sequence number
        (the port's read, note 150 §7; a file is read whole either way)."""
        if not self.path.exists():
            return ()
        loaded = load_log(self.path)
        if isinstance(loaded, Rejected):
            raise StoreError(f"{self.path}: {loaded.problems[0].render()}")
        return _after(loaded.log, after)

    def head(self) -> tuple[int, str]:
        return _head(self.read())

    def verify(self) -> None:
        """The log's checks over the whole file; `read` applies them and raises on a break."""
        self.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        return self.append_due(lambda _: (payload,), actor, at)[0]

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        """Append what `due` makes of the log as read under the file's exclusive lock, in one
        write before the lock is let go: two writers folding the same log take turns, and
        the second sees what the first appended (note 085)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.seek(0)
            text = handle.read()
            loaded = load(text) if text else None
            if isinstance(loaded, Rejected):
                raise StoreError(f"{self.path}: {loaded.problems[0].render()}")
            log = loaded.log if loaded is not None else ()
            payloads = tuple(due(log))
            if not payloads:
                return ()
            extended = log
            for payload in payloads:
                extended = append(extended, run=self.run, at=at, actor=actor, payload=payload)
            added = extended[len(log) :]
            lines = "".join(envelope_json(e) + "\n" for e in added)
            checked = load(text + lines)
            if isinstance(checked, Rejected):
                raise StoreError(checked.problems[0].render())
            handle.write(lines)
            handle.flush()
            return added


def _after(log: Log, after: int | None) -> Log:
    return log if after is None else tuple(e for e in log if e.seq > after)


def _head(log: Log) -> tuple[int, str]:
    return (log[-1].seq, log[-1].hash) if log else (-1, GENESIS)


def _name(digest: str) -> str:
    hex_digest = digest.removeprefix("sha256:")
    if len(hex_digest) != 64 or any(c not in "0123456789abcdef" for c in hex_digest):
        raise StoreError(f"not an archive digest: {digest!r}")
    return f"{hex_digest}.json"


class TrajectoryStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def write(self, archive: EpisodeArchive) -> str:
        digest = archive_digest(archive)
        self.directory.mkdir(parents=True, exist_ok=True)
        (self.directory / _name(digest)).write_text(archive_json(archive), encoding="utf-8")
        return digest

    def read(self, digest: str) -> EpisodeArchive | None:
        """The archive, or None when absent. Content that does not match its name is refused."""
        path = self.directory / _name(digest)
        if not path.is_file():
            return None
        try:
            archive = EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8"))
        except ValidationError as error:
            raise StoreError(f"{path.name}: not an archive") from error
        if archive_digest(archive) != digest:
            raise StoreError(f"{path.name}: content does not match its name")
        return archive


class HeldLog:
    """A run's log held by one writer for its lifetime (design notes 031 and 034).

    It takes the file's exclusive lock when opened and keeps it until closed, so no other
    writer can interleave; appends extend the chain in memory and write each line at once.
    The whole log is checked when it is opened and again when it is closed.
    """

    def __init__(self, path: Path, run: str) -> None:
        self.path = path
        self.run = run
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(self._handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            self._handle.close()
            raise StoreError(f"{self.path} is held by another writer") from error
        self._handle.seek(0)
        text = self._handle.read()
        loaded = load(text) if text else None
        if isinstance(loaded, Rejected):
            self.close()
            raise StoreError(f"{self.path}: {loaded.problems[0].render()}")
        self.log: Log = loaded.log if loaded is not None else ()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> Envelope:
        self.log = append(self.log, run=self.run, at=at, actor=actor, payload=payload)
        self._handle.write(envelope_json(self.log[-1]) + "\n")
        self._handle.flush()
        return self.log[-1]

    def append_due(self, due: Due, actor: Actor, at: datetime) -> tuple[Envelope, ...]:
        """As `JsonlEventStore.append_due`; the log is held for this writer's lifetime."""
        return tuple(self.append(payload, actor, at) for payload in due(self.log))

    def read(self, after: int | None = None) -> Log:
        return _after(self.log, after)

    def head(self) -> tuple[int, str]:
        return _head(self.log)

    def verify(self) -> None:
        checked = load("".join(envelope_json(e) + "\n" for e in self.log)) if self.log else None
        if isinstance(checked, Rejected):
            raise StoreError(f"{self.path}: {checked.problems[0].render()}")

    def close(self) -> None:
        if not self._handle.closed:
            fcntl.flock(self._handle, fcntl.LOCK_UN)
            self._handle.close()

    def __enter__(self) -> "HeldLog":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


# Design note 119: `baselines` is the workspace's log of baseline versions and conditions.
NOT_RUNS = frozenset(
    {"scheduler", "dev", "artefacts", "matrices", "secrets", "sealed", "gw", "baselines"}
)


def run_dirs(data_dir: Path) -> tuple[Path, ...]:
    """Every run directory in the data volume: a directory with a log that is not one of
    `NOT_RUNS`, the one whose log changed last first (note 055)."""
    if not data_dir.is_dir():
        return ()
    found = [
        d
        for d in data_dir.iterdir()
        if d.is_dir() and d.name not in NOT_RUNS and (d / "events.jsonl").is_file()
    ]
    return tuple(sorted(found, key=lambda d: (d / "events.jsonl").stat().st_mtime, reverse=True))


def latest_run(data_dir: Path) -> Path | None:
    """The run directory whose log changed last."""
    return next(iter(run_dirs(data_dir)), None)


# Design note 128 §1: the run ids of experiments, learning included (`sim-` on the synthetic
# world).
EXPERIMENT_PREFIXES = ("exp-", "sim-")


# What a run's log holds, by its path, kept while the file's size and time are unchanged: the
# followed run is asked for on every request.
_HELD: dict[Path, tuple[tuple[int, int], bool, bool]] = {}


def _holds(run_dir: Path) -> tuple[bool, bool]:
    """Whether the run's log names an experiment and whether it holds an episode, read from
    its canonical lines without parsing them."""
    path = run_dir / "events.jsonl"
    try:
        status = path.stat()
    except OSError:
        return False, False
    stamp = (status.st_size, status.st_mtime_ns)
    held = _HELD.get(path)
    if held is None or held[0] != stamp:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            return False, False
        held = (
            stamp,
            '"type":"ExperimentStarted"' in text,
            '"type":"EpisodeStarted"' in text,
        )
        _HELD[path] = held
    return held[1], held[2]


def followed_run(data_dir: Path) -> Path | None:
    """The run the orchestrator's page follows. Design note 150 §6 (B150.37): while any run
    holds an episode, the running run that holds one, else the newest experiment run that
    holds one, else the newest run that holds one (`habitat_core.record.followed`): an empty
    run is never followed while another has an episode. While no run holds an episode, note
    128 §1's rule: the running run whose log changed last, of any kind; with none running,
    the experiment run whose log changed last; with no experiment run, the run whose log
    changed last."""
    runs = run_dirs(data_dir)
    facts: list[RunFacts] = []
    for run in runs:
        experiment, episodes = _holds(run)
        facts.append(
            RunFacts(
                run=run.name,
                running=run_running(run),
                experiment=experiment or run.name.startswith(EXPERIMENT_PREFIXES),
                episodes=episodes,
            )
        )
    if any(fact.episodes for fact in facts):
        name = followed(facts)
        return next((r for r in runs if r.name == name), None)
    live = next((r for r, fact in zip(runs, facts, strict=True) if fact.running), None)
    if live is not None:
        return live
    found = next((r for r in runs if r.name.startswith(EXPERIMENT_PREFIXES)), None)
    return found if found is not None else next(iter(runs), None)


# Design note 128 §2: the process writing a run, beside its log.
WRITER = "writer.json"


def mark_writer(run_dir: Path) -> None:
    """Mark this process as the run's writer; a no-op when it already is."""
    path = run_dir / WRITER
    pid = os.getpid()
    if _writer_pid(path) == pid:
        return
    run_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"pid": pid}), encoding="utf-8")


def run_running(run_dir: Path) -> bool:
    """Whether the run's writer is alive in this process's namespace (the control container,
    where experiments and the page both run). A writer that exited, or one that has exited and
    waits to be reaped, is not running; neither is a run without a writer file."""
    pid = _writer_pid(run_dir / WRITER)
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return True  # no /proc (macOS): the signal check is all there is
    return stat.rsplit(")", 1)[-1].split()[:1] != ["Z"]


def _writer_pid(path: Path) -> int | None:
    try:
        found: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = cast(dict[str, object], found).get("pid") if isinstance(found, dict) else None
    return pid if isinstance(pid, int) and pid > 0 else None


class FollowingTrajectories(TrajectoryStore):
    """The archives of whichever run the page follows, resolved on every read; with `others`,
    an archive of any run in the data volume by its digest, so a trace opened from another run's
    drill-down opens too (design note 135). Archives are content-addressed: a digest names one."""

    def __init__(
        self,
        run_dir: Callable[[], Path | None],
        others: Callable[[], Iterable[Path]] | None = None,
    ) -> None:
        self._run_dir = run_dir
        self._others = others
        super().__init__(Path("."))

    def read(self, digest: str) -> EpisodeArchive | None:
        run = self._run_dir()
        found = TrajectoryStore(run / "trajectories").read(digest) if run is not None else None
        if found is not None or self._others is None:
            return found
        for other in self._others():
            if other != run and (archive := TrajectoryStore(other / "trajectories").read(digest)):
                return archive
        return None


def latest_log(data_dir: Path) -> Log:
    """The log of the run that changed last, as its complete lines; none when there is no run
    or its log does not load."""
    run = latest_run(data_dir)
    if run is None:
        return ()
    loaded = load_log(run / "events.jsonl")
    return () if isinstance(loaded, Rejected) else loaded.log


class FollowedLog:
    """The followed run's log for the page (note 128 §1, §6), loaded again only when the run
    or its log's size or modification time changes; every request shares that load."""

    def __init__(self, run_dir: Callable[[], Path | None]) -> None:
        self._run_dir = run_dir
        self._lock = threading.Lock()
        self._stamp: tuple[str, int, int] | None = None
        self._log: Log = ()

    def __call__(self) -> Log:
        run = self._run_dir()
        if run is None:
            return ()
        path = run / "events.jsonl"
        try:
            status = path.stat()
        except OSError:
            return ()
        stamp = (str(run), status.st_size, status.st_mtime_ns)
        with self._lock:
            if stamp != self._stamp:
                loaded = load_log(path)
                self._log = () if isinstance(loaded, Rejected) else loaded.log
                self._stamp = stamp
            return self._log
