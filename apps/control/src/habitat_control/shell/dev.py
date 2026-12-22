"""`habitat dev`: the dev panel, timed, per option (design note 124 §4).

The bake-off and the ten-minute dev target. The panel's episodes play once per model option
(once on the profile's own routes when none is named), in the backends' slots, in a run of
their own, `dev-<profile>-<stamp>`: never a workspace run, an experiment run or a baseline
condition. The report is the core's (`habitat_core.dev`); the exit code says whether the
panel fit its budget.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
import yaml
from habitat_core.dev import (
    DEV_RUN_PREFIX,
    DevEpisode,
    DevEpisodeResult,
    DevPanel,
    DevReport,
    dev_panel_problems,
    dev_report,
    render_dev_report,
)
from habitat_core.splits import SplitLock
from habitat_core.workspace import AgentManifest
from pydantic import ValidationError

from habitat_control.shell.pacing import Claim, episode_claim, run_paced, slot_pools
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import Settings, run_episode
from habitat_control.shell.services import Registry

PANEL_FILE = "dev-panel.yaml"
EXIT_OVER_BUDGET = 3
VERDICTS = {"pass": True, "fail": False, "tamper": False}


class DevRefusedError(Exception):
    """A dev check that cannot start: an unknown option, or a panel that does not load."""


@dataclass(frozen=True, slots=True)
class DevRun:
    run_id: str
    report: DevReport
    text: str


def _silent(_: str) -> None:
    pass


def panel_path(settings: Settings) -> Path:
    return settings.root / settings.workspace.habitat.constitution / PANEL_FILE


def load_panel(settings: Settings) -> DevPanel:
    """The workspace's dev panel, checked against its split lock (B124.3)."""
    path = panel_path(settings)
    if not path.is_file():
        raise DevRefusedError(f"the workspace has no dev panel ({path.name}): draw one first")
    try:
        panel = DevPanel.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except ValidationError as error:
        raise DevRefusedError(f"{path.name}: {error}") from error
    lock_file = path.parent / "splits.lock.json"
    lock = SplitLock.model_validate_json(lock_file.read_text(encoding="utf-8"))
    problems = dev_panel_problems(panel, lock)
    if problems:
        raise DevRefusedError("; ".join(p.render() for p in problems))
    return panel


def home_agent(agents: Sequence[AgentManifest], department: str) -> AgentManifest:
    """The agent a department's dev episodes play: the first whose home is the department,
    else the first holding its badge."""
    home = [a for a in agents if a.badges and a.badges[0] == department]
    found = home or [a for a in agents if department in a.badges]
    if not found:
        raise DevRefusedError(f"no agent holds a badge for {department}")
    return found[0]


def run_dev(
    settings: Settings,
    services: Registry,
    *,
    options: Sequence[str],
    client: Callable[[], httpx.Client] | None = None,
    progress: Callable[[str], None] = _silent,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> DevRun:
    """The panel once per option (B124.4, B124.8); refused before anything plays when an
    option is not the profile's."""
    declared = settings.workspace.models.options.get(settings.profile, {})
    unknown = [o for o in options if o not in declared]
    if unknown:
        raise DevRefusedError(
            f"the {settings.profile} profile declares no option {', '.join(unknown)}"
        )
    panel = load_panel(settings)
    agents = settings.workspace.agents
    run_id = f"{DEV_RUN_PREFIX}{settings.profile}-{now():%Y%m%dT%H%M%S}"
    arms: tuple[str | None, ...] = tuple(options) or (None,)
    items = [(arm, episode) for arm in arms for episode in panel.episodes]
    players = {e.department: home_agent(agents, e.department).id for e in panel.episodes}

    def claim(item: tuple[str | None, DevEpisode]) -> Claim:
        arm, episode = item
        return episode_claim(
            settings.workspace, settings.profile, players[episode.department], option=arm
        )

    def one(item: tuple[str | None, DevEpisode]) -> tuple[DevEpisodeResult, int, int]:
        arm, episode = item
        label = arm or settings.profile
        progress(f"{label}: {episode.department} {episode.task_id}")
        done = retrying(
            lambda: run_episode(
                settings, services, department=episode.department, task_id=episode.task_id,
                agent=players[episode.department], seed=episode.seed, run_id=run_id,
                client=client, model_option=arm, with_baselines=False, meter_work="dev",
            ),
            notify=progress,
        )  # fmt: skip
        summary = done.summary
        customer = done.record.customer_usage
        usage = (*(summary.usage if summary else ()), *((customer,) if customer else ()))
        result = DevEpisodeResult(
            arm=label, department=episode.department, task_id=episode.task_id,
            passed=VERDICTS.get(done.report.outcome), seconds=done.seconds or 0.0,
            rejected_calls=summary.rejected_calls if summary else 0,
            empty_steps=summary.empty_steps if summary else 0, usage=usage,
        )  # fmt: skip
        agent_usage = summary.usage if summary else ()
        return (
            result,
            sum(u.calls for u in agent_usage),
            sum(u.throttled or 0 for u in agent_usage),
        )

    start = settings.clock()
    results = run_paced(items, one, slot_pools(settings.workspace), claim)
    wall = settings.clock() - start
    report = dev_report(results, budget_minutes=panel.budget_minutes, wall_seconds=wall)
    text = f"Run {run_id}, profile {settings.profile}\n\n" + render_dev_report(report)
    return DevRun(run_id=run_id, report=report, text=text)


def dev_exit_code(report: DevReport) -> int:
    """B124.9: 0 within the panel's budget, 3 over it."""
    return 0 if report.within else EXIT_OVER_BUDGET
