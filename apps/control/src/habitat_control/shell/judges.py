"""Judges in control (design notes 079 to 081): the rubrics from the workspace, the judge host
from `HABITAT_JUDGES`, judges for the grader's sealed runs, and judging recorded episodes.

The host is a deployment setting: `scripted:<file>` answers from a fixture file (tests and
offline runs), `langfuse` runs Langfuse's evaluators through `evalsync`, `genai_eval` the Gen
AI evaluation service adapter, each in its own environment as a subprocess with the request
on stdin. Unset or `off`, nothing is judged. Whatever the host, control records the scores:
it is the log's single writer.
"""

import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import httpx
import yaml
from habitat_core.domain import ModelEndpoint
from habitat_core.events import EvaluationScored, JudgeHost, Log
from habitat_core.gate import JudgeCalibration
from habitat_core.gateway import resolve_routes
from habitat_core.judging import (
    COMPLETION,
    JUDGES_DIR,
    EpisodeScores,
    GenAITarget,
    JudgeAnswers,
    JudgeBatch,
    JudgeRubrics,
    JudgeView,
    LangfuseTarget,
    ScriptedAnswers,
    SealedJudges,
    calibration,
    judge_view,
    load_rubrics,
    rubric_digest,
    scored_event,
    scripted_scores,
    task_splits,
    unjudged,
    unscored,
)
from habitat_core.problems import Problem, Problems
from habitat_core.workspace import Workspace
from pydantic import ValidationError

from habitat_control.shell import services as supervisor
from habitat_control.shell.runner import (
    SYSTEM,
    EpisodeError,
    Settings,
    archive_store,
    event_store,
)
from habitat_control.shell.services import Registry

JUDGES_ENV = "HABITAT_JUDGES"
LANGFUSE_URL_ENV = "LANGFUSE_URL"
LANGFUSE_PUBLIC_ENV = "LANGFUSE_PUBLIC_KEY"
LANGFUSE_SECRET_ENV = "LANGFUSE_SECRET_KEY"
WAIT_ENV = "HABITAT_JUDGE_WAIT"
GENAI_PROJECT_ENV = "HABITAT_GENAI_PROJECT"
GENAI_LOCATION_ENV = "HABITAT_GENAI_LOCATION"
# Where each live host's process lives: (project directory, module).
HOST_APPS: dict[JudgeHost, tuple[str, str]] = {
    "langfuse": ("evalsync", "habitat_evalsync"),
    "genai_eval": ("evalsync-genai", "habitat_evalsync_genai"),
}
# Note 097: where an image holds a host app's own environment, the variable naming its
# interpreter (control's image holds evalsync's; the Gen AI adapter's waits for M2b).
HOST_PYTHON_ENV: dict[JudgeHost, str] = {
    "langfuse": "HABITAT_EVALSYNC_PYTHON",
    "genai_eval": "HABITAT_EVALSYNC_GENAI_PYTHON",
}


class JudgesError(Exception):
    """A judge host that cannot be set up, or rubrics that do not validate."""


class Judges(Protocol):
    """A judge host: the rubrics it judges with and how it judges episodes."""

    @property
    def host(self) -> JudgeHost: ...

    @property
    def rubrics(self) -> JudgeRubrics: ...

    def judge(self, views: Sequence[JudgeView]) -> JudgeAnswers: ...


# --- Rubrics -----------------------------------------------------------------------------------


def rubrics_dir(root: Path, workspace: Workspace) -> Path:
    return root / workspace.habitat.constitution / JUDGES_DIR


def read_rubrics(root: Path, workspace: Workspace) -> JudgeRubrics | Problems | None:
    """The workspace's rubrics; none when it has no judges directory (nothing is judged)."""
    directory = rubrics_dir(root, workspace)
    if not directory.is_dir():
        return None
    files: dict[str, object] = {}
    problems: list[Problem] = []
    for path in sorted(directory.glob("*.yaml")):
        try:
            files[path.name] = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            problems.append(
                Problem(code="invalid_yaml", message=str(error)[:200], file=f"judges/{path.name}")
            )
    found = load_rubrics(files, workspace.models.roles)
    if problems:
        return (*problems, *(found if isinstance(found, tuple) else ()))
    return found


def check_lines(root: Path, workspace: Workspace) -> tuple[bool, tuple[str, ...]]:
    """`habitat judges check`, and its stage in `habitat validate` (B079.2)."""
    found = read_rubrics(root, workspace)
    if found is None:
        return True, ("ok    judges (none: no constitution/judges/, nothing is judged)",)
    if isinstance(found, tuple):
        return False, (*(p.render() for p in found), "FAIL  judges")
    names = ", ".join(r.name for r in found.rubrics)
    return True, (f"ok    judges ({names})",)


def _rubrics(root: Path, workspace: Workspace) -> JudgeRubrics:
    found = read_rubrics(root, workspace)
    if found is None:
        raise JudgesError("the workspace has no constitution/judges/: nothing to judge with")
    if isinstance(found, tuple):
        raise JudgesError("; ".join(p.render() for p in found))
    return found


