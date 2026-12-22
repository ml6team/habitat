"""Step definitions for features/trace_context.feature (design note 150 §1, §4, §8, §9, and its
amendment of 20 Nov 2026). Offline: the fake services. A test module names the store the
episodes play on by defining the fixture `beside` (a `Beside`): in-memory stores offline, a
throwaway Postgres under `docker`."""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from habitat_core.events import (
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    JourneyStarted,
    LocatedFailure,
    Log,
)
from habitat_core.lab_types import LocatedTurn
from habitat_core.record import episode_keys, journey_case
from habitat_core.trace_record import Span, derive, spans_of
from habitat_core.traces import (
    CASE_HEADER,
    EPISODE_HEADER,
    METER_HEADER,
    RUN_HEADER,
    SEALED_HEADER,
    TRACEPARENT_HEADER,
    trace_headers,
    trace_ids,
)
from pytest_bdd import given, parsers, then, when

from habitat_control.ports import RecordUnavailable, Stores
from habitat_control.shell import journeys as journeys_module
from habitat_control.shell import people as people_module
from habitat_control.shell import runner as runner_module
from habitat_control.shell.journeys import run_journey
from habitat_control.shell.runner import EpisodeError, Settings, event_store, run_episode
from habitat_control.shell.transfer import export_record

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for
from .journey_fakes import JOURNEY, JourneyServices, journey

RUN = "commerce-demo"
TRACE_HEADERS = (RUN_HEADER, CASE_HEADER, EPISODE_HEADER, TRACEPARENT_HEADER)


@dataclass
class Beside:
    """The store the episodes play on, the only place their run lives: its stores, and how a
    test makes it unreachable and reachable again."""

    name: str
    stores: Stores
    settings: Callable[[Settings], Settings]
    down: Callable[[], None]
    up: Callable[[], None]
    # Takes the stores away from the scenario's data directories, for a step that chooses
    # another store by its setting.
    release: Callable[[], None] = lambda: None


class Outage:
    """Stores whose every call raises `RecordUnavailable` while `down`."""

    def __init__(self, inner: object, state: dict[str, bool]) -> None:
        self._inner = inner
        self._state = state

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._inner, name)
        if not callable(found):
            return found

        def guarded(*args: Any, **kwargs: Any) -> Any:
            if self._state["down"]:
                raise RecordUnavailable("the database cannot be reached: stopped by the test")
            made = found(*args, **kwargs)
            return Outage(made, self._state) if hasattr(made, "extend") else made

        return guarded


@dataclass
class Ctx:
    fakes: FakeServices = field(default_factory=FakeServices)
    settings: Settings | None = None
    data: Path = Path()
    error: Exception | None = None
    exports: list[Path] = field(default_factory=list[Path])
    tmp: Path = Path()


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def _settings(ctx: Ctx) -> Settings:
    assert ctx.settings is not None
    return ctx.settings


def _log(ctx: Ctx, run: str = RUN) -> Log:
    """The run's log, from the store the episodes played on."""
    return event_store(_settings(ctx), run).read()


@given("the reference workspace with fake services")
def reference(ctx: Ctx, tmp_path: Path, beside: Beside) -> None:
    ctx.tmp = tmp_path
    ctx.data = tmp_path / "runs"
    ctx.settings = beside.settings(settings_for(copy_reference(tmp_path), ctx.data))


FILES = {"HABITAT_STORE": "files"}
NOWHERE = "postgresql://habitat_control@127.0.0.1:55439/habitat"


@given("the file store is chosen, and a database it names cannot be reached")
def files_alone(ctx: Ctx, beside: Beside) -> None:
    beside.release()
    ctx.settings = dataclasses.replace(
        _settings(ctx), record=None, environ={**FILES, "HABITAT_DATABASE_URL": NOWHERE}
    )


@given("the Postgres store is chosen and its database cannot be reached")
def unreachable(ctx: Ctx, beside: Beside) -> None:
    beside.release()
    ctx.settings = dataclasses.replace(
        _settings(ctx),
        record=None,
        environ={
            "HABITAT_STORE": "postgres",
            "HABITAT_DATABASE_URL": NOWHERE,
            # Design note 159 §2a: a Postgres store names its workspace and environment.
            "HABITAT_WORKSPACE_NAME": "night-ws",
            "HABITAT_ENVIRONMENT": "night",
        },
    )


