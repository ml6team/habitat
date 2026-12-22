"""Step definitions for features/store_ports.feature (design note 150 §7): one contract for
every adapter of the record's ports.

A test module names its adapters by defining the fixture `adapters` (an `Adapters`) and
importing these steps: `test_store_ports_feature.py` runs them on the in-memory and the file
adapters, and the Postgres suite on the Postgres ones. A scenario that needs something an
adapter does not have (the file store keeps no trace record and no leases) is skipped for it.
"""

import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from habitat_core.artefacts import artifact_id
from habitat_core.episodes import EpisodeArchive, archive_digest
from habitat_core.events import (
    Actor,
    ClockAdvanced,
    Envelope,
    EpisodeStarted,
    Log,
    TaskQueued,
    append,
)
from habitat_core.jsonl import Loaded, load
from habitat_core.trace_record import Span, call_of, derive, ordered, spans_of
from pytest_bdd import given, parsers, then, when

from habitat_control.ports import EventStore, Leases, Stores
from habitat_control.shell.store import StoreError

RECORD = Path(__file__).parent / "fixtures" / "record"
T0 = datetime(2026, 11, 20, 1, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="engine")
BASELINE = "baseline-commerce-demo-v1"
LOOP = "exp-layers-commerce-workstation-layers-s0"
EPISODE_RUN = "exp-layers-commerce-workstation-layers-s2"
EPISODE = "processes-after-3-0-shopping_trip-117d05-1"
SESSION = "b67d38d1588d413cb0c337ec46681a4d"


@dataclass
class Adapters:
    """One store's adapters and what a test may do to it from outside.

    `create` makes (or opens) a run's log; `extend` adds envelopes made elsewhere, as an
    import does, and raises `StoreError` when they are not chained to the head; `tamper`
    changes the payload of one stored envelope outside the store; `advance` moves the leases'
    clock. None where the adapter has no such thing.
    """

    name: str
    stores: Stores
    create: Callable[[str], EventStore]
    extend: Callable[[str, Sequence[Envelope]], None] | None = None
    tamper: Callable[[str, int], None] | None = None
    leases: Leases | None = None
    advance: Callable[[float], None] | None = None
    traces: bool = True


@dataclass
class Ctx:
    run: str = "run-a"
    log: EventStore | None = None
    head: tuple[int, str] = (-1, "")
    error: Exception | None = None
    read: Log = ()
    written: int = 0
    refused: tuple[Span, ...] = ()
    spans: list[Span] = field(default_factory=list[Span])
    archive: EpisodeArchive | None = None
    digest: str = ""
    ids: list[str] = field(default_factory=list[str])
    taken: dict[str, bool] = field(default_factory=dict[str, bool])


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def recorded_log(name: str) -> Log:
    loaded = load((RECORD / name).read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded)
    return loaded.log


def recorded_spans() -> list[Span]:
    lines = (RECORD / "episode-spans.jsonl").read_text(encoding="utf-8").splitlines()
    return [span for line in lines for span in spans_of(json.loads(line))]


def recorded_archive() -> EpisodeArchive:
    return EpisodeArchive.model_validate_json((RECORD / "archive.json").read_text("utf-8"))


def queued_start() -> tuple[TaskQueued, EpisodeStarted]:
    """A recorded episode's start and the queued task before it, which a log's checks ask for."""
    log = recorded_log("loop-1.events.jsonl")
    start = next(e.payload for e in log if isinstance(e.payload, EpisodeStarted))
    queued = next(
        e.payload
        for e in log
        if isinstance(e.payload, TaskQueued)
        and (e.payload.department, e.payload.task_id) == (start.department, start.task_id)
    )
    return queued, start


def _tick(minute: int) -> ClockAdvanced:
    return ClockAdvanced(minute=minute)


def _fill(store: EventStore, count: int, start: int | None = None) -> None:
    """Append `count` events: a run's first is its `RunStarted` (a log's own checks ask for
    it), the others clock ticks numbered by their place, or from `start`."""
    seq = store.head()[0] + 1
    for n in range(count):
        if seq + n == 0 and start is None:
            first = recorded_log("baseline.events.jsonl")[0]
            store.append(first.payload, SYSTEM, T0)
        else:
            minute = seq + n if start is None else start + n
            store.append(_tick(minute), SYSTEM, T0 + timedelta(minutes=seq + n))


