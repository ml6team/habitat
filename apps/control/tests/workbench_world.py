"""The record the workbench's features read (design note 150 §6): the recorded export of an
experiment with four learning loops, and two small runs made here that hold the same episode
id and the same journey id (B150.17), one of them with an episode on the sealed split
(B150.5). The stores are the in-memory adapters, with the archive store and the trace record
wrapped so a test can see every question asked of them."""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import (
    Actor,
    AgentRef,
    ComparisonArmStopped,
    ComparisonBlockPlayed,
    ComparisonLayerStarted,
    ComparisonRegistered,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    ExperimentStarted,
    JourneyCompleted,
    JourneyStarted,
    Payload,
    PersonRequested,
    RequestSubject,
    RunStarted,
)
from habitat_core.lab_types import SpendTotal
from habitat_core.organisation import Organisation
from habitat_core.study_types import ComparisonPair
from habitat_core.town import default_layout
from habitat_core.trace_record import Call, Span
from habitat_core.verification_types import VerificationPolicy

from habitat_control.api import create_app
from habitat_control.ports import ArchiveStore, RecordUnavailable, Stores, TraceRecord
from habitat_control.shell.export import load_export
from habitat_control.shell.memory import MemoryRuns
from habitat_control.shell.verification import load_policy

REPO = Path(__file__).resolve().parents[3]
FIXTURES = REPO / "web" / "tests" / "fixtures" / "workbench"
EXPORT = FIXTURES / "experiment"
CONSTITUTION = REPO / "examples" / "commerce-demo" / "constitution"
EXPERIMENT = "layers-commerce-workstation"
BASELINE = "baseline-commerce-demo-v1"
LOOPS = tuple(f"exp-layers-commerce-workstation-layers-s{seed}" for seed in range(4))
# The one episode of the export with recorded spans: the second step of the shopping trip
# played after learning loop 3's adoption.
TRACED_RUN = LOOPS[2]
TRACED = "processes-after-3-0-shopping_trip-117d05-1"
RUN_A, RUN_B = "dev-run-a", "dev-run-b"
SHARED_EPISODE = "ep-1"
SHARED_JOURNEY = "errand~j1"
SEALED_EPISODE = "sealed-1"
# In the second small run: an episode the grader could not grade, and a floor case a person
# is asked about.
UNGRADED_EPISODE = "ep-ungraded"
WAITING_CASE = "case-9"
PROOF_RUN = "exp-layers-commerce-workstation-proof-s0"
EMPTY_EXPERIMENT = "newer-and-empty"
CONTROL = Actor(kind="system", id="control")
T0 = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


@dataclass
class Asked:
    """Every question asked of the archive store and the trace record."""

    archives: list[str] = field(default_factory=list[str])
    traces: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])


class SpyArchives:
    def __init__(self, held: ArchiveStore, asked: Asked) -> None:
        self._held, self._asked = held, asked

    def write(self, archive: EpisodeArchive) -> str:
        return self._held.write(archive)

    def read(self, digest: str) -> EpisodeArchive | None:
        self._asked.archives.append(digest)
        return self._held.read(digest)


class SpyTraces:
    def __init__(self, held: TraceRecord, asked: Asked, down: bool = False) -> None:
        self._held, self._asked, self.down = held, asked, down

    def _ask(self, run: str, episode: str) -> None:
        self._asked.traces.append((run, episode))
        if self.down:
            raise RecordUnavailable("the record's database cannot be reached")

    def write(self, spans: Iterable[Span]) -> tuple[int, tuple[Span, ...]]:
        return self._held.write(spans)

    def calls(
        self, run: str, episode: str, after: int | None = None, payloads: bool = False
    ) -> tuple[Call, ...]:
        self._ask(run, episode)
        return self._held.calls(run, episode, after, payloads)

    def call(self, run: str, episode: str, span: str) -> Call | None:
        self._ask(run, episode)
        return self._held.call(run, episode, span)

    def counts(self, run: str, episodes: Sequence[str]) -> Mapping[str, tuple[int, int]]:
        for episode in episodes:
            self._ask(run, episode)
        return self._held.counts(run, episodes)

    def export(self, run: str) -> Iterator[str]:
        return self._held.export(run)


@dataclass
class World:
    stores: Stores
    asked: Asked
    traces: SpyTraces
    # The digests of the archives the small runs' grades name, by run and episode.
    digests: dict[tuple[str, str], str]
    policy: VerificationPolicy | None = None
    controls: Organisation | None = None

    def client(self) -> TestClient:
        return TestClient(
            create_app(stores=self.stores, web_dir=None, policy=self.policy, controls=self.controls)
        )


def started(run: str) -> RunStarted:
    return RunStarted(
        run_id=run,
        workspace="dev",
        profile="local",
        seed=0,
        departments=(DepartmentRef(id="airline", name="Airline reservations", domain="airline"),),
        agents=(AgentRef(id="dev", name="Dev", badges=("airline",)),),
        layout=default_layout(("airline",)),
    )


def episode(
    episode_id: str,
    outcome: str,
    digest: str,
    *,
    split: str = "train",
    journey: str | None = None,
    task: str = "7",
    case: str | None = None,
) -> tuple[Payload, ...]:
    return (
        EpisodeStarted(
            agent="dev",
            department="airline",
            task_id=task,
            split=split,  # type: ignore[arg-type]
            seed=0,
            episode_id=episode_id,
            journey=journey,
            case=case,
        ),
        EpisodeGraded(
            episode_id=episode_id,
            agent="dev",
            department="airline",
            task_id=task,
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB",),
            checks=(),
            reported=(),
            termination="customer_stop",
            governed=True,
            trajectory=digest,
        ),
        EpisodeCompleted(
            agent="dev",
            department="airline",
            task_id=task,
            passed=outcome == "pass",
            reward_basis=("DB",),
            episode_id=episode_id,
        ),
    )


