"""A run's meter in control (design note 103): the usage stream's reader, the run's copy of its
records, admission against every budget above the work, and the spend of a step's work units.

`habitat_core.meter` folds and reads; this module reads the stream's complete lines (note 094)
from where it stopped, keeps the run's own records and the stream's offsets under
`<run>/meter/`, and keeps the work control admitted and finished, so a reading never counts
low. Without a stream (any profile but `fast`, B103.3) the meter is partial: it reads the
episodes' archives and the learners' own counts, and failed episodes and interrupted
reflection are missing.
"""

import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from habitat_core.gate import MeteredUsage
from habitat_core.lab_types import SpendFamily, SpendPurpose, SpendTotal
from habitat_core.meter import (
    SETTLE_S,
    Admission,
    BudgetScope,
    Metered,
    MeterRow,
    Reading,
    ScopeName,
    UsageRecord,
    Work,
    admit,
    covered,
    fold,
    meter_tag,
    purpose_of,
    reading,
    record_price,
    role_family,
    tag_part,
    usage_records,
)
from habitat_core.workspace import PricesManifest
from pydantic import ValidationError

from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import run_at

USAGE_STORE_ENV: Final = "HABITAT_USAGE_STORE"
METER_DIR: Final = "meter"
RECORDS: Final = "records.jsonl"
OFFSETS: Final = "offsets.json"
# B103.3: a budgeted run on these profiles, the only ones that may reach the post, needs the
# usage stream; elsewhere a run without it reads the archives and says its meter is partial.
STREAM_PROFILES: Final = frozenset({"fast"})
MEASURE_WORK: Final = "measure"
POLL_S: Final = 1.0
DIGITS: Final = 6
# The meter's role families as the lab's spend families: the agent's and the customer's calls
# are the episodes'; a role of no family counts with the episodes.
FAMILIES: Final[Mapping[str, SpendFamily]] = {
    "agent": "episodes",
    "customer": "episodes",
    "other": "episodes",
    "reflection": "learners",
    "designer": "designer",
    "judges": "judges",
    "people": "people",
}


def _now() -> datetime:
    return datetime.now(UTC)


def episode_tag(account: str, work: str, episode: str | None = None) -> str:
    """The meter tag of a call made for `episode` of `work`, paid by `account` (note 103 §1)."""
    return meter_tag(tag_part(account), tag_part(work), tag_part(episode) if episode else None)


# --- The usage stream ---------------------------------------------------------------------


@dataclass
class StreamReader:
    """The usage stream the collector writes, and the backups its rotation keeps beside it.

    Only complete lines are read (note 094); where each file was read to is kept by the file's
    identity, so a file renamed by rotation is read on from where it was, and a new file from
    its start. A line read twice is harmless: the fold counts a span once."""

    path: Path
    offsets: dict[str, int] = field(default_factory=dict[str, int])

    def files(self) -> list[Path]:
        folder, stem, suffix = self.path.parent, self.path.stem, self.path.suffix
        if not folder.is_dir():
            return []
        found = [p for p in folder.glob(f"{stem}*{suffix}") if p.is_file()]
        return sorted(found, key=lambda p: (p != self.path, p.stat().st_mtime), reverse=True)

    def read(self) -> tuple[UsageRecord, ...]:
        found: list[UsageRecord] = []
        for file in self.files():
            info = file.stat()
            key = f"{info.st_dev}:{info.st_ino}"
            start = self.offsets.get(key, 0)
            if info.st_size < start:
                start = 0
            with file.open("rb") as handle:
                handle.seek(start)
                chunk = handle.read()
            end = chunk.rfind(b"\n")
            if end < 0:
                continue
            for line in chunk[: end + 1].splitlines():
                found.extend(_records(line))
            self.offsets[key] = start + end + 1
        return tuple(found)


def _records(line: bytes) -> tuple[UsageRecord, ...]:
    try:
        document: object = json.loads(line)
    except ValueError:
        return ()
    if not isinstance(document, dict):
        return ()
    try:
        return usage_records(document)  # type: ignore[arg-type]
    except ValidationError:
        return ()


def stream_path(environ: Mapping[str, str]) -> Path | None:
    """The usage stream control reads (`HABITAT_USAGE_STORE`), when the stack mounts one."""
    found = environ.get(USAGE_STORE_ENV, "").strip()
    return Path(found) if found else None


def stream_refusal(profile: str, path: Path | None) -> str | None:
    """B103.3: why a budgeted run on `profile` may not start without the stream, or none."""
    if profile not in STREAM_PROFILES or (path is not None and path.parent.is_dir()):
        return None
    where = str(path) if path is not None else f"{USAGE_STORE_ENV} (unset)"
    return (
        f"a budgeted run on the {profile!r} profile needs the gateway's usage stream, and "
        f"{where} is not mounted: start the stack with the collector's usage-store volume "
        "(design note 103)"
    )