# --- Hosts -------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ScriptedJudges:
    """Host `scripted`: Habitat's request and verdict, answers from a fixture file."""

    rubrics: JudgeRubrics
    answers: ScriptedAnswers
    host: JudgeHost = "scripted"

    def judge(self, views: Sequence[JudgeView]) -> JudgeAnswers:
        return JudgeAnswers(
            episodes=tuple(
                EpisodeScores(
                    episode_id=v.episode_id, scores=scripted_scores(self.answers, self.rubrics, v)
                )
                for v in views
            )
        )


# A host's process: (command, request on stdin) -> the last line it printed.
Runner = Callable[[str, str], str]


@dataclass(frozen=True, slots=True)
class ProcessJudges:
    """Hosts `langfuse` and `genai_eval`: their app in its own environment (note 080)."""

    rubrics: JudgeRubrics
    host: JudgeHost
    run: Runner
    langfuse: LangfuseTarget | None = None
    genai: GenAITarget | None = None
    # `judge` sends the episodes and waits for their scores; `pull` only reads (note 080).
    command: str = "judge"

    def batch(self, views: Sequence[JudgeView]) -> JudgeBatch:
        return JudgeBatch(
            rubrics=self.rubrics, views=tuple(views), langfuse=self.langfuse, genai=self.genai
        )

    def judge(self, views: Sequence[JudgeView]) -> JudgeAnswers:
        try:
            return JudgeAnswers.model_validate_json(
                self.run(self.command, self.batch(views).model_dump_json())
            )
        except (JudgesError, ValidationError) as error:
            reason = f"the {self.host} host failed: {str(error)[:200]}"
            return JudgeAnswers(
                episodes=tuple(
                    EpisodeScores(
                        episode_id=v.episode_id,
                        scores=tuple(unscored(r, self.host, reason) for r in self.rubrics.rubrics),
                    )
                    for v in views
                )
            )


def host_command(
    host: JudgeHost, command: str, environ: Mapping[str, str], root: Callable[[], Path]
) -> tuple[str, ...]:
    """How a live host's app is started (note 097): in control's image, the interpreter of the
    app's own environment the image names (`HABITAT_EVALSYNC_PYTHON`); natively, `uv run` in
    the checkout's project, as before (note 080)."""
    project, module = HOST_APPS[host]
    python = environ.get(HOST_PYTHON_ENV[host])
    if python:
        return (python, "-I", "-m", module, command)
    return (
        "uv", "run", "--frozen", "--project", str(root() / "apps" / project),
        "python", "-m", module, command,
    )  # fmt: skip


def app_runner(host: JudgeHost) -> Runner:
    """`python -m <module> <command>` in the host app's own environment."""
    _, module = HOST_APPS[host]

    def run(command: str, stdin: str) -> str:
        env = {
            **{k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"},
            "PYTHON_DOTENV_DISABLED": "1",
        }
        argv = list(host_command(host, command, os.environ, supervisor.repo_root))
        finished = subprocess.run(
            argv, input=stdin, stdout=subprocess.PIPE, text=True, env=env, check=False
        )
        if finished.returncode != 0:
            raise JudgesError(f"{module} {command} exited with {finished.returncode}")
        lines = [line for line in finished.stdout.splitlines() if line.strip()]
        if not lines:
            raise JudgesError(f"{module} {command} wrote no result")
        return lines[-1]

    return run


def load_scripted(path: Path) -> ScriptedAnswers:
    try:
        return ScriptedAnswers.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError, ValidationError) as error:
        raise JudgesError(f"scripted judges {path}: {str(error)[:300]}") from error


def langfuse_target(
    environ: Mapping[str, str], keys: Mapping[str, str] | None = None
) -> LangfuseTarget:
    public, secret = environ.get(LANGFUSE_PUBLIC_ENV), environ.get(LANGFUSE_SECRET_ENV)
    if not public or not secret:
        raise JudgesError(
            f"the langfuse host needs {LANGFUSE_PUBLIC_ENV} and {LANGFUSE_SECRET_ENV}"
        )
    return LangfuseTarget(
        url=environ.get(LANGFUSE_URL_ENV, "http://localhost:3100"),
        public_key=public,
        secret_key=secret,
        judge_keys={role: key for role, key in (keys or {}).items() if role.startswith("judge.")},
        wait_seconds=float(environ.get(WAIT_ENV, "120")),
    )


def genai_target(
    rubrics: JudgeRubrics, workspace: Workspace, profile: str | None, environ: Mapping[str, str]
) -> GenAITarget:
    """The project, location and, per rubric, the judge model the profile routes its role to:
    named explicitly, never the service's default (note 080)."""
    models: dict[str, str] = {}
    routes = resolve_routes(workspace.models, profile) if profile else None
    if isinstance(routes, dict):
        for rubric in rubrics.rubrics:
            pattern = routes.get(rubric.judge)
            if pattern is not None and profile is not None:
                models[rubric.name] = workspace.models.profiles[profile][pattern].model
    return GenAITarget(
        project=environ.get(GENAI_PROJECT_ENV, ""),
        location=environ.get(GENAI_LOCATION_ENV, "eu"),
        models=models,
    )