def small_run(run: str, outcome: str, digests: Sequence[str], sealed: bool) -> tuple[Payload, ...]:
    journey = (
        JourneyStarted(
            journey=SHARED_JOURNEY,
            template="errand",
            steps=({"agent": "dev", "company": "airline", "task": "8"},),
            seed=0,
        ),
        *episode(f"{run}-visit", outcome, digests[1], journey=SHARED_JOURNEY, task="8"),
        JourneyCompleted(
            journey=SHARED_JOURNEY,
            episodes=(f"{run}-visit",),
            outcomes=(outcome,),
            outcome=outcome,  # type: ignore[arg-type]
        ),
    )
    hidden = episode(SEALED_EPISODE, "pass", digests[2], split="test") if sealed else ()
    more: tuple[Payload, ...] = ()
    if not sealed:
        more = (
            *episode(UNGRADED_EPISODE, "ungradable", digests[0], task="9"),
            *episode("ep-handed", "pass", digests[1], task="10", case=WAITING_CASE),
            PersonRequested(
                route="review_desk",
                loop="in",
                purpose="intervention",
                reason="handoff",
                subject=RequestSubject(kind="case", id=WAITING_CASE),
                answerers=("human",),
                agent="dev",
                department="airline",
            ),
        )
    return (started(run), *episode(SHARED_EPISODE, outcome, digests[0]), *journey, *hidden, *more)


def proof_run(digests: Sequence[str]) -> tuple[Payload, ...]:
    """A proof run of the recorded experiment: one layer, two held-out tasks, the new way
    right at both and the old way at one."""
    pairs = tuple(
        ComparisonPair(
            layer="prompt",
            department="airline",
            task_id=f"h{n}",
            candidate_episode=f"new-{n}",
            candidate_passed=True,
            condition_episode=f"old-{n}",
            condition_passed=n == 0,
        )
        for n in range(2)
    )
    played: list[Payload] = []
    for n, pair in enumerate(pairs):
        played += episode(pair.condition_episode, "pass" if n == 0 else "fail", digests[0],
                          split="evaluation", task=pair.task_id)  # fmt: skip
        played += episode(pair.candidate_episode, "pass", digests[1],
                          split="evaluation", task=pair.task_id)  # fmt: skip
    return (
        started(PROOF_RUN),
        ExperimentStarted(
            experiment=EXPERIMENT, arm="proof", seed=0, spec="sha256:0", overrides={}
        ),
        ComparisonRegistered(experiment=EXPERIMENT, seed=0, registration={}, digest="sha256:0"),
        ComparisonLayerStarted(layer="prompt", agent="dev", department="airline"),
        *played,
        ComparisonBlockPlayed(block=0, pairs=pairs, spend=SpendTotal()),
        ComparisonArmStopped(
            layer="prompt", block=0, decision="graduated", tasks=2, wins=1, losses=0, p_better=0.9
        ),
    )


def world(
    *,
    spans: bool = True,
    down: bool = False,
    policy: bool = True,
    proof: bool = False,
    empty: bool = False,
) -> World:
    """The recorded export and the two small runs, in the in-memory stores. `proof` adds a
    proof run of the recorded experiment; `empty` adds an experiment that changed last and
    holds no episode."""
    loaded = load_export(EXPORT)
    stores = loaded.stores
    runs = stores.runs
    assert isinstance(runs, MemoryRuns)
    # Five archives of the export, each under a name of its own, stand in for the small runs'
    # conversations: no grade of the export names their digests.
    kept = sorted((EXPORT / "archives").glob("*.json"))[:5]
    held = [
        stores.archives.write(
            EpisodeArchive.model_validate_json(path.read_text(encoding="utf-8")).model_copy(
                update={"episode_id": f"small-{index}"}
            )
        )
        for index, path in enumerate(kept)
    ]
    digests: dict[tuple[str, str], str] = {}
    plans: tuple[tuple[str, str, tuple[str, ...], bool], ...] = (
        (RUN_A, "pass", (held[0], held[1], held[4]), True),
        (RUN_B, "fail", (held[2], held[3]), False),
    )
    for index, (run, outcome, named, sealed) in enumerate(plans):
        store = runs.create(run)
        payloads = small_run(run, outcome, named, sealed)
        for n, payload in enumerate(payloads):
            store.append(payload, CONTROL, T0 + timedelta(hours=index, seconds=n))
        digests[(run, SHARED_EPISODE)] = named[0]
        digests[(run, f"{run}-visit")] = named[1]
        if sealed:
            digests[(run, SEALED_EPISODE)] = named[-1]
    if proof:
        store = runs.create(PROOF_RUN)
        for n, payload in enumerate(proof_run(held)):
            store.append(payload, CONTROL, T0 + timedelta(hours=5, seconds=n))
    if empty:
        store = runs.create("exp-newer-layers-s0")
        later = datetime(2026, 11, 1, tzinfo=UTC)
        store.append(started("exp-newer-layers-s0"), CONTROL, later)
        store.append(
            ExperimentStarted(
                experiment=EMPTY_EXPERIMENT, arm="layers", seed=0, spec="sha256:0", overrides={}
            ),
            CONTROL,
            later,
        )
    asked = Asked()
    traces = SpyTraces(stores.traces, asked, down)
    spied = replace(
        stores,
        archives=SpyArchives(stores.archives, asked),
        traces=traces,
        recorded=stores.recorded and spans,
    )
    return World(
        stores=spied,
        asked=asked,
        traces=traces,
        digests=digests,
        policy=load_policy(CONSTITUTION) if policy else None,
    )