def _play(ctx: Ctx, agent: str, task: str, episode: str | None = None) -> None:
    try:
        run_episode(
            _settings(ctx), REGISTRY, department="retail", task_id=task, agent=agent, seed=0,
            run_id=RUN, client=ctx.fakes.client, episode_id=episode,
        )  # fmt: skip
    except EpisodeError as error:
        ctx.error = error


@when(parsers.parse('"{agent}" runs an open episode on retail task "{task}"'))
def plays(ctx: Ctx, agent: str, task: str) -> None:
    _play(ctx, agent, task)


@when(parsers.parse('"{agent}" runs an open episode on retail task "{task}" named "{episode}"'))
def plays_named(ctx: Ctx, agent: str, task: str, episode: str) -> None:
    _play(ctx, agent, task, episode)
    assert ctx.error is None, ctx.error


@when(parsers.parse('"{agent}" is asked to run an episode on a sealed retail task'))
def sealed_task(ctx: Ctx, agent: str) -> None:
    from habitat_core.splits import LOCK_FILE, SplitLock, sealed_digest

    settings = _settings(ctx)
    path = settings.root / settings.workspace.habitat.constitution / LOCK_FILE
    lock = SplitLock.model_validate_json(path.read_text(encoding="utf-8"))
    sealed = set(lock.departments["retail"].test)
    task = next(str(i) for i in range(200) if sealed_digest("retail", str(i)) in sealed)
    _play(ctx, agent, task)


