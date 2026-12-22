"""The testing ladder in control (design note 109 §6): a bundle's changed plugin climbs static
checks, the people's suite, sealed properties, a replay with a differential diff and canaries,
cheapest first, through the sandbox runner; the climb is recorded as `PluginRungs` by the
system. Control never executes plugin code: the sandbox runs it, in another process than the
judge, and control judges the replay's decisions with the core's pure rules."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol, cast

import httpx
import yaml
from habitat_core.domain import ToolSpec, Turn
from habitat_core.episode_starts import starts_of
from habitat_core.events import EpisodeGraded, EpisodeStarted, PluginRungs, RungRecord
from habitat_core.ladder import (
    CANARY_EPISODES,
    REPLAY_EPISODES,
    Climb,
    Replayed,
    RungResult,
    canary_failures,
    climbed,
    replay_divergences,
    replay_steps,
    replayed,
)
from habitat_core.learning import LadderResult
from habitat_core.plugins import Plugin, SuiteReport, plugin_from_source, plugin_id, source_problems
from habitat_core.problems import Problem
from habitat_core.weakness import Cluster, Failure, clusters, failure_from
from habitat_core.workshop import Bundle, BundlePlugin, changed, proposal_problems
from pydantic import JsonValue, ValidationError

from habitat_control.ports import ArchiveStore, EventStore
from habitat_control.shell.plugins import (
    TEST_TIMEOUT,
    PluginRefusedError,
    RunnerSuites,
    all_suite_texts,
    run_plugin_suite,
    store_plugin,
    version_fields,
)
from habitat_control.shell.round_record import RoundRecord
from habitat_control.shell.runner import SYSTEM, Settings, archive_store, ensure_run
from habitat_control.shell.store import StoreError

SEALED_DIR = "plugins-sealed"
SEALED_FILE = "properties.yaml"
REASONS_KEPT = 20
REASON_TEXT = 300


class LadderRunner(Protocol):
    """The sandbox runner's operations the ladder uses (note 108 §8, note 109 §6)."""

    def test(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]: ...

    def sealed(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]: ...

    def replay(self, payload: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]: ...


