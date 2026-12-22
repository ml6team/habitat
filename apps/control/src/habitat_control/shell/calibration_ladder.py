"""The calibration ladder over the services (design note 145 §1, B145.3): a rung is played
on its profile, the ladder's record is read from the rungs' runs, and a comparison that names a
ladder registers only on the rung it picked.

**A rung** is a profile of the workspace. `habitat experiment <ladder> --profile <rung>` plays
the department's validation tasks at the spec's seeds with the agent on that profile, in the
quarantined run `exp-<ladder>-<rung>-s0`: the run records what it was to play
(`ExperimentStarted`, its `overrides.ladder` the tasks and seeds), then every episode, graded
by replay, in the backends' slots. A run started again reuses the episodes it graded. Judges
are off, as in every experiment's run.

**The record** is those runs: their logs and their episodes' archives, read without any
service. An episode's pass is its grade; whether its task's gold makes a write is the grader's
own report of the gold state against the episode's start (`gold_writes`). `--report` prints
the ladder's report from it, and a comparison's plan reads the same record.

The pure rules (the band, the pick, the report) are `habitat_core.calibration_ladder`.
"""

import dataclasses
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, cast

import httpx
import yaml
from habitat_core.calibration_ladder import (
    LadderEpisode,
    LadderSpec,
    RungResult,
    load_ladder_spec,
    pick_rung,
    render_ladder,
    rung_result,
)
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.comparison import ComparisonSpec, gold_writes
from habitat_core.events import Actor, ExperimentStarted, Log
from habitat_core.problems import Problem, Problems
from pydantic import JsonValue

from habitat_control.core.resume import graded_by_prefix, planned_prefix
from habitat_control.shell.gate import agent_tasks
from habitat_control.shell.lab import spec_file
from habitat_control.shell.pacing import Claim, episode_claim, run_paced, slot_pools
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    Settings,
    archive_store,
    ensure_run,
    event_store,
    manifest,
    run_episode,
)
from habitat_control.shell.services import Registry

LADDER: Final = Actor(kind="system", id="ladder")
EXPERIMENTS: Final = "experiments"
# What the rung's run records of its plan, under `ExperimentStarted.overrides`.
PLAN_KEY: Final = "ladder"
Progress = Callable[[str], None]
Client = Callable[[], httpx.Client]


def _silent(_: str) -> None:
    return None


class LadderRefusedError(Exception):
    """A rung is not played (design note 145): the settings' profile is no rung of the
    ladder, its department has no task to play, or its run was recorded for another spec."""


@dataclass(frozen=True, slots=True)
class LoadedLadder:
    name: str
    spec: LadderSpec
    digest: str


def load_ladder(settings: Settings, name: str) -> LoadedLadder | Problems:
    """The ladder's spec from `constitution/experiments/<name>.yaml`, its rungs checked
    against the workspace's profiles; or every problem naming its field."""
    file = f"{EXPERIMENTS}/{name}.yaml"
    path = spec_file(settings.root, settings.workspace.habitat.constitution, name)
    if not path.is_file():
        return (Problem(code="missing_file", message=f"no calibration ladder {name!r}", file=file),)
    found = load_ladder_spec(
        yaml.safe_load(path.read_text(encoding="utf-8")),
        file,
        profiles=settings.workspace.models.profiles,
    )
    if isinstance(found, tuple):
        return found
    digest = "sha256:" + sha256_hex(
        canonical_json({"kind": "spec", "body": found.model_dump(mode="json")})
    )
    return LoadedLadder(name=name, spec=found, digest=digest)


def ladder_run_name(name: str, rung: str) -> str:
    """The quarantined run of one rung, named as an experiment's arm (note 025)."""
    return f"exp-{name}-{rung}-s0"


def _play_name(run_id: str, task: str, seed: int) -> str:
    """The name every attempt of one of the rung's episodes shares (note 069)."""
    return "ladder-" + sha256_hex(canonical_json([run_id, task, str(seed)]))[:16]


def _started(log: Log, name: str, rung: str) -> ExperimentStarted | None:
    return next(
        (
            e.payload
            for e in log
            if isinstance(e.payload, ExperimentStarted)
            and (e.payload.experiment, e.payload.arm) == (name, rung)
        ),
        None,
    )