def _store(ctx: Ctx) -> EventStore:
    assert ctx.log is not None
    return ctx.log


def _chained(log: Log) -> bool:
    return all(e.seq == n and (n == 0 or e.prev == log[n - 1].hash) for n, e in enumerate(log))


# The event log


@given("an empty run")
def _empty(ctx: Ctx, adapters: Adapters) -> None:
    ctx.log = adapters.create(ctx.run)


@given(parsers.parse("a run with {count:d} events"))
def _run_with(ctx: Ctx, adapters: Adapters, count: int) -> None:
    ctx.log = adapters.create(ctx.run)
    _fill(ctx.log, count)
    ctx.head = ctx.log.head()


@when("envelopes chained to an older head are added to it")
def _stale(ctx: Ctx, adapters: Adapters) -> None:
    if adapters.extend is None:
        pytest.skip(f"the {adapters.name} adapter takes no envelopes made elsewhere")
    older = _store(ctx).read()[:2]
    made = append(older, run=ctx.run, at=T0, actor=SYSTEM, payload=_tick(99))
    try:
        adapters.extend(ctx.run, made[2:])
    except StoreError as error:
        ctx.error = error


@then("the store refuses them")
def _refused(ctx: Ctx) -> None:
    assert ctx.error is not None


@then(parsers.parse("the run still has {count:d} events and the same head"))
def _unchanged(ctx: Ctx, count: int) -> None:
    assert len(_store(ctx).read()) == count
    assert _store(ctx).head() == ctx.head


@when("its second event is changed outside the store")
def _tampered(ctx: Ctx, adapters: Adapters) -> None:
    if adapters.tamper is None:
        pytest.skip(f"the {adapters.name} adapter cannot be changed from outside in a test")
    adapters.tamper(ctx.run, 1)


@then("verifying the run names the break")
def _break_named(ctx: Ctx, adapters: Adapters) -> None:
    found = adapters.stores.runs.log(ctx.run)
    assert found is not None
    with pytest.raises(StoreError) as raised:
        found.verify()
    assert str(raised.value)


@then("asking for the log of a name that is no run gives none")
def _no_run(adapters: Adapters) -> None:
    assert adapters.stores.runs.log("no-such-run") is None
    assert "no-such-run" not in adapters.stores.runs.names()


@when(parsers.parse("{count:d} events are appended one after the other"))
def _appended(ctx: Ctx, count: int) -> None:
    _fill(_store(ctx), count)


@then(
    parsers.parse(
        "the log holds {count:d} envelopes with seq 0 to {last:d}, each chained to the one before"
    )
)
def _holds(ctx: Ctx, count: int, last: int) -> None:
    log = _store(ctx).read()
    assert len(log) == count
    assert log[-1].seq == last
    assert _chained(log)
    assert all(e.run == ctx.run for e in log)


@then("the head is the last envelope's seq and hash")
def _head(ctx: Ctx) -> None:
    last = _store(ctx).read()[-1]
    assert _store(ctx).head() == (last.seq, last.hash)


@then("verifying the run finds nothing")
def _verifies(ctx: Ctx) -> None:
    _store(ctx).verify()