def judges_from(
    setting: str | None,
    root: Path,
    workspace: Workspace,
    *,
    environ: Mapping[str, str] | None = None,
    profile: str | None = None,
    keys: Mapping[str, str] | None = None,
    run: Runner | None = None,
) -> Judges | None:
    """The judge host `HABITAT_JUDGES` names, or none when it is unset or `off`."""
    found = (setting or "").strip()
    if found in ("", "off"):
        return None
    env = environ or {}
    rubrics = _rubrics(root, workspace)
    if found.startswith("scripted:"):
        path = Path(found.removeprefix("scripted:"))
        return ScriptedJudges(rubrics=rubrics, answers=load_scripted(path))
    if found == "langfuse":
        return ProcessJudges(
            rubrics=rubrics, host="langfuse", run=run or app_runner("langfuse"),
            langfuse=langfuse_target(env, keys),
        )  # fmt: skip
    if found == "genai_eval":
        return ProcessJudges(
            rubrics=rubrics, host="genai_eval", run=run or app_runner("genai_eval"),
            genai=genai_target(rubrics, workspace, profile, env),
        )  # fmt: skip
    raise JudgesError(
        f"{JUDGES_ENV}={found!r}: expected off, scripted:<file>, langfuse or genai_eval"
    )


def sealed_judges(
    judges: Judges | None, resolve: Callable[[str], ModelEndpoint]
) -> SealedJudges | None:
    """What the grader judges sealed episodes with (note 079): the scripted answers, or the
    `judge.*` endpoints through agentgateway; the rubrics stay the grader's own."""
    if judges is None:
        return None
    if isinstance(judges, ScriptedJudges):
        return SealedJudges(scripted=judges.answers)
    try:
        return SealedJudges(endpoints={r.name: resolve(r.judge) for r in judges.rubrics.rubrics})
    except EpisodeError:
        # A judge role the profile cannot reach: the gate runs, its sealed arms unjudged.
        return None


def workspace_calibration(root: Path, workspace: Workspace, log: Log) -> JudgeCalibration | None:
    """The completion judge's agreement with real people's reviews in this log (note 081), for
    the gate's completion guard (`decide(..., calibration=...)`); none when the workspace has
    no valid completion rubric."""
    rubrics = read_rubrics(root, workspace)
    rubric = rubrics.get(COMPLETION) if isinstance(rubrics, JudgeRubrics) else None
    return calibration(log, rubric) if rubric is not None else None


def completion_calibration(settings: Settings, log: Log) -> JudgeCalibration | None:
    """`workspace_calibration` for the workspace control runs (note 081, amended 10 Oct 2026:
    every gate decision on the context and harness layers reads it)."""
    return workspace_calibration(settings.root, settings.workspace, log)


# --- Judging recorded episodes (B079.12) ------------------------------------------------------


def department_policies(client: httpx.Client, services: Registry) -> dict[str, str]:
    response = client.get(f"{services.services['env'].url}/departments")
    if response.status_code >= 400:
        raise JudgesError(f"listing departments failed: {response.text[:200]}")
    return {str(d["id"]): str(d.get("policy", "")) for d in response.json()}


def score_unjudged(
    settings: Settings,
    services: Registry,
    *,
    run_id: str,
    judges: Judges,
    client: Callable[[], httpx.Client] | None = None,
) -> int:
    """Judge the run's graded train and validation episodes that have no score for some
    rubric's current digest; record each new score once. Returns how many were recorded."""
    store = event_store(settings, run_id)
    log = store.read()
    targets = unjudged(log, judges.rubrics)
    if not targets:
        return 0
    connect = client or (lambda: httpx.Client(timeout=httpx.Timeout(60, connect=10)))
    with connect() as http:
        policies = department_policies(http, services)
    splits = task_splits(log)
    archives = archive_store(settings, run_id)
    views: list[JudgeView] = []
    for graded in targets:
        archive = archives.read(graded.trajectory)
        split = splits.get((graded.department, graded.task_id))
        if archive is None or split is None:
            continue
        views.append(judge_view(archive, policies.get(graded.department, ""), split))
    answers = judges.judge(views)
    digests = {r.name: rubric_digest(r) for r in judges.rubrics.rubrics}
    have = {
        (e.payload.episode_id, e.payload.rubric)
        for e in log
        if isinstance(e.payload, EvaluationScored)
        and digests.get(e.payload.rubric) == e.payload.rubric_digest
    }
    recorded = 0
    for view in views:
        for score in answers.of(view.episode_id):
            event = scored_event(view, score)
            if event is None or (view.episode_id, score.rubric) in have:
                continue
            store.append(event, SYSTEM, datetime.now(UTC))
            recorded += 1
    return recorded