def _planned(started: ExperimentStarted) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """The tasks and seeds a rung's run recorded it was to play."""
    plan = started.overrides.get(PLAN_KEY)
    if not isinstance(plan, dict):
        return (), ()
    tasks, seeds = plan.get("tasks"), plan.get("seeds")
    return (
        tuple(str(t) for t in cast("list[object]", tasks)) if isinstance(tasks, list) else (),
        tuple(int(cast("int", s)) for s in cast("list[object]", seeds))
        if isinstance(seeds, list)
        else (),
    )


def _verdict(outcome: str) -> bool | None:
    return {"pass": True, "fail": False, "tamper": False}.get(outcome)


# --- The record -----------------------------------------------------------------------------


def rung_record(settings: Settings, loaded: LoadedLadder, rung: str) -> RungResult:
    """One rung's results from its run's log and archives; a rung never played has none."""
    run_id = ladder_run_name(loaded.name, rung)
    log = event_store(settings, run_id).read()
    started = _started(log, loaded.name, rung)
    if started is None or started.spec != loaded.digest:
        # A run recorded for another spec is not this ladder's record.
        return RungResult(rung=rung)
    tasks, seeds = _planned(started)
    trajectories = archive_store(settings, run_id)
    episodes: list[LadderEpisode] = []
    for task in tasks:
        for seed in seeds:
            digest = graded_by_prefix(log, _play_name(run_id, task, seed)).get(0)
            archive = trajectories.read(digest) if digest is not None else None
            if archive is None:
                continue
            episodes.append(
                LadderEpisode(
                    task_id=task,
                    seed=seed,
                    passed=_verdict(archive.grade.outcome),
                    write_required=gold_writes(archive.grade),
                )
            )
    return rung_result(rung, episodes, len(tasks) * len(seeds))


def ladder_results(settings: Settings, loaded: LoadedLadder) -> tuple[RungResult, ...]:
    return tuple(rung_record(settings, loaded, rung) for rung in loaded.spec.rungs)


def ladder_report(settings: Settings, loaded: LoadedLadder) -> str:
    """`--report`: the ladder's report from its rungs' runs; no service is called."""
    return render_ladder(loaded.name, loaded.spec, ladder_results(settings, loaded))


def ladder_plan(settings: Settings, loaded: LoadedLadder) -> tuple[str, ...]:
    """`--plan`: what playing the settings' profile as a rung would do; plays nothing."""
    spec = loaded.spec
    rung = settings.profile
    lines = [
        f"Calibration ladder `{loaded.name}`: agent {spec.agent}, department {spec.department}, "
        f"the {spec.split} split at seeds {', '.join(str(s) for s in spec.seeds)}; rungs "
        f"{', '.join(spec.rungs)}, smallest first",
        f"Spec digest {loaded.digest}",
    ]
    if rung not in spec.rungs:
        lines.append(f"refused: the profile `{rung}` is not a rung of this ladder")
    else:
        found = rung_record(settings, loaded, rung)
        lines.append(
            f"Rung `{rung}`: run {ladder_run_name(loaded.name, rung)}; "
            + (
                f"{found.played} of {found.expected} episodes played"
                if found.expected
                else f"every {spec.split} task of {spec.department} at {len(spec.seeds)} seeds, "
                "listed by the env runtime when it is played"
            )
        )
    lines.append("Nothing was played or recorded.")
    return tuple(lines)


# --- Playing a rung -------------------------------------------------------------------------


