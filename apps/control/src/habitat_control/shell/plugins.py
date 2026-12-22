"""Plugins in control: the constitution's suites, tests through the sandbox runner, the plugins
a profile may run, failure traces and a person's approval (design notes 051 to 053).

Control never executes plugin code. It reads the suites people wrote, asks the sandbox runner
to test a candidate, and records what the runner reported, as the system; it resolves a
profile's plugin artefacts before an episode and refuses any a person has not approved
outside a code round.
"""

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx
from habitat_core import plugin_rules
from habitat_core.domain import ToolSpec
from habitat_core.events import (
    Actor,
    PluginApproved,
    PluginProposed,
    PluginTested,
)
from habitat_core.harness import HarnessProfile
from habitat_core.plugin_kinds import Manifest
from habitat_core.plugins import (
    Plugin,
    PluginRegistry,
    Standing,
    SuiteReport,
    plugin_clearance_problems,
    plugin_from_source,
    plugin_id,
    plugin_registry,
    plugin_row,
    plugin_tested,
    short,
    source_problems,
    standings,
)
from habitat_core.problems import Problem
from pydantic import JsonValue, ValidationError

from habitat_control.core.registry import plugin_registration
from habitat_control.ports import EventStore
from habitat_control.shell.artefacts import get_plugin, put_plugin
from habitat_control.shell.people import load_routing, raise_due, request_on
from habitat_control.shell.runner import (
    SYSTEM,
    CandidateRefusedError,
    EpisodeError,
    Settings,
    artefact_store,
    ensure_run,
)
from habitat_control.shell.services import Registry

SUITES_DIR = "plugins"
SEEDS_DIR = "plugins"
MANIFEST_SUFFIX = ".manifest.json"
NO_RUNTIME = "none"
SEED_ROUND = "seed"
TEST_TIMEOUT = httpx.Timeout(connect=10, read=120, write=60, pool=10)


class PluginRefusedError(CandidateRefusedError):
    """Control will not test, run or approve this plugin; nothing was recorded."""


# --- The workspace: seeds and suites ---------------------------------------------------------


def suites_path(settings: Settings) -> Path:
    """`constitution/plugins/`: the suites people own; the system only reads them."""
    return settings.root / settings.workspace.habitat.constitution / SUITES_DIR


def suite_files(settings: Settings, name: str) -> dict[str, bytes]:
    folder = suites_path(settings) / name
    if not folder.is_dir():
        return {}
    return {path.name: path.read_bytes() for path in sorted(folder.glob("*.feature"))}


def suite_texts(settings: Settings, name: str) -> dict[str, str]:
    return {file: text.decode("utf-8") for file, text in suite_files(settings, name).items()}


def seed_names(settings: Settings) -> tuple[str, ...]:
    folder = settings.root / SEEDS_DIR
    return tuple(sorted(path.stem for path in folder.glob("*.py"))) if folder.is_dir() else ()


def seed_manifest(settings: Settings, name: str) -> Manifest | None:
    """A version 2 seed's manifest, `plugins/<name>.manifest.json` (note 108); none for a
    version 1 seed."""
    path = settings.root / SEEDS_DIR / f"{name}{MANIFEST_SUFFIX}"
    if not path.is_file():
        return None
    try:
        return Manifest.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise PluginRefusedError(f"{path.name} is not a plugin manifest: {error}") from error


def seed_plugin(settings: Settings, name: str) -> Plugin:
    """The workspace's seed of a plugin: `plugins/<name>.py` (note 051), with its manifest
    beside it for a version 2 plugin (note 108)."""
    path = settings.root / SEEDS_DIR / f"{name}.py"
    if not path.is_file():
        raise PluginRefusedError(f"the workspace has no seed for the plugin {name} ({path.name})")
    found = plugin_from_source(
        name, path.read_text(encoding="utf-8"), seed_manifest(settings, name)
    )
    if isinstance(found, Problem):
        raise PluginRefusedError(found.render())
    return found


def all_suite_texts(settings: Settings) -> dict[str, str]:
    """Every plugin's suite, by name, its feature files joined: what the coding agent reads of
    the people's suites (note 109 §5); public, unlike the sealed properties."""
    folder = suites_path(settings)
    if not folder.is_dir():
        return {}
    return {
        path.name: "\n\n".join(suite_texts(settings, path.name).values())
        for path in sorted(folder.iterdir())
        if path.is_dir() and suite_files(settings, path.name)
    }


# --- The registry ---------------------------------------------------------------------------


def store_plugin(
    settings: Settings, store: EventStore, plugin: Plugin, parents: tuple[str, ...] = ()
) -> str:
    """Put the plugin in the artefact store and register it in the run, once."""
    found = put_plugin(artefact_store(settings), plugin)
    event = plugin_registration(store.read(), plugin, parents)
    if event is not None:
        store.append(event, SYSTEM, datetime.now(UTC))
    return found