@then("the episode is refused before any session opens")
def refused(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "sealed" in str(ctx.error)
    assert not ctx.fakes.sessions
    assert not ctx.fakes.rollouts


def _headers(endpoint: dict[str, Any] | None) -> dict[str, str]:
    return dict(((endpoint or {}).get("params") or {}).get("extra_headers") or {})


@then("no rollout request and no session carries a run, case, episode or trace context header")
def nothing_traced(ctx: Ctx) -> None:
    sent = [_headers(m) for body in ctx.fakes.rollouts for m in body["models"].values()]
    sent += [_headers(s.get("customer_model")) for s in ctx.fakes.sessions.values()]
    assert not [h for h in sent if set(h) & set(TRACE_HEADERS)]
    assert all("trace" not in body for body in ctx.fakes.rollouts)


def _spans(beside: Beside, run: str = RUN) -> list[Span]:
    import json

    return [s for line in beside.stores.traces.export(run) for s in spans_of(json.loads(line))]


@then("the trace record holds no span")
def no_span(beside: Beside) -> None:
    assert _spans(beside) == []


@then("the episode is refused with the reason, before any session opens")
def refused_reason(ctx: Ctx) -> None:
    assert isinstance(ctx.error, EpisodeError)
    assert "the Postgres store refused" in str(ctx.error)
    assert "cannot be reached" in str(ctx.error)
    assert not ctx.fakes.calls


@then("nothing is written to the data directory")
def nothing_written(ctx: Ctx) -> None:
    assert not ctx.data.exists() or not any(ctx.data.rglob("*"))


def _start(ctx: Ctx, episode: str) -> EpisodeStarted:
    return next(
        e.payload
        for e in _log(ctx)
        if isinstance(e.payload, EpisodeStarted) and e.payload.episode_id == episode
    )


@then(
    parsers.parse(
        "by the log's rule its case is \"{case}\", and its start carries the department's title"
    )
)
def own_case(ctx: Ctx, case: str) -> None:
    start = _start(ctx, case)
    retail = next(d for d in _settings(ctx).workspace.org.departments if d.id == "retail")
    assert start.title == (retail.title or retail.name)
    assert [(k.case, k.step) for k in episode_keys(_log(ctx))] == [(case, 0)]


@then("its start carries no case field, which the log's checks keep for the floor")
def no_case_field(ctx: Ctx) -> None:
    assert all(e.payload.case is None for e in _log(ctx) if isinstance(e.payload, EpisodeStarted))


def _journey(ctx: Ctx, run: str = RUN, episode: str | None = None) -> None:
    fakes = ctx.fakes
    assert isinstance(fakes, JourneyServices)
    settings = _settings(ctx)
    found = next(e for e in settings.workspace.org.environments if e.process is not None)
    run_journey(
        settings, REGISTRY, journey(), found.agents, run_id=run, client=fakes.client,
        episode_id=episode,
    )  # fmt: skip


@when("a journey is played twice in one run")
def twice(ctx: Ctx) -> None:
    ctx.fakes = JourneyServices()
    _journey(ctx, episode="first")
    _journey(ctx, episode="second")


@then(
    "by the log's rule every visit's case is its journey's id with the sequence number of "
    "that journey's start"
)
def visits_named(ctx: Ctx) -> None:
    log = _log(ctx)
    opened = [e.seq for e in log if isinstance(e.payload, JourneyStarted)]
    assert len(opened) == 2
    assert [k.case for k in episode_keys(log)] == [
        journey_case(JOURNEY, opened[0]),
        journey_case(JOURNEY, opened[0]),
        journey_case(JOURNEY, opened[1]),
        journey_case(JOURNEY, opened[1]),
    ]


@then("every visit's calls were sent with that case")
def visits_sent(ctx: Ctx) -> None:
    keys = episode_keys(_log(ctx))
    assert len(ctx.fakes.rollouts) == 4
    assert [body["trace"]["case"] for body in ctx.fakes.rollouts] == [k.case for k in keys]
    # A header's value is the case with anything but visible ASCII percent-encoded.
    sent = [
        _headers(next(iter(body["models"].values())))[CASE_HEADER] for body in ctx.fakes.rollouts
    ]
    assert sent == [trace_headers(RUN, k.case, k.episode)[CASE_HEADER] for k in keys]


@then("the two plays are two cases with their visits as steps 0 and 1")
def two_cases(ctx: Ctx) -> None:
    keys = episode_keys(_log(ctx))
    assert [k.step for k in keys] == [0, 1, 0, 1]
    assert len({k.case for k in keys}) == 2
    assert [k.episode for k in keys] == ["first-0", "first-1", "second-0", "second-1"]


@then(
    parsers.parse(
        'every model endpoint the rollout received sends the run, the case "{case}", the '
        "episode \"{episode}\" and the episode's trace context, beside the meter's tag"
    )
)
def models_traced(ctx: Ctx, case: str, episode: str) -> None:
    expected = trace_headers(RUN, case, episode)
    models = [m for body in ctx.fakes.rollouts for m in body["models"].values()]
    assert models
    for found in models:
        headers = _headers(found)
        assert {name: headers.get(name) for name in TRACE_HEADERS} == expected
        assert headers[METER_HEADER] == f"{RUN}/play/{episode}"


@then("the rollout's request names the trace for its tool client")
def request_traced(ctx: Ctx) -> None:
    trace_id, root = trace_ids(RUN, "ep-1")
    assert [body.get("trace") for body in ctx.fakes.rollouts] == [
        {
            "run": RUN,
            "case": "ep-1",
            "episode": "ep-1",
            "traceparent": f"00-{trace_id}-{root}-01",
        }
    ]


@then("the customer's endpoint the session opened with sends the same four headers")
def customer_traced(ctx: Ctx) -> None:
    customers = [s.get("customer_model") for s in ctx.fakes.sessions.values()]
    assert customers
    assert all(c is not None for c in customers)
    for found in customers:
        headers = _headers(found)
        assert {n: headers.get(n) for n in TRACE_HEADERS} == trace_headers(RUN, "ep-1", "ep-1")
        assert headers[METER_HEADER] == f"{RUN}/play/ep-1"


@then("no endpoint carries the sealed header")
def none_sealed(ctx: Ctx) -> None:
    sent = [_headers(m) for body in ctx.fakes.rollouts for m in body["models"].values()]
    sent += [_headers(s.get("customer_model")) for s in ctx.fakes.sessions.values()]
    assert all(SEALED_HEADER not in headers for headers in sent)
    assert all(not body.get("sealed", False) for body in ctx.fakes.rollouts)


def _root(beside: Beside) -> Span:
    roots = [s for s in _spans(beside) if derive(s).call == "episode"]
    assert len(roots) == 1
    return roots[0]


@then("the trace record holds one root span for the episode, with the computed ids and no parent")
def root_written(beside: Beside) -> None:
    root = _root(beside)
    assert (root.trace_id, root.span_id) == trace_ids(RUN, "ep-1")
    assert root.parent_span_id is None
    assert root.name == "habitat.episode"
    assert root.scope == {"name": "habitat.control"}


def _nanos(at: datetime) -> int:
    return int(at.replace(microsecond=0).timestamp()) * 10**9 + at.microsecond * 1000


@then("its start and end are the times of the episode's start and completion events")
def root_times(ctx: Ctx, beside: Beside) -> None:
    log = _log(ctx)
    started = next(e.at for e in log if isinstance(e.payload, EpisodeStarted))
    ended = next(e.at for e in log if isinstance(e.payload, EpisodeCompleted))
    root = _root(beside)
    assert root.start_time_unix_nano == _nanos(started)
    assert root.end_time_unix_nano == _nanos(ended)
    assert root.end_time_unix_nano >= root.start_time_unix_nano


@then("it names the run, the case, the episode, the agent and the department")
def root_names(beside: Beside) -> None:
    from habitat_core.otlp import attributes

    assert attributes(list(_root(beside).attributes)) == {
        "habitat.run": RUN,
        "habitat.case": "ep-1",
        "habitat.episode": "ep-1",
        "habitat.agent": "ava",
        "habitat.department": "retail",
    }
    found = derive(_root(beside))
    assert (found.run, found.case_id, found.episode) == (RUN, "ep-1", "ep-1")


@then("a call the gateway records with the episode's trace context is its child")
def child_of_root(ctx: Ctx, beside: Beside) -> None:
    """What the pinned gateway does with the header is the live test's (B150.20, `docker`);
    here: a span with the trace id and parent the header names lands under the root."""
    from .port_steps import recorded_spans

    root = _root(beside)
    sent = _headers(next(iter(ctx.fakes.rollouts[0]["models"].values())))
    _, trace_id, parent, flags = sent[TRACEPARENT_HEADER].split("-")
    assert flags == "01"
    attrs = [
        {"key": key, "value": {"stringValue": value}}
        for key, value in (
            ("habitat.run", RUN), ("habitat.case", "ep-1"), ("habitat.episode", "ep-1"),
            ("habitat.role", "agent.ava.resolve"), ("gen_ai.operation.name", "chat"),
            ("http.status", "200"),
        )
    ]  # fmt: skip
    call = recorded_spans()[0].model_copy(
        update={
            "trace_id": trace_id,
            "span_id": "00000000000000c1",
            "parent_span_id": parent,
            "attributes": tuple(attrs),
            "start_time_unix_nano": root.start_time_unix_nano + 1,
            "end_time_unix_nano": root.start_time_unix_nano + 2,
        }
    )
    assert beside.stores.traces.write([call]) == (1, ())
    calls = beside.stores.traces.calls(RUN, "ep-1")
    assert [(c.trace, c.span) for c in calls] == [(root.trace_id, "00000000000000c1")]
    children = [s for s in _spans(beside) if s.parent_span_id == root.span_id]
    assert [s.span_id for s in children] == ["00000000000000c1"]
    assert all(s.trace_id == root.trace_id for s in _spans(beside))


@then("the episode is graded and its log holds its start, grade and completion")
def played(ctx: Ctx) -> None:
    assert ctx.error is None, ctx.error
    kinds = [e.payload.type for e in _log(ctx)]
    assert [k for k in kinds if k.startswith("Episode")] == [
        "EpisodeStarted",
        "EpisodeGraded",
        "EpisodeCompleted",
    ]


@given(
    parsers.parse(
        'the grader locates the failure of retail task "{task}" at action {action:d}, a wrong '
        'write with "{tool}"'
    )
)
def located(ctx: Ctx, task: str, action: int, tool: str) -> None:
    ctx.fakes.grade_turns[task] = LocatedTurn(
        kind="wrong_write", action=action, turn=action, tool=tool
    )


@then("the grade's located failure is that kind, tool and action")
def located_recorded(ctx: Ctx) -> None:
    graded = next(e.payload for e in _log(ctx) if isinstance(e.payload, EpisodeGraded))
    assert graded.located == LocatedFailure(kind="wrong_write", tool="modify_order", action=3)


@given("the store cannot be reached from now on")
def goes_down(beside: Beside) -> None:
    beside.down()


@when(parsers.parse('"{agent}" is asked to run an open episode on retail task "{task}"'))
def asked(ctx: Ctx, agent: str, task: str) -> None:
    try:
        _play(ctx, agent, task)
    except RecordUnavailable as error:
        ctx.error = error


@then("the episode fails, saying the store cannot be reached")
def fails_unreachable(ctx: Ctx) -> None:
    assert isinstance(ctx.error, (EpisodeError, RecordUnavailable)), ctx.error
    assert "cannot be reached" in str(ctx.error)


@then("the run's log is the data directory's file")
def on_file(ctx: Ctx) -> None:
    assert (ctx.data / RUN / "events.jsonl").read_text(encoding="utf-8").count("\n") == len(
        _log(ctx)
    )


# What a run is on the file store: on any other store none of these may exist.
RUN_FILES = ("events.jsonl", "trajectories", "artefacts", "writer.json", "lab", "archives")


@then("the data directory holds no run's log, no archives and no artefacts")
def no_run_files(ctx: Ctx) -> None:
    found = (
        sorted(str(p.relative_to(ctx.data)) for p in ctx.data.rglob("*") if p.name in RUN_FILES)
        if ctx.data.exists()
        else []
    )
    assert found == []


class _Clock:
    """`datetime` for the modules that stamp events: each `now` is a second later."""

    def __init__(self) -> None:
        self.at = datetime(2026, 11, 20, 2, 0, tzinfo=UTC)

    def now(self, tz: Any = None) -> datetime:
        self.at += timedelta(seconds=1)
        return self.at


@when("a journey is played on the file store and again on the store, with the same seeds and clock")
def both_stores(ctx: Ctx, beside: Beside, monkeypatch: pytest.MonkeyPatch) -> None:
    with_record = _settings(ctx)
    for name, settings in (
        (
            "files",
            dataclasses.replace(with_record, record=None, environ=FILES, data_dir=ctx.tmp / "a"),
        ),
        ("record", dataclasses.replace(with_record, data_dir=ctx.tmp / "b")),
    ):
        clock = _Clock()
        for module in (runner_module, journeys_module, people_module):
            monkeypatch.setattr(module, "datetime", clock)
        ctx.fakes = JourneyServices()
        ctx.settings = settings
        _journey(ctx, episode="visit")
        out = ctx.tmp / f"export-{name}"
        from habitat_control.shell.files import file_stores

        stores = file_stores(settings.data_dir) if name == "files" else beside.stores
        export_record(stores, out, runs=(RUN,), spans=False)
        ctx.exports.append(out)
    ctx.data = ctx.tmp / "b"


@then("the two runs' exported logs are equal byte for byte")
def exports_equal(ctx: Ctx) -> None:
    first, second = (out / "runs" / RUN / "events.jsonl" for out in ctx.exports)
    assert first.read_bytes() == second.read_bytes()
    assert len(first.read_text().splitlines()) > 8


@then(
    "the store holds the run's log, which verifies, the visits' archives and the artefacts "
    "their starts name"
)
def record_holds(ctx: Ctx, beside: Beside) -> None:
    held = beside.stores.runs.log(RUN)
    assert held is not None
    held.verify()
    log = held.read()
    assert log == _log(ctx)
    grades = [e.payload for e in log if isinstance(e.payload, EpisodeGraded)]
    starts = [e.payload for e in log if isinstance(e.payload, EpisodeStarted)]
    assert len(grades) == len(starts) == 4
    for graded in grades:
        assert beside.stores.archives.read(graded.trajectory) is not None
    named = {a for s in starts for a in (s.context, s.harness) if a is not None}
    assert named
    for artefact in named:
        assert beside.stores.artefacts.get(artefact) is not None


@then(
    parsers.parse(
        'the gateway\'s trace attributes read "{run}", "{case}" and "{episode}" from the three '
        "headers"
    )
)
def gateway_attributes(run: str, case: str, episode: str) -> None:
    from habitat_core.gateway import TRACE_ATTRIBUTES

    found = dict(TRACE_ATTRIBUTES)
    assert found[run] == f'request.headers["{RUN_HEADER}"]'
    assert found[case] == f'request.headers["{CASE_HEADER}"]'
    assert found[episode] == f'request.headers["{EPISODE_HEADER}"]'


@then("they stand beside the sealed mark and the meter's tag in the rendered tracing policy")
def rendered_policy(ctx: Ctx) -> None:
    import json

    from typer.testing import CliRunner

    from habitat_control.cli import app

    out = ctx.tmp / "gateway" / "config.yaml"
    result = CliRunner().invoke(
        app,
        ["gateway", "render", "--workspace", str(_settings(ctx).root), "--out", str(out)],
        env={"OLLAMA_BASE_URL": "http://host.docker.internal:11434/v1"},
    )
    assert result.exit_code == 0, result.output
    attributes = json.loads(out.read_text())["frontendPolicies"]["tracing"]["attributes"]
    assert set(attributes) >= {
        "habitat.sealed",
        "habitat.meter",
        "habitat.run",
        "habitat.case",
        "habitat.episode",
    }
