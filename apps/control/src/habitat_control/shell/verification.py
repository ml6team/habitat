"""The verification map in control (design note 145 §3): the policy's loader and its check for
`habitat validate`, and a run's report, read from its log and its episodes' archives and
stored as the run's `verification-map` report in JSON and Markdown (on the file store,
`verification-map.json` and `.md` beside the log, as before). Design note 150 §8 and §9
(B150.42): the log, the archives and the report are the store's that `HABITAT_STORE` names,
never the data directory's files; where the workspace has a policy, a learning loop's end
stores its run's map through the `Reports` port (`record_map`).

The policy is human-owned (`constitution/verification.yaml`); no learner reads it or the map
(B145.20): neither is mounted into the learn service, served by a round's job API, or put in a
learner's prompt, and `habitat_core.verification.learner_request` refuses an optimiser that
asks for either.
"""

import json
from collections.abc import Callable
from pathlib import Path

import yaml
from habitat_core.episodes import EpisodeArchive
from habitat_core.events import EpisodeGraded, Log
from habitat_core.gate import GatePolicy
from habitat_core.problems import Problem, Problems
from habitat_core.tool_grants import TOOL_LOCK_FILE, ToolLock
from habitat_core.verification import (
    MAP_JSON,
    VERIFICATION_FILE,
    graded_checks,
    policy_problems,
    render_map,
    run_facts,
    verification_map,
)
from habitat_core.verification_types import VerificationMap, VerificationPolicy
from pydantic import ValidationError

from habitat_control.ports import Reports, Stores
from habitat_control.shell.store import StoreError
from habitat_control.shell.stores import run_archives, run_at

GATE_FILE = "gate.yaml"


class VerificationError(Exception):
    """The policy, the run or its archives cannot give a map; the message says why."""


def _yaml(path: Path) -> object:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise VerificationError(f"{path.name}: {error}") from error