def propose_plugin(
    settings: Settings,
    store: EventStore,
    plugin: Plugin,
    *,
    parent: str | None,
    improver: str,
    round_id: str,
    actor: Actor,
    agent: str | None = None,
) -> str:
    """Register a plugin candidate and record who put it forward (note 053)."""
    found = store_plugin(settings, store, plugin, (parent,) if parent else ())
    store.append(
        PluginProposed(
            plugin=plugin.name, candidate=found, parent=parent, improver=improver,
            round=round_id, agent=agent,
        ),
        actor,
        datetime.now(UTC),
    )  # fmt: skip
    return found


def ensure_seed(settings: Settings, store: EventStore, name: str) -> Plugin:
    """The workspace's seed, registered and proposed by the system the first time a run needs
    a plugin of that name. It is not approved: only a person approves (note 053)."""
    seed = seed_plugin(settings, name)
    row = plugin_row(plugin_registry(store.read()), plugin_id(seed))
    if row is None or not row.improver:
        propose_plugin(
            settings, store, seed, parent=None, improver="seed", round_id=SEED_ROUND,
            actor=SYSTEM,
        )  # fmt: skip
    return seed


def stored_plugin(settings: Settings, artefact: str) -> Plugin:
    return get_plugin(artefact_store(settings), artefact)


def run_plugins(store: EventStore) -> PluginRegistry:
    return plugin_registry(store.read())


def plugin_standings(store: EventStore) -> dict[str, Standing]:
    return standings(run_plugins(store))


def resolve_plugins(
    settings: Settings, store: EventStore, profile: HarnessProfile | None, *, quarantined: bool
) -> tuple[Plugin, ...]:
    """The plugin artefacts a profile names, cleared for this episode (B053.4, B053.5): a
    person approved each, or, in a quarantined round, each passed its suite."""
    if profile is None or not profile.settings.plugins:
        return ()
    refused = plugin_clearance_problems(
        profile.settings.plugins, {}, plugin_standings(store), quarantined=quarantined
    )
    if refused:
        raise PluginRefusedError("; ".join(refused))
    found = load_plugins(settings, profile)
    if quarantined:
        # Note 109 §6: a version 2 plugin runs in a round's episodes once it climbed every
        # offline rung (or a person approved it).
        registry = run_plugins(store)
        unclimbed = [
            p.name
            for p in found
            if p.version == 2
            and (row := plugin_row(registry, plugin_id(p))) is not None
            and row.standing != "approved"
            and row.ladder is not True
        ]
        if unclimbed:
            raise PluginRefusedError(
                f"the plugins {', '.join(unclimbed)} have not climbed the ladder in this run"
            )
    return found


def load_plugins(settings: Settings, profile: HarnessProfile | None) -> tuple[Plugin, ...]:
    """The plugin artefacts a profile names, from the store (an active profile's are approved
    already, so town days load them without a run's standings)."""
    if profile is None:
        return ()
    found: list[Plugin] = []
    for name, artefact in sorted(profile.settings.plugins.items()):
        plugin = stored_plugin(settings, artefact)
        if plugin.name != name:
            raise PluginRefusedError(
                f"the profile names {short(artefact)} as {name}, not {plugin.name}"
            )
        found.append(plugin)
    return tuple(found)


# --- Tests through the sandbox runner (note 052) --------------------------------------------


def version_fields(plugin: Plugin) -> dict[str, JsonValue]:
    """What a version 2 plugin's payload adds: its protocol and manifest (note 108); nothing
    for version 1, whose payloads stay as they were."""
    if plugin.manifest is None:
        return {}
    return {"protocol": plugin.protocol, "manifest": plugin.manifest.model_dump(mode="json")}


class SuiteRunner(Protocol):
    def test(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]:
        """The suite runner's report and the runtime it ran under."""
        ...


class RunnerSuites:
    """The sandbox runner's `POST /call/plugin` with the `test` operation."""

    def __init__(self, url: str, client: Callable[[], httpx.Client] | None = None) -> None:
        self.url = url.rstrip("/")
        self.connect = client or (lambda: httpx.Client(timeout=TEST_TIMEOUT))

    def test(self, payload: Mapping[str, JsonValue]) -> tuple[SuiteReport, str]:
        try:
            with self.connect() as http:
                response = http.post(f"{self.url}/call/plugin", content=json.dumps(payload))
        except httpx.HTTPError as error:
            raise PluginRefusedError(
                f"the sandbox runner is unreachable: {type(error).__name__}"
            ) from error
        runtime = response.headers.get("habitat-sandbox-runtime", "unknown")
        if response.status_code == 200:
            try:
                return SuiteReport.model_validate_json(response.content), runtime
            except ValidationError as error:
                raise PluginRefusedError(
                    f"the sandbox runner's report is malformed: {error}"
                ) from error
        outcome = response.headers.get("habitat-sandbox-outcome", str(response.status_code))
        kind = outcome if outcome in ("timeout", "violation") else "error"
        report = SuiteReport(outcome=kind, passed=False, error=f"sandbox {outcome}")  # type: ignore[arg-type]
        return report, runtime