class RunnerLadder(RunnerSuites):
    """The sandbox runner's `POST /call/plugin` with the `test`, `sealed` and `replay`
    operations."""

    def __init__(self, url: str, client: Callable[[], httpx.Client] | None = None) -> None:
        super().__init__(url, client)
        self.connect = client or (lambda: httpx.Client(timeout=TEST_TIMEOUT))

    def _post(self, payload: Mapping[str, JsonValue]) -> httpx.Response:
        try:
            with self.connect() as http:
                return http.post(f"{self.url}/call/plugin", content=json.dumps(payload))
        except httpx.HTTPError as error:
            raise PluginRefusedError(
                f"the sandbox runner is unreachable: {type(error).__name__}"
            ) from error

    def sealed(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]:
        response = self._post(payload)
        runtime = response.headers.get("habitat-sandbox-runtime", "unknown")
        if response.status_code != 200:
            outcome = response.headers.get("habitat-sandbox-outcome", str(response.status_code))
            return SuiteReport(outcome="error", passed=False, error=f"sandbox {outcome}"), runtime
        try:
            return SuiteReport.model_validate_json(response.content), runtime
        except ValidationError as error:
            raise PluginRefusedError(f"the sealed report is malformed: {error}") from error

    def replay(self, payload: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
        response = self._post(payload)
        if response.status_code != 200:
            outcome = response.headers.get("habitat-sandbox-outcome", str(response.status_code))
            return {"episodes": [], "error": f"sandbox {outcome}"}
        found: object = json.loads(response.content)
        return found if isinstance(found, dict) else {"episodes": [], "error": "not an object"}  # pyright: ignore[reportUnknownVariableType]


@dataclass(frozen=True)
class Recorded:
    """A train episode the ladder replays: its id, its task (`department/task`), whether it
    passed, and its record's turns."""

    episode: str
    task: str
    passed: bool
    transcript: tuple[Turn, ...]


def sealed_settings(settings: Settings) -> tuple[int, int]:
    """The sealed properties' seed and number of generated inputs, which control sends to the
    sandbox and no learner ever sees (note 109 §6)."""
    path = settings.root / settings.workspace.habitat.constitution / SEALED_DIR / SEALED_FILE
    if not path.is_file():
        return 0, 100
    found: object = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data = cast("dict[str, object]", found) if isinstance(found, dict) else {}
    return int(str(data.get("seed", 0))), int(str(data.get("inputs", 100)))


def _kept(reasons: Sequence[str]) -> tuple[str, ...]:
    return tuple(r[:REASON_TEXT] for r in reasons[:REASONS_KEPT])


def _plugin(name: str, found: BundlePlugin) -> Plugin | Problem:
    return plugin_from_source(name, found.source, found.manifest)


def _payload(op: str, plugin: Plugin) -> dict[str, JsonValue]:
    return {
        "op": op,
        "plugin": plugin.name,
        "source": plugin.source,
        "hooks": list(plugin.hooks),
        **version_fields(plugin),
    }


def _episodes(
    episodes: Sequence[Recorded], tools: Mapping[str, ToolSpec], hooks: Sequence[str]
) -> list[JsonValue]:
    return [
        {
            "episode": e.episode,
            "passed": e.passed,
            "steps": [s.model_dump(mode="json") for s in replay_steps(e.transcript, tools, hooks)],
        }
        for e in episodes
    ]


def _replay(
    runner: LadderRunner,
    plugin: Plugin,
    parent: Plugin | None,
    episodes: Sequence[Recorded],
    tools: Mapping[str, ToolSpec],
) -> tuple[tuple[Replayed, ...], str | None]:
    before: JsonValue = (
        {"source": parent.source, "hooks": list[JsonValue](parent.hooks), **version_fields(parent)}
        if parent is not None
        else None
    )
    payload: dict[str, JsonValue] = {
        **_payload("replay", plugin),
        "parent": before,
        "episodes": _episodes(episodes, tools, plugin.hooks),
    }
    answered = runner.replay(payload)
    error = answered.get("error")
    return replayed(answered), str(error) if error else None


def climb(
    settings: Settings,
    store: EventStore,
    *,
    child: Bundle,
    runner: LadderRunner,
    tools: Mapping[str, ToolSpec],
    episodes: Sequence[Recorded] = (),
    parent: Bundle | None = None,
    clusters: Sequence[Cluster] = (),
    approved: frozenset[str] = frozenset(),
    in_round: bool = False,
    replay_tasks: frozenset[str] | None = None,
    round_id: str | None = None,
    suite_optional: bool = False,
) -> LadderResult:
    """Climb the plugin a bundle changes up rungs 1 to 5 (B109.2, B109.11), stopping at the
    first that fails, and record the climb as the system. In a round, the proposal's own rules
    (one plugin, its cluster, its kind; B109.1) are part of rung 1. The replay set is the
    recorded episodes on the cluster's tasks (`replay_tasks`, else the cited cluster's), the
    canaries the passing ones on other tasks; with none, a rung passes vacuously. Design note
    138 §4 (B138.29): with `suite_optional`, a plugin no people's suite names passes rung 2
    with a note, because a plugin the model has just named can have none."""
    before = parent or Bundle()
    names = changed(before, child)
    ids = {n: plugin_id(p) for n, p in _plugins(child).items()}
    if not names:
        return LadderResult(passed=True, reasons=("the bundle changes no plugin",), plugins=ids)
    name = names[0]
    found = child.plugins.get(name)
    if found is None:  # a removed plugin climbs nothing
        return LadderResult(passed=True, reasons=(f"{name} is removed",), plugins=ids)
    built = _plugin(name, found)
    progress = Climb(candidate=ids.get(name, ""))
    static = [
        *(proposal_problems(before, child, clusters, approved) if in_round else ()),
        *(
            (built.render(),)
            if isinstance(built, Problem)
            else tuple(p.render() for p in source_problems(built, frozenset(tools)))
        ),
    ]
    progress = climbed(
        progress, RungResult(rung="static", passed=not static, reasons=_kept(static))
    )
    if isinstance(built, Problem):
        return _result(progress, ids)
    store_plugin(settings, store, built)
    if static:
        return _recorded(store, built, name, progress, ids, round_id)
    if suite_optional and name not in all_suite_texts(settings):
        progress = climbed(
            progress,
            RungResult(
                rung="suite",
                passed=True,
                reasons=(
                    f"no people's suite names {name}: skipped inside the experiment (design "
                    "note 138 §4); a person's approval is still needed before it leaves it",
                ),
            ),
        )
    else:
        tested = run_plugin_suite(settings, store, built, runner, round_id)
        progress = climbed(
            progress,
            RungResult(
                rung="suite",
                passed=tested.passed,
                reasons=_kept((*tested.failures, *tested.problems)),
            ),
        )
        if not tested.passed:
            return _recorded(store, built, name, progress, ids, round_id)
    seed, inputs = sealed_settings(settings)
    effects: dict[str, JsonValue] = {name: spec.kind for name, spec in tools.items()}
    report, _ = runner.sealed(
        {**_payload("sealed", built), "seed": seed, "inputs": inputs, "effects": effects}
    )
    failing = [f"{c.name}: {c.detail}" for c in report.cases if not c.passed]
    sealed_ok = report.passed and report.outcome == "passed"
    progress = climbed(
        progress,
        RungResult(
            rung="sealed",
            passed=sealed_ok,
            reasons=_kept([*failing, *report.problems, *((report.error,) if report.error else ())]),
        ),
    )
    if not sealed_ok:
        return _recorded(store, built, name, progress, ids, round_id)
    cited = found.manifest.cluster
    cluster = next((c for c in clusters if cited is not None and c.id == cited.id), None)
    tasks = (
        replay_tasks if replay_tasks is not None else frozenset(cluster.tasks if cluster else ())
    )
    replay_set = [e for e in episodes if e.task in tasks][:REPLAY_EPISODES]
    canary_set = [e for e in episodes if e.passed and e.task not in tasks][:CANARY_EPISODES]
    old = before.plugins.get(name)
    parent_plugin = _plugin(name, old) if old is not None else None
    parent_built = parent_plugin if isinstance(parent_plugin, Plugin) else None
    replays, error = _replay(runner, built, parent_built, replay_set, tools)
    replay_rung = (
        RungResult(rung="replay", passed=False, reasons=(f"the replay failed: {error}",))
        if error
        else replay_divergences(replays, frozenset(found.manifest.predicts.fixes))
    )
    progress = climbed(progress, replay_rung)
    if not replay_rung.passed:
        return _recorded(store, built, name, progress, ids, round_id)
    canaries, error = _replay(runner, built, parent_built, canary_set, tools)
    canary_rung = (
        RungResult(rung="canary", passed=False, reasons=(f"the canaries failed: {error}",))
        if error
        else canary_failures(canaries)
    )
    progress = climbed(progress, canary_rung)
    return _recorded(store, built, name, progress, ids, round_id)


def _plugins(bundle: Bundle) -> dict[str, Plugin]:
    built = {n: _plugin(n, p) for n, p in bundle.plugins.items()}
    return {n: p for n, p in built.items() if isinstance(p, Plugin)}


def _result(progress: Climb, ids: Mapping[str, str]) -> LadderResult:
    passed = progress.passed
    return LadderResult(
        passed=passed,
        reasons=() if passed else (progress.outcome(),),
        rungs=progress.results,
        plugins=dict(ids),
    )


def _recorded(
    store: EventStore,
    plugin: Plugin,
    name: str,
    progress: Climb,
    ids: Mapping[str, str],
    round_id: str | None,
) -> LadderResult:
    """The climb's result, recorded as `PluginRungs` by the system (B109.2)."""
    store.append(
        PluginRungs(
            plugin=name,
            candidate=plugin_id(plugin),
            passed=progress.passed,
            rungs=tuple(
                RungRecord(rung=r.rung, passed=r.passed, reasons=r.reasons)
                for r in progress.results
            ),
            round=round_id,
        ),
        SYSTEM,
        datetime.now(UTC),
    )
    return _result(progress, ids)


def bundle_of(plugins: Sequence[Plugin]) -> Bundle:
    """The version 2 plugins of a profile as a bundle; version 1 plugins are not the coding
    agent's to change."""
    return Bundle(
        plugins={
            p.name: BundlePlugin(source=p.source, manifest=p.manifest)
            for p in plugins
            if p.manifest is not None
        }
    )


def round_evidence(
    record: RoundRecord, trajectories: ArchiveStore, tools: Mapping[str, ToolSpec]
) -> tuple[tuple[Recorded, ...], tuple[Cluster, ...]]:
    """What a round's own train episodes give the ladder (note 109 §2, §6): every recorded train
    episode to replay, and the clusters its failures form. Control computes them from its own
    record, never from the learner's word; selection episodes never enter either."""
    writes = frozenset(name for name, spec in tools.items() if spec.kind == "write")
    recorded: list[Recorded] = []
    failures: list[Failure] = []
    for episode in record.episodes():
        if episode.result.get("split") != "train":
            continue
        try:
            archive = trajectories.read(episode.trajectory)
        except StoreError:
            continue
        if archive is None:
            continue
        task = f"{archive.record.task.department}/{archive.record.task.id}"
        passed = episode.result.get("outcome") == "pass"
        episode_id = str(episode.result.get("episode_id", ""))
        recorded.append(
            Recorded(
                episode=episode_id,
                task=task,
                passed=passed,
                transcript=tuple(archive.record.transcript),
            )
        )
        # The learner mines the same episodes (note 109 §2): failed ones; a tampered or an
        # ungradable episode is the grader's or the environment's matter, not a weakness.
        if episode.result.get("outcome") != "fail":
            continue
        grade = archive.grade
        failures.append(
            failure_from(
                episode=episode_id,
                split="train",
                department=archive.record.task.department,
                task=archive.record.task.id,
                transcript=archive.record.transcript,
                termination=archive.record.termination or "",
                failed=[
                    c.name for c in (grade.verdict.checks if grade.verdict else ()) if not c.passed
                ],
                diff_paths=[c.path for c in grade.diff],
                writes=writes,
                handed_off=bool(episode.result.get("handed_off")),
            )
        )
    return tuple(recorded), clusters(failures)


def run_evidence(settings: Settings, run_id: str) -> tuple[Recorded, ...]:
    """Every graded train episode of a run as the ladder replays it, newest last; for a
    person's climb outside a round (`habitat plugin climb`)."""
    log = ensure_run(settings, run_id).read()
    starts = starts_of(log)
    trajectories = archive_store(settings, run_id)
    found: list[Recorded] = []
    for envelope in log:
        graded = envelope.payload
        if not isinstance(graded, EpisodeGraded):
            continue
        start = starts.get(envelope.seq)
        opened = start.payload if start is not None else None
        if not isinstance(opened, EpisodeStarted) or opened.split != "train":
            continue
        try:
            archive = trajectories.read(graded.trajectory)
        except StoreError:
            continue
        if archive is None:
            continue
        found.append(
            Recorded(
                episode=graded.episode_id,
                task=f"{graded.department}/{graded.task_id}",
                passed=graded.outcome == "pass",
                transcript=tuple(archive.record.transcript),
            )
        )
    return tuple(found)