def load_policy(constitution: Path) -> VerificationPolicy | None:
    """`constitution/verification.yaml`, or none when the workspace has no such file."""
    path = constitution / VERIFICATION_FILE
    if not path.is_file():
        return None
    try:
        return VerificationPolicy.model_validate(_yaml(path))
    except ValidationError as error:
        details = "; ".join(
            f"{'.'.join(str(p) for p in item['loc'])}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        )
        raise VerificationError(f"{VERIFICATION_FILE}: {details}") from error


def locked_tools(constitution: Path) -> dict[str, tuple[str, ...]] | None:
    """Each department's agent-side tools from `tools.lock.json`; none without the lock."""
    path = constitution / TOOL_LOCK_FILE
    if not path.is_file():
        return None
    try:
        lock = ToolLock.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise VerificationError(f"{TOOL_LOCK_FILE}: {error}") from error
    return dict(lock.departments)


def validation(constitution: Path) -> tuple[str, Problems]:
    """B145.19, for `habitat validate`: the stage's line and its problems. A workspace without
    the file validates as before; a policy is checked against the tool lock, every tool of
    every department needing a decision kind and a risk class."""
    try:
        policy = load_policy(constitution)
        if policy is None:
            return f"ok    verification (no {VERIFICATION_FILE}: no verification map)", ()
        tools = locked_tools(constitution)
    except VerificationError as error:
        return "FAIL  verification", (Problem(code="verification", message=str(error)),)
    if tools is None:
        missing = Problem(
            code="verification",
            message=f"no {TOOL_LOCK_FILE} to check {VERIFICATION_FILE} against: "
            "run `habitat tools lock`",
            file=VERIFICATION_FILE,
        )
        return "FAIL  verification", (missing,)
    problems = policy_problems(policy, tools)
    if problems:
        return "FAIL  verification", problems
    mapped = sum(len(d.tools) for d in policy.departments.values())
    return f"ok    verification: {mapped} tools mapped to a decision kind and a risk class", ()


def gate_confidence(constitution: Path) -> float:
    """The gate's confidence (`gate.yaml`), the level of the map's bounds."""
    path = constitution / GATE_FILE
    if not path.is_file():
        return GatePolicy(version=0).confidence
    try:
        return GatePolicy.model_validate(_yaml(path)).confidence
    except ValidationError as error:
        raise VerificationError(f"{GATE_FILE}: {error}") from error


ArchiveOf = Callable[[str], EpisodeArchive | None]


def _archives(read: ArchiveOf, log: Log) -> dict[str, EpisodeArchive]:
    found: dict[str, EpisodeArchive] = {}
    for envelope in log:
        if not isinstance(envelope.payload, EpisodeGraded):
            continue
        digest = envelope.payload.trajectory
        try:
            archive = read(digest)
        except StoreError as error:
            raise VerificationError(str(error)) from error
        if archive is not None:
            found[digest] = archive
    return found


def log_map(
    log: Log, read: ArchiveOf, policy: VerificationPolicy, *, run: str, confidence: float
) -> VerificationMap:
    """A run's map from its log and its episodes' archives, wherever they are stored: `read`
    answers an archive by its digest."""
    recorded, experiment, synthetic = run_facts(log)
    try:
        checks = graded_checks(log, _archives(read, log), policy)
        return verification_map(
            checks,
            policy,
            run=recorded or run,
            confidence=confidence,
            experiment=experiment,
            synthetic=synthetic,
        )
    except ValueError as error:
        raise VerificationError(str(error)) from error


def stored_run_map(stores: Stores, run: str, constitution: Path) -> VerificationMap:
    """A recorded run's map, from its log and its archives in the store, under the
    workspace's policy."""
    policy = load_policy(constitution)
    if policy is None:
        raise VerificationError(
            f"the workspace has no {VERIFICATION_FILE}: a person writes one first"
        )
    found = stores.runs.log(run)
    if found is None:
        raise VerificationError(f"no run {run} with an event log on record")
    try:
        log = found.read()
    except StoreError as error:
        raise VerificationError(str(error)) from error
    return log_map(
        log,
        run_archives(stores, run).read,
        policy,
        run=run,
        confidence=gate_confidence(constitution),
    )


def run_map(run_dir: Path, constitution: Path) -> VerificationMap:
    """`stored_run_map` of the run at `run_dir`, the address of a run of the store."""
    stores, run = run_at(run_dir)
    return stored_run_map(stores, run, constitution)


def map_json(found: VerificationMap) -> str:
    """The map as the contract's JSON, as it is stored and as `write_report` writes it."""
    return json.dumps(found.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def record_map(
    reports: Reports, run: str, log: Log, read: ArchiveOf, constitution: Path
) -> VerificationMap | None:
    """Design note 150 §9 (B150.42): the run's verification map, stored through the `Reports`
    port, where the workspace has a policy; nothing is computed or stored without one. The
    map decides nothing, and no learner reads it (B145.20)."""
    policy = load_policy(constitution)
    if policy is None:
        return None
    found = log_map(log, read, policy, run=run, confidence=gate_confidence(constitution))
    reports.put(run, "verification-map", "json", map_json(found))
    return found


def write_report(reports: Reports, run: str, found: VerificationMap) -> None:
    """The run's `verification-map` report: the map as the contract's JSON, and as Markdown
    (on the file store `<run>/verification-map.json` and `.md`, as before)."""
    reports.put(run, "verification-map", "json", map_json(found))
    reports.put(run, "verification-map", "md", render_map(found))


def run_verification_map(stores: Stores, name: str) -> VerificationMap | None:
    """A run's stored map by name, only for a run of the record (as B055.20): the name is
    looked up among the runs, never joined to a path; none without one or when it does not
    read as one."""
    if stores.runs.log(name) is None:
        return None
    body = stores.reports.get(name, "verification-map", "json")
    if body is None:
        return None
    try:
        return VerificationMap.model_validate_json(body)
    except ValidationError:
        return None


def read_map(run_dir: Path) -> VerificationMap | None:
    """The map written beside a log a person named (`habitat replay <log>`); none when it has
    none or it does not read as one. A run of the store is read by `run_verification_map`."""
    path = run_dir / MAP_JSON
    if not path.is_file():
        return None
    try:
        return VerificationMap.model_validate_json(path.read_text(encoding="utf-8"))
    except ValidationError:
        return None