def runner_url(services: Registry) -> str:
    service = services.services.get("sandbox")
    if service is None:
        raise PluginRefusedError(
            "no sandbox runner: plugins are tested only in the sandbox; start it with "
            "`habitat up --workspace ...`"
        )
    return service.url


def runner_for(services: Registry, client: Callable[[], httpx.Client] | None = None) -> SuiteRunner:
    return RunnerSuites(runner_url(services), client)


def run_plugin_suite(
    settings: Settings,
    store: EventStore,
    plugin: Plugin,
    runner: SuiteRunner | None,
    round_id: str | None = None,
) -> PluginTested:
    """Test a plugin against its constitution suite in the sandbox and record the result as
    the system (B052.3, B052.5): no suite, no test; source the rules refuse is recorded as
    refused without a sandbox call; a report on another suite is refused."""
    files = suite_files(settings, plugin.name)
    if not files:
        raise PluginRefusedError(
            f"no suite for the plugin {plugin.name} in constitution/{SUITES_DIR}/{plugin.name}/: "
            "a person writes the suite first"
        )
    expected = plugin_rules.suite_digest(files)
    problems = source_problems(plugin)
    if problems:
        report = SuiteReport(
            suite=expected,
            outcome="refused",
            passed=False,
            problems=tuple(problem.render() for problem in problems),
        )
        runtime = NO_RUNTIME
    else:
        if runner is None:
            raise PluginRefusedError("no sandbox runner: plugins are tested only in the sandbox")
        payload: dict[str, JsonValue] = {
            "op": "test",
            "plugin": plugin.name,
            "source": plugin.source,
            "hooks": list(plugin.hooks),
            **version_fields(plugin),
        }
        report, runtime = runner.test(payload)
        if report.suite and report.suite != expected:
            raise PluginRefusedError(
                f"the sandbox runner ran another suite ({short(report.suite)}) than the "
                f"constitution's ({short(expected)}): start it with `habitat up` on this workspace"
            )
        if not report.suite and report.outcome in ("refused", "passed", "failed"):
            raise PluginRefusedError(
                f"the sandbox runner holds no suite for {plugin.name}: {report.error or 'none'}; "
                "start it with `habitat up` on this workspace"
            )
        # A container that timed out or was killed wrote no report: the candidate failed the
        # suite it was given, which is the constitution's.
        report = report.model_copy(update={"suite": expected})
    store_plugin(settings, store, plugin)
    event = plugin_tested(plugin, report, runtime, round_id)
    store.append(event, SYSTEM, datetime.now(UTC))
    # Note 061: a plugin that passed its suite waits for a real person's approval.
    raise_due(store, load_routing(settings.root / settings.workspace.habitat.constitution))
    return event


# --- Failure traces (note 052) ---------------------------------------------------------------


def department_tools(
    services: Registry, client: Callable[[], httpx.Client]
) -> dict[str, dict[str, ToolSpec]]:
    with client() as http:
        response = http.get(f"{services.services['env'].url}/departments")
    if response.status_code >= 400:
        raise EpisodeError(f"listing departments failed: {response.text[:200]}")
    found: dict[str, dict[str, ToolSpec]] = {}
    for department in response.json():
        tools = [ToolSpec.model_validate(t) for t in department.get("tools", [])]
        found[str(department["id"])] = {tool.name: tool for tool in tools}
    return found


# --- Approval (note 053) ---------------------------------------------------------------------


def approve_plugin(
    settings: Settings, run_id: str, artefact: str, person: Actor, reason: str
) -> PluginApproved:
    """A person approves a plugin on a passing test of the constitution's current suite
    (B053.6); otherwise nothing is recorded and the error says what to do."""
    store = ensure_run(settings, run_id)
    row = plugin_row(run_plugins(store), artefact)
    if row is None:
        raise PluginRefusedError(f"{short(artefact)} is not a plugin in run {run_id}")
    if row.approval is not None:
        raise PluginRefusedError(f"{short(artefact)} is approved already (seq {row.approval.seq})")
    current = plugin_rules.suite_digest(suite_files(settings, row.name))
    passing = [test for test in row.tests if test.passed]
    if not passing:
        raise PluginRefusedError(
            f"{row.name} {short(artefact)} has no passing test: test it first "
            f"(habitat plugin test {short(artefact)})"
        )
    on_current = [test for test in passing if test.suite == current]
    if not on_current:
        raise PluginRefusedError(
            f"{row.name} {short(artefact)} passed only on another suite than the constitution's "
            f"now ({short(current)}): test it again (habitat plugin test {short(artefact)})"
        )
    event = PluginApproved(
        plugin=row.name, candidate=artefact, test=on_current[-1].seq, reason=reason,
        request=request_on(store.read(), "plugin", artefact),
    )  # fmt: skip
    store.append(event, person, datetime.now(UTC))
    return event