def run_born(run_dir: Path) -> datetime | None:
    """When the run at `run_dir` began: its log's first event (B103.11, amended 25 Oct 2026);
    none before its first event is written. `run_dir` is the run's address, its log the
    store's (design note 150 §8); the meter's own records stay files."""
    stores, run = run_at(run_dir)
    found = stores.runs.log(run)
    if found is None:
        return None
    try:
        log = found.read()
    except StoreError:
        return None
    return log[0].at if log else None


# --- What a step's spend is made of -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Units:
    """A step's work units (note 103 §8): its rounds and searches by name, and its panel's
    episodes by their names' prefix, every attempt included."""

    works: tuple[str, ...] = ()
    prefixes: tuple[str, ...] = ()
    everything: bool = False

    def holds(self, work: str, episode: str | None) -> bool:
        if self.everything or work in self.works:
            return True
        return episode is not None and any(episode.startswith(p) for p in self.prefixes)


EVERYTHING: Final = Units(everything=True)


@dataclass(frozen=True, slots=True)
class Cap:
    """A budget above the run's work: the run's own, or its experiment's, whose other runs
    spent `others` (note 103 §8)."""

    name: ScopeName
    cap: float
    headroom: float = 0.0
    reserve: float = 0.0
    others: float = 0.0


def spend_of(
    rows: Iterable[MeterRow], floors: Mapping[SpendFamily, float] | None = None
) -> SpendTotal:
    """Rows as the lab's spend: dollars, tokens, unpriced tokens, by family and by purpose;
    `floors` adds what the records do not hold yet (an archive's or a learner's count)."""
    families: dict[SpendFamily, float] = {}
    purposes: dict[SpendPurpose, float] = {}
    usd = 0.0
    tokens = unpriced = 0
    for row in rows:
        priced = row.totals.usd or 0.0
        usd += priced
        tokens += row.totals.uncached_input + row.totals.cached_input + row.totals.output
        unpriced += row.totals.unpriced_tokens
        family = "measurement" if row.work == MEASURE_WORK else FAMILIES[role_family(row.role)]
        families[family] = families.get(family, 0.0) + priced
        purpose = purpose_of(row.work)
        purposes[purpose] = purposes.get(purpose, 0.0) + priced
    for family, extra in (floors or {}).items():
        if extra <= 0:
            continue
        usd += extra
        families[family] = families.get(family, 0.0) + extra
        purpose: SpendPurpose = "discovery" if family in ("learners", "designer") else "evaluation"
        purposes[purpose] = purposes.get(purpose, 0.0) + extra
    return SpendTotal(
        usd=round(usd, DIGITS),
        tokens=tokens,
        unpriced_tokens=unpriced,
        by_family={f: round(v, DIGITS) for f, v in sorted(families.items()) if v > 0},
        by_purpose={p: round(v, DIGITS) for p, v in sorted(purposes.items()) if v > 0},
    )


# --- The run's meter ----------------------------------------------------------------------