def _together(count: int, work: Callable[[int], None]) -> None:
    errors: list[Exception] = []

    def guarded(n: int) -> None:
        try:
            work(n)
        except Exception as error:
            errors.append(error)

    threads = [threading.Thread(target=guarded, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors, errors


@when(parsers.parse("{writers:d} writers each append {count:d} events at once"))
def _at_once(ctx: Ctx, adapters: Adapters, writers: int, count: int) -> None:
    def work(writer: int) -> None:
        _fill(adapters.create(ctx.run), count, start=writer * 1000)

    _together(writers, work)


@when(
    parsers.parse(
        "{writers:d} writers at once append an event only if the log has {count:d} events"
    )
)
def _due(ctx: Ctx, adapters: Adapters, writers: int, count: int) -> None:
    def work(_: int) -> None:
        adapters.create(ctx.run).append_due(
            lambda log: (_tick(500),) if len(log) == count else (), SYSTEM, T0
        )

    _together(writers, work)


@then(parsers.parse("the run has {count:d} events"))
def _has(ctx: Ctx, count: int) -> None:
    log = _store(ctx).read()
    assert len(log) == count
    assert _chained(log)


@when(parsers.parse("the events after seq {after:d} are read"))
def _after(ctx: Ctx, after: int) -> None:
    ctx.read = _store(ctx).read(after=after)


@then(parsers.parse("the envelopes have seq {first:d} and {second:d}"))
def _seqs(ctx: Ctx, first: int, second: int) -> None:
    assert [e.seq for e in ctx.read] == [first, second]
    assert ctx.read == _store(ctx).read()[first:]


# Runs


@given("two runs that each started an episode with the same id")
def _two_runs(adapters: Adapters) -> None:
    queued, start = queued_start()
    for minute, run in enumerate(("run-old", "run-new")):
        store = adapters.create(run)
        _fill(store, 1)
        store.append(queued, SYSTEM, T0 + timedelta(minutes=minute))
        store.append(start, SYSTEM, T0 + timedelta(minutes=minute + 1))


@when("each run's log is read")
def _read_each() -> None:
    """Read in the assertions."""


@then("each holds only its own envelopes")
def _own(adapters: Adapters) -> None:
    for run in ("run-old", "run-new"):
        found = adapters.stores.runs.log(run)
        assert found is not None
        log = found.read()
        assert len(log) == 3
        assert {e.run for e in log} == {run}


@then("the runs are listed, the one that changed last first")
def _newest_first(adapters: Adapters) -> None:
    assert adapters.stores.runs.names() == ("run-new", "run-old")


@given("the recorded logs of a baseline condition and a learning loop in the store")
def _recorded_runs(adapters: Adapters) -> None:
    for name in ("baseline.events.jsonl", "loop-1.events.jsonl"):
        log = recorded_log(name)
        store = adapters.create(log[0].run)
        if adapters.extend is not None:
            adapters.extend(log[0].run, log)
        else:
            for envelope in log:
                store.append(envelope.payload, envelope.actor, envelope.at)
        assert store.read() == log


@then("the followed run is the learning loop's")
def _followed(adapters: Adapters) -> None:
    assert adapters.stores.runs.followed() == LOOP
    assert not adapters.stores.runs.running(LOOP)


@then("the experiment's runs are the baseline condition and loop 1")
def _experiment_runs(adapters: Adapters) -> None:
    rows = adapters.stores.runs.experiments()
    assert [(r.run, r.part, r.position) for r in rows] == [
        (BASELINE, "baseline", 0),
        (LOOP, "loop", 1),
    ]
    assert len({r.experiment for r in rows}) == 1


# Archives and artefacts


@given("an archive written to the store")
def _archive(ctx: Ctx, adapters: Adapters) -> None:
    ctx.archive = recorded_archive()
    ctx.digest = adapters.stores.archives.write(ctx.archive)


@when("it is read by its digest")
def _read_archive() -> None:
    """Read in the assertions."""


@then("the archive read equals the one written and its digest recomputed equals the key")
def _archive_equal(ctx: Ctx, adapters: Adapters) -> None:
    assert ctx.archive is not None
    found = adapters.stores.archives.read(ctx.digest)
    assert found == ctx.archive
    assert found is not None
    assert archive_digest(found) == ctx.digest
    assert adapters.stores.archives.write(ctx.archive) == ctx.digest


@then("a digest the store does not hold reads as none")
def _no_archive(adapters: Adapters) -> None:
    assert adapters.stores.archives.read("sha256:" + "0" * 64) is None


@given("an artefact put twice")
def _artefact(ctx: Ctx, adapters: Adapters) -> None:
    ctx.ids = [adapters.stores.artefacts.put("context", 0, "be kind") for _ in range(2)]


@then("both puts give the same id, which is the content's")
def _same_id(ctx: Ctx) -> None:
    assert ctx.ids == [artifact_id("context", 0, "be kind")] * 2


@then("the artefact read by that id has the kind, level and content given")
def _artefact_read(ctx: Ctx, adapters: Adapters) -> None:
    found = adapters.stores.artefacts.get(ctx.ids[0])
    assert found is not None
    assert (found.kind, found.level, found.content) == ("context", 0, "be kind")
    assert adapters.stores.artefacts.get("sha256:" + "0" * 64) is None


# The trace record


@given("a trace record")
def _traces(adapters: Adapters) -> None:
    if not adapters.traces:
        pytest.skip(f"the {adapters.name} store keeps no trace record")


def _renamed(
    span: Span, *, span_id: str, attrs: dict[str, str], drop: tuple[str, ...] = ()
) -> Span:
    kept = [
        a for a in span.attributes if isinstance(a, dict) and a.get("key") not in (*attrs, *drop)
    ]
    added = [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()]
    return span.model_copy(update={"span_id": span_id, "attributes": (*kept, *added)})


def _model_spans() -> list[Span]:
    return [s for s in recorded_spans() if derive(s).call == "model"]


@when("a batch of 2 open spans and 1 sealed span of one episode is written")
def _mixed(ctx: Ctx, adapters: Adapters) -> None:
    first, second, third = _model_spans()[:3]
    sealed = _renamed(third, span_id="5ea1ed0000000001", attrs={"habitat.sealed": "true"})
    ctx.spans = [first, sealed, second]
    ctx.written, ctx.refused = adapters.stores.traces.write(ctx.spans)


@then("2 are written and 1 is refused, the sealed one")
def _two_one(ctx: Ctx) -> None:
    assert ctx.written == 2
    assert [s.span_id for s in ctx.refused] == ["5ea1ed0000000001"]


@then("the episode's calls hold nothing of the sealed span")
def _no_sealed(ctx: Ctx, adapters: Adapters) -> None:
    traces = adapters.stores.traces
    calls = traces.calls(EPISODE_RUN, EPISODE, payloads=True)
    assert [c.span for c in calls] == [ctx.spans[0].span_id, ctx.spans[2].span_id]
    assert traces.call(EPISODE_RUN, EPISODE, "5ea1ed0000000001") is None
    assert "5ea1ed0000000001" not in "".join(traces.export(EPISODE_RUN))


@when("the recorded spans of one episode are written twice, the second time in reverse")
def _twice(ctx: Ctx, adapters: Adapters) -> None:
    # The recorded tool span names its episode only by its env session, so the episode's
    # start is in the store first (B150.23).
    queued, recorded = queued_start()
    start = recorded.model_copy(update={"episode_id": EPISODE, "session": SESSION})
    store = adapters.create(EPISODE_RUN)
    _fill(store, 1)
    store.append(queued, SYSTEM, T0)
    store.append(start, SYSTEM, T0)
    ctx.spans = recorded_spans()
    first = adapters.stores.traces.write(ctx.spans)
    second = adapters.stores.traces.write(list(reversed(ctx.spans)))
    assert first == second == (len(ctx.spans), ())


def _expected(ctx: Ctx) -> list[Span]:
    kept = [s for s in ctx.spans if derive(s).call in ("model", "tool")]
    return sorted(kept, key=lambda s: (s.start_time_unix_nano, s.span_id))


@then("the episode's calls are the recorded model and tool calls, each once, in order of start")
def _calls(ctx: Ctx, adapters: Adapters) -> None:
    calls = adapters.stores.traces.calls(EPISODE_RUN, EPISODE)
    assert [c.span for c in calls] == [s.span_id for s in _expected(ctx)]
    assert [c.kind for c in calls].count("tool") == 1
    assert calls == ordered(calls)
    tool = next(c for c in calls if c.kind == "tool")
    assert (tool.role, tool.tool) == ("agent.dev", "get_user_details")


@then("payloads are present only when asked for")
def _payloads(adapters: Adapters) -> None:
    traces = adapters.stores.traces
    assert all(c.sent is None and c.answered is None for c in traces.calls(EPISODE_RUN, EPISODE))
    with_payloads = traces.calls(EPISODE_RUN, EPISODE, payloads=True)
    assert all(c.sent and c.answered for c in with_payloads)


@then("the counts for the episode are its model calls and its tool calls")
def _counts(ctx: Ctx, adapters: Adapters) -> None:
    kinds = [derive(s).call for s in _expected(ctx)]
    found = adapters.stores.traces.counts(EPISODE_RUN, [EPISODE, "no-such-episode"])
    assert dict(found) == {EPISODE: (kinds.count("model"), kinds.count("tool"))}


@then("calls after the first call's start leave the first out")
def _after_first(ctx: Ctx, adapters: Adapters) -> None:
    expected = _expected(ctx)
    later = adapters.stores.traces.calls(
        EPISODE_RUN, EPISODE, after=expected[0].start_time_unix_nano
    )
    assert [c.span for c in later] == [s.span_id for s in expected[1:]]


@then("one call asked by its span has its payload")
def _one_call(ctx: Ctx, adapters: Adapters) -> None:
    span = _expected(ctx)[0]
    found = adapters.stores.traces.call(EPISODE_RUN, EPISODE, span.span_id)
    assert found == call_of(span, derive(span), payloads=True)
    assert adapters.stores.traces.call("another-run", EPISODE, span.span_id) is None


@then("the spans exported for the run and read again are the spans written")
def _exported(ctx: Ctx, adapters: Adapters) -> None:
    lines = list(adapters.stores.traces.export(EPISODE_RUN))
    again = [span for line in lines for span in spans_of(json.loads(line))]
    mine = [s for s in ctx.spans if derive(s).call in ("model", "tool")]
    key = lambda s: (s.trace_id, s.span_id)  # noqa: E731
    assert sorted(again, key=key) == sorted(mine, key=key)


@when("the same episode id is written for two runs")
def _two_run_spans(ctx: Ctx, adapters: Adapters) -> None:
    span = _model_spans()[0]
    ctx.spans = [
        _renamed(
            span,
            span_id=f"00000000000000{n:02x}",
            attrs={"habitat.run": run, "habitat.episode": "ep-1", "habitat.case": "case-1"},
            drop=("habitat.meter",),
        )
        for n, run in enumerate(("run-old", "run-new"))
    ]
    assert adapters.stores.traces.write(ctx.spans) == (2, ())


@then("each run's calls for that episode are its own")
def _own_calls(ctx: Ctx, adapters: Adapters) -> None:
    for span, run in zip(ctx.spans, ("run-old", "run-new"), strict=True):
        calls = adapters.stores.traces.calls(run, "ep-1")
        assert [c.span for c in calls] == [span.span_id]


# Leases


@given("leases")
def _leases(adapters: Adapters) -> None:
    if adapters.leases is None or adapters.advance is None:
        pytest.skip(f"the {adapters.name} store has no leases")


def _held(adapters: Adapters) -> Leases:
    assert adapters.leases is not None
    return adapters.leases


@when(parsers.parse('"{holder}" takes the lease "{name}" for {seconds:d} seconds'))
def _take(ctx: Ctx, adapters: Adapters, holder: str, name: str, seconds: int) -> None:
    ctx.run = name
    assert _held(adapters).take(name, holder, seconds)


@then(parsers.parse('"{holder}" cannot take it and it is held'))
def _cannot(ctx: Ctx, adapters: Adapters, holder: str) -> None:
    assert not _held(adapters).take(ctx.run, holder, 30)
    assert _held(adapters).held(ctx.run)


@when(parsers.parse("{seconds:d} seconds pass"))
def _pass(adapters: Adapters, seconds: int) -> None:
    assert adapters.advance is not None
    adapters.advance(seconds)


@then(parsers.parse('it is not held and "{holder}" can take it'))
def _lapsed(ctx: Ctx, adapters: Adapters, holder: str) -> None:
    assert not _held(adapters).held(ctx.run)
    assert _held(adapters).take(ctx.run, holder, 30)


@then(parsers.parse('"{holder}" cannot renew it'))
def _no_renew(ctx: Ctx, adapters: Adapters, holder: str) -> None:
    assert not _held(adapters).renew(ctx.run, holder)


@when(parsers.parse('"{holder}" releases it'))
def _release(ctx: Ctx, adapters: Adapters, holder: str) -> None:
    _held(adapters).release(ctx.run, holder)


@then("it is not held")
def _not_held(ctx: Ctx, adapters: Adapters) -> None:
    assert not _held(adapters).held(ctx.run)


# Reports


@given("a lab report in JSON and a verification map put for a run")
def _reports(adapters: Adapters) -> None:
    _fill(adapters.create("run-a"), 1)
    adapters.stores.reports.put("run-a", "lab", "json", '{"experiment": "x"}')
    adapters.stores.reports.put("run-a", "verification-map", "json", '{"rows": []}')


@then("each is read back as written")
def _reports_read(adapters: Adapters) -> None:
    reports = adapters.stores.reports
    assert reports.get("run-a", "lab", "json") == '{"experiment": "x"}'
    assert reports.get("run-a", "verification-map", "json") == '{"rows": []}'


@then("a report the store does not hold reads as none")
def _no_report(adapters: Adapters) -> None:
    assert adapters.stores.reports.get("run-a", "lab", "md") is None
    assert adapters.stores.reports.get("run-b", "lab", "json") is None
