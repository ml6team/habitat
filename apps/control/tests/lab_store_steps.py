"""Step definitions for the scenario "B150.52 A learning loop's lab plays through the store" of
features/record_one_store_paths.feature (design note 150 §8, amendment of 20 Nov 2026).
Offline: the reference workspace, the fake env, rollout and grader, and a learn service that
answers the planner and the attempt, as `test_quick_scan_stack` plays a phased learning loop
on the stack executor; here the loop is played as `habitat experiment` plays a seed
(`lab_cli.run_layers`), so its lab report is written too. The store is the one a suite names
by defining the fixture `lab_on_store` (a `LabOnStore`): in-memory stores, or a throwaway
Postgres under `docker`.

The loop's log, its episodes' archives, the artefacts it made and its lab report are the
store's. The data directory may hold what note 150 §8 leaves there until its later steps (the
meter's records, round ledgers, the scheduler's log); only the record's own files are checked.
Played on in-memory stores on 20 Nov 2026, the data directory held no file at all."""

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from habitat_core.events import AttemptProposed, CandidateProposed, EpisodeGraded, Log
from habitat_core.lab import LabSpec, lab_state
from habitat_core.lab_report import lab_report
from pytest_bdd import given, then, when

from habitat_control import lab_cli
from habitat_control.ports import Stores
from habitat_control.shell.lab import lab_run_name
from habitat_control.shell.lab_stack import LabLearners, StackExecutor
from habitat_control.shell.learners import LearnService, service_attempt, service_plan
from habitat_control.shell.runner import Settings
from habitat_control.shell.stores import read_log

from .fake_services import REGISTRY, FakeServices, copy_reference, settings_for
from .test_quick_scan_stack import SPEC, FakeLearn, passes_with_better, write_spec

RUN = lab_run_name(SPEC, 0)


@dataclass
class LabOnStore:
    """The store a suite plays on: its stores, the settings that name it, and what puts it at
    a data directory for the scenario's duration."""

    name: str
    stores: Stores
    settings: Callable[[Settings], Settings]
    at: Callable[[Path], AbstractContextManager[object]]


@dataclass
class Ctx:
    settings: Settings | None = None
    data: Path | None = None
    fakes: FakeServices = field(default_factory=FakeServices)
    learn: FakeLearn = field(default_factory=FakeLearn)


@pytest.fixture
def ctx(lab_on_store: LabOnStore, tmp_path: Path) -> Iterator[Ctx]:
    found = Ctx()
    with ExitStack() as stack:
        found.data = tmp_path / "runs"
        stack.enter_context(lab_on_store.at(found.data))
        yield found


def _executor(found: Ctx) -> Callable[..., StackExecutor]:
    """`lab_cli._stack_executor` with the fakes in place of the learn service and the stack."""

    def service(round_id: str) -> LearnService:
        return LearnService(
            url="http://learn", round_id=round_id, client=found.learn.client, retries=(0.0,),
            poll=0.0, sleep=lambda _: None,
        )  # fmt: skip

    learners = LabLearners(
        context=lambda _: None,  # type: ignore[arg-type,return-value]
        harness=lambda _: None,  # type: ignore[arg-type,return-value]
        searcher=None,  # type: ignore[arg-type]
        planner=lambda round_id: service_plan(service(round_id)),
        attempter=lambda round_id: service_attempt(service(round_id)),
    )

    def executor(
        settings: Settings,
        run_id: str,
        spec: LabSpec,
        seed: int,
        stopping: threading.Event,
        sources: tuple[str, ...] = (),
    ) -> StackExecutor:
        return StackExecutor(
            settings=settings, services=REGISTRY, run_id=run_id, spec=spec, seed=seed,
            learners=learners, client=found.fakes.client, closing=stopping, sources=sources,
        )  # fmt: skip

    return executor


@given("the reference workspace's offline lab with the fake services on the store")
def offline_lab(
    ctx: Ctx, lab_on_store: LabOnStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert ctx.data is not None
    root = copy_reference(tmp_path)
    write_spec(root)
    ctx.settings = lab_on_store.settings(settings_for(root, ctx.data))
    ctx.fakes.behaviour = passes_with_better
    monkeypatch.setattr(lab_cli, "_stack_executor", _executor(ctx))


@when("one learning loop is played")
def play_loop(ctx: Ctx) -> None:
    assert ctx.settings is not None
    lab_cli.run_layers(
        ctx.settings, SPEC, seed=0, report_only=False, plan_only=False, simulate=False,
        campaign=None,
    )  # fmt: skip


def _log(lab_on_store: LabOnStore) -> Log:
    return read_log(lab_on_store.stores, RUN)


@then("its log, its episodes' archives, the artefacts it made and its lab report are in the store")
def in_the_store(lab_on_store: LabOnStore) -> None:
    stores = lab_on_store.stores
    assert RUN in stores.runs.names()
    log = _log(lab_on_store)
    assert lab_state(log).finished is not None, "the loop finished"
    digests = {e.payload.trajectory for e in log if isinstance(e.payload, EpisodeGraded)}
    assert digests, "the loop played episodes"
    for digest in digests:
        found = stores.archives.read(digest)
        assert found is not None, digest
    made: set[str] = set()
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, CandidateProposed):
            made.add(payload.candidate)
        elif isinstance(payload, AttemptProposed) and payload.candidate is not None:
            made.add(payload.candidate.context)
    assert made, "the loop's attempt made a context"
    for artefact in made:
        assert stores.artefacts.get(artefact) is not None, artefact
    report = stores.reports.get(RUN, "lab", "json")
    assert report is not None
    expected = lab_report(log)
    assert expected is not None
    assert json.loads(report) == json.loads(expected.model_dump_json())
    text = stores.reports.get(RUN, "lab", "md")
    assert text is not None
    # Design note 150 §8: on the database the run's log is no file; its export replays.
    assert f"habitat export --run {RUN}" in text
    assert "events.jsonl" not in text


@then("the data directory holds no run's log, archives, artefacts or lab report")
def nothing_on_disk(ctx: Ctx) -> None:
    assert ctx.data is not None
    files = sorted(
        str(p.relative_to(ctx.data)) for p in ctx.data.rglob("*") if p.is_file()
    ) if ctx.data.is_dir() else []  # fmt: skip
    for name in files:
        parts = Path(name).parts
        assert parts[-1] != "events.jsonl", name
        assert "trajectories" not in parts, name
        assert "artefacts" not in parts, name
        assert "archives" not in parts, name
        assert parts[:2] != (RUN, "lab"), name
        assert not name.startswith("chain-"), name