@dataclass
class RunMeter:
    """One account's meter: the records of its calls (and the untagged calls during it), the
    work control admitted and finished, and the budgets above it.

    `estimate_usd` is an episode's estimate the runner keeps current; `caps` the budgets
    admission checks; `stopped` tells of a spent gateway budget the stream cannot (a simulated
    person's attempt, note 103 §6). `born` is when the account's run began: a run archived and
    started again keeps its name, so the stream holds the earlier run's calls under the same
    account, and only calls from `born` on are this run's (B103.11, amended 25 Oct 2026)."""

    account: str
    folder: Path
    stream: StreamReader | None
    prices: PricesManifest | None
    since: datetime = field(default_factory=_now)
    born: datetime | None = None
    now: Callable[[], datetime] = _now
    sleep: Callable[[float], None] = time.sleep
    settle: float = SETTLE_S
    caps: tuple[Cap, ...] = ()
    estimate_usd: float = 0.0
    stopped: Callable[[], str | None] = lambda: None
    _records: list[UsageRecord] = field(default_factory=list[UsageRecord])
    _works: dict[str, Work] = field(default_factory=dict[str, Work])
    _measured: tuple[MeteredUsage, ...] = ()
    # Whose own count each work unit's floor is: a learner's reflection or the designer's.
    _counted: dict[str, SpendFamily] = field(default_factory=dict[str, SpendFamily])
    _lock: threading.RLock = field(default_factory=threading.RLock)

    @classmethod
    def open(
        cls,
        run_dir: Path,
        account: str,
        stream: Path | None,
        prices: PricesManifest | None,
        **options: object,
    ) -> "RunMeter":
        """The run's meter, with the copy of its records and the stream's offsets a previous
        attempt kept, so a resumed run does not re-read the whole stream."""
        folder = run_dir / METER_DIR
        offsets: dict[str, int] = {}
        records: list[UsageRecord] = []
        if (folder / OFFSETS).is_file():
            offsets = {
                str(k): int(v) for k, v in json.loads((folder / OFFSETS).read_text()).items()
            }
        if (folder / RECORDS).is_file():
            for line in (folder / RECORDS).read_text(encoding="utf-8").splitlines():
                try:
                    records.append(UsageRecord.model_validate_json(line))
                except ValidationError:
                    continue  # a line cut by a crash; the stream still holds it
        reader = StreamReader(stream, offsets) if stream is not None else None
        found = cls(account=account, folder=folder, stream=reader, prices=prices, **options)  # type: ignore[arg-type]
        found._records = records
        return found

    @property
    def partial(self) -> bool:
        return self.stream is None

    def tag(self, work: str, episode: str | None = None) -> str:
        return episode_tag(self.account, work, episode)

    # --- Reading ----------------------------------------------------------------------

    def _mine(self, record: UsageRecord) -> bool:
        """The account's records since its run began, and the untagged calls made since the
        run (re)started."""
        when = record.end or record.start
        if record.tag is not None:
            if record.tag.account != tag_part(self.account):
                return False
            return self.born is None or when is None or when >= self.born
        return when is None or when >= self.since

    def refresh(self) -> None:
        if self.stream is None:
            return
        with self._lock:
            fresh = [r for r in self.stream.read() if self._mine(r)]
            self.folder.mkdir(parents=True, exist_ok=True)
            if fresh:
                with (self.folder / RECORDS).open("a", encoding="utf-8") as handle:
                    for record in fresh:
                        handle.write(record.model_dump_json() + "\n")
                self._records.extend(fresh)
            (self.folder / OFFSETS).write_text(json.dumps(self.stream.offsets), encoding="utf-8")

    def metered(self) -> Metered:
        self.refresh()
        with self._lock:
            return fold(self._records, self.prices)

    def metered_at(self, prices: PricesManifest | None) -> Metered:
        """The same records folded at another price table than the meter's: an episode's own
        cost, when the meter's is a cost axis's (design note 145, B145.1)."""
        self.refresh()
        with self._lock:
            return fold(self._records, prices)

    def read(self) -> Reading:
        found = self.metered()
        with self._lock:
            works = tuple(self._works.values())
        found_reading = reading(found, works, now=self.now(), settle=self.settle)
        # Without a stream no record ever covers an archive: the archive is the reading.
        return (
            found_reading.model_copy(update={"incomplete": ()}) if self.partial else found_reading
        )

    # --- Admission ----------------------------------------------------------------------

    def scopes(self, spent: float) -> tuple[BudgetScope, ...]:
        return tuple(
            BudgetScope(
                name=c.name,
                cap=c.cap,
                spent=round(spent + c.others, 9),
                headroom=c.headroom,
                reserve=c.reserve,
            )
            for c in self.caps
        )

    def admit(
        self, work: str, episode: str | None = None, estimate: float | None = None
    ) -> Admission:
        """B103.4: whether work estimated at `estimate` (an episode's, by default) may start;
        an admitted episode counts at least its estimate until it ends."""
        stop = self.stopped()
        if stop is not None:
            return Admission(admitted=False, cause="gateway_budget", text=stop)
        with self._lock:
            cost = self.estimate_usd if estimate is None else estimate
            read = self.read()
            found = admit(read, cost, self.scopes(read.total_usd))
            if found.admitted and episode is not None:
                self._works[episode] = Work(
                    account=self.account, work=work, episode=episode, state="running",
                    estimate_usd=cost,
                )  # fmt: skip
            return found

    def admit_call(self, work: str, estimate: float, learner_usd: float) -> Admission:
        """A reflection or design call (note 103 §5): the learner's own count of the round's
        calls covers the stream's lag, then the call is admitted like any work."""
        self.learner(work, learner_usd)
        return self.admit(work, None, estimate)

    def learner(self, work: str, usd: float, family: SpendFamily = "learners") -> None:
        """A learner's (or the designer's) own count of its calls in `work` so far: the floor
        of their spend while the stream catches up (§4)."""
        key = f"work:{work}"
        with self._lock:
            self._counted[work] = family
            known = self._works.get(key)
            mine = max(usd, known.learner_usd or 0.0) if known is not None else usd
            self._works[key] = Work(
                account=self.account, work=work, state="running", learner_usd=round(mine, 9)
            )

    def finished(
        self, work: str, episode: str, archive_usd: float | None, calls: Mapping[str, int]
    ) -> None:
        """An episode that finished, with its archive's priced usage and calls per family:
        the witness the records must reach (B103.6), and a partial meter's only reading."""
        with self._lock:
            self._works[episode] = Work(
                account=self.account, work=work, episode=episode, state="finished",
                ended=self.now(), archive_usd=archive_usd, archive_calls=dict(calls),
            )  # fmt: skip

    def failed(self, work: str, episode: str) -> None:
        """An episode that ended without an archive: its estimate until the settle time, then
        its records (B103.8)."""
        with self._lock:
            known = self._works.get(episode)
            self._works[episode] = Work(
                account=self.account, work=work, episode=episode, state="failed",
                ended=self.now(),
                estimate_usd=known.estimate_usd if known is not None else self.estimate_usd,
            )  # fmt: skip

    # --- Spend --------------------------------------------------------------------------

    def settled(self, units: Units) -> None:
        """Waits until the records cover every finished episode of `units` and the settle time
        has passed since each failed one ended, or until the settle time has passed since the
        last finished one that is still not covered (B103.6 then reads it as incomplete)."""
        if self.partial:
            return
        while True:
            found = self.metered()
            with self._lock:
                ended = [
                    w
                    for w in self._works.values()
                    if w.episode is not None
                    and w.state != "running"
                    and w.ended is not None
                    and units.holds(w.work, w.episode)
                ]
            now = self.now()
            waiting = [
                w
                for w in ended
                if (w.state == "failed" or not self._covered(found, w))
                and w.ended is not None
                and (now - w.ended).total_seconds() < self.settle
            ]
            if not waiting:
                return
            self.sleep(POLL_S)

    @staticmethod
    def _covered(found: Metered, work: Work) -> bool:
        return covered(
            found.answered_by_family(work.account, work.episode or ""), work.archive_calls
        )

    def spend(self, units: Units) -> SpendTotal:
        """B103.11: the meter's spend of `units`, by role family and by purpose, never less
        than an uncovered archive or a learner's own count of its round's reflection."""
        self.settled(units)
        found = self.metered()
        mine = tag_part(self.account)
        rows = [r for r in found.rows if r.account == mine and units.holds(r.work, r.episode)]
        floors: dict[SpendFamily, float] = {}
        with self._lock:
            works = [w for w in self._works.values() if units.holds(w.work, w.episode)]
        for item in works:
            if item.episode is None:
                family = self._counted.get(item.work, "learners")
                recorded = sum(
                    r.totals.usd or 0.0
                    for r in rows
                    if r.work == item.work
                    and r.episode is None
                    and FAMILIES[role_family(r.role)] == family
                )
                gap = (item.learner_usd or 0.0) - recorded
                floors[family] = floors.get(family, 0.0) + max(gap, 0.0)
            elif item.state == "finished" and not self._covered(found, item):
                recorded = sum(r.totals.usd or 0.0 for r in rows if r.episode == item.episode)
                gap = (item.archive_usd or 0.0) - recorded
                floors["episodes"] = floors.get("episodes", 0.0) + max(gap, 0.0)
        return spend_of(rows, floors)

    def total(self) -> SpendTotal:
        """B103.11: the account's spend on the stream; the sealed measurement's aggregate is
        the measurement's own record."""
        return self.spend(EVERYTHING)

    def so_far(self) -> SpendTotal:
        """What the reading holds now, never less than what may still arrive (B103.10): the
        spend admission and the runner's estimates decide on."""
        read = self.read()
        found = self.metered()
        mine = tag_part(self.account)
        tokens = sum(
            r.totals.uncached_input + r.totals.cached_input + r.totals.output
            for r in found.rows
            if r.account == mine
        )
        return SpendTotal(usd=round(read.total_usd, DIGITS), tokens=tokens)

    def refused_unattributed(self) -> int:
        return self.metered().unattributed.refused

    # --- The sealed measurement (note 103 §7) ---------------------------------------------

    def measured(self, usage: Sequence[MeteredUsage]) -> SpendTotal:
        """The grader's aggregate of the measurement's sealed calls, priced by model."""
        with self._lock:
            self._measured = tuple(usage)
        return self.measurement()

    def measurement(self) -> SpendTotal:
        usd = 0.0
        tokens = unpriced = 0
        for line in self._measured:
            cached = min(line.cached_input_tokens, line.input_tokens)
            uncached = line.input_tokens - cached
            price = record_price(self.prices, line.model, uncached, cached, line.output_tokens)
            count = line.input_tokens + line.output_tokens
            tokens += count
            if price is None:
                unpriced += count
            usd += price or 0.0
        if not self._measured:
            return SpendTotal()
        usd = round(usd, DIGITS)
        return SpendTotal(
            usd=usd,
            tokens=tokens,
            unpriced_tokens=unpriced,
            by_family={"measurement": usd} if usd > 0 else {},
            by_purpose={"measurement": usd} if usd > 0 else {},
        )