def play_rung(
    settings: Settings,
    services: Registry,
    loaded: LoadedLadder,
    *,
    client: Client | None = None,
    progress: Progress = _silent,
) -> RungResult:
    """Plays the rung the settings' profile is: every task of the department's split at every
    seed, once, in the backends' slots; an episode an earlier attempt graded is reused."""
    spec, rung = loaded.spec, settings.profile
    if rung not in spec.rungs:
        raise LadderRefusedError(
            f"the profile {rung!r} is not a rung of {loaded.name} ({', '.join(spec.rungs)})"
        )
    settings = dataclasses.replace(settings, judges=None)
    run_id = ladder_run_name(loaded.name, rung)
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))
    with connect() as http:
        listed = agent_tasks(http, services, manifest(settings, spec.agent), spec.split)
    tasks = tuple(task for department, task in listed if department == spec.department)
    if not tasks:
        raise LadderRefusedError(
            f"{spec.agent} has no {spec.split} task in {spec.department}: nothing to play"
        )
    store = ensure_run(settings, run_id)
    plan: dict[str, JsonValue] = {
        "tasks": list(tasks),
        "seeds": list(spec.seeds),
        "split": spec.split,
    }
    started = ExperimentStarted(
        experiment=loaded.name, arm=rung, seed=0, spec=loaded.digest, overrides={PLAN_KEY: plan}
    )
    store.append_due(
        lambda log: (
            () if any(isinstance(e.payload, ExperimentStarted) for e in log) else (started,)
        ),
        LADDER,
        datetime.now(UTC),
    )
    recorded = _started(store.read(), loaded.name, rung)
    if recorded is None or recorded.spec != loaded.digest or _planned(recorded)[0] != tasks:
        raise LadderRefusedError(
            f"run {run_id} was recorded for another spec or task list: a rung is played once "
            "under one spec; archive the run, or name the ladder anew"
        )
    log = store.read()
    plays = [(task, seed, _play_name(run_id, task, seed)) for task in tasks for seed in spec.seeds]
    missing = [p for p in plays if graded_by_prefix(log, p[2]).get(0) is None]
    if len(missing) < len(plays):
        progress(f"{len(plays) - len(missing)} of {len(plays)} episodes already ran; reusing them")

    def one(play: tuple[str, int, str]) -> tuple[None, int, int]:
        task, seed, name = play
        finished = retrying(
            lambda: run_episode(
                settings, services, department=spec.department, task_id=task, agent=spec.agent,
                seed=seed, run_id=run_id, client=client, with_baselines=False, quarantined=True,
                episode_id=planned_prefix(name, 0) + uuid.uuid4().hex[:8],
            ),
            notify=progress,
        )  # fmt: skip
        progress(f"{rung}: {task} seed {seed}: {finished.report.outcome}")
        usage = finished.summary.usage if finished.summary else ()
        return None, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

    def claim(_: tuple[str, int, str]) -> Claim:
        return episode_claim(settings.workspace, settings.profile, spec.agent)

    run_paced(missing, one, slot_pools(settings.workspace), claim)
    return rung_record(settings, loaded, rung)


# --- A comparison that names a ladder -------------------------------------------------------


def ladder_refusals(settings: Settings, spec: ComparisonSpec, file: str, profile: str) -> Problems:
    """B145.3: what the ladder a comparison names refuses of it. The ladder must be for the
    comparison's agent and department; its record must name a rung, else nothing is
    registered and the refusal says which rung came nearest; and the run's profile must be
    that rung. A spec that names no ladder is refused nothing."""
    if spec.ladder is None:
        return ()

    def problem(message: str, path: str = "ladder") -> Problem:
        return Problem(code="invalid_experiment", message=message, file=file, path=path)

    loaded = load_ladder(settings, spec.ladder)
    if isinstance(loaded, tuple):
        return tuple(
            problem(f"the calibration ladder {spec.ladder!r}: {p.render()}") for p in loaded
        )
    if (loaded.spec.agent, loaded.spec.department) != (spec.agent, spec.department):
        return (
            problem(
                f"the calibration ladder {spec.ladder!r} is for {loaded.spec.agent} in "
                f"{loaded.spec.department}, the spec for {spec.agent} in {spec.department}"
            ),
        )
    pick = pick_rung(loaded.spec, ladder_results(settings, loaded))
    how = (
        f"play its rungs (habitat experiment {spec.ladder} --profile <rung>) and read its "
        f"report (habitat experiment {spec.ladder} --report)"
    )
    if pick.picked is None:
        return (
            problem(
                f"the calibration ladder {spec.ladder!r} names no rung, so the run is not "
                f"registered: {pick.why}; {how} (design note 145, B145.3)"
            ),
        )
    if pick.picked != profile:
        return (
            problem(
                f"the calibration ladder {spec.ladder!r} picked the rung {pick.picked!r}, and "
                f"the run is on {profile!r}: the proof run registers on the rung its ladder "
                "picked (design note 145, B145.3)",
                "profile",
            ),
        )
    return ()
