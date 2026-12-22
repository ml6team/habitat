"""A run's drill-down (design note 055, amendment of 21 Oct 2026): its card, its graded
episodes, a layer experiment's report, a comparison's claims and the judges' scores per agent
configuration, from its log alone. Pure."""

from collections.abc import Mapping

from habitat_core.comparison import fold_comparison
from habitat_core.events import Log
from habitat_core.lab import config_key, lab_state
from habitat_core.lab_report import LabReport, lab_report
from habitat_core.runs import (
    AgentLine,
    ConfigurationJudged,
    InFlight,
    RunCard,
    in_flight,
    judged_configurations,
    run_agents,
)
from habitat_core.study_types import ComparisonClaim
from pydantic import BaseModel, ConfigDict

from habitat_control.core.episodes import EpisodeRow, episodes


class RunDetail(BaseModel):
    """`/api/runs/{run}`: what the drill-down shows; `following` when the app serves it."""

    model_config = ConfigDict(frozen=True)

    card: RunCard
    following: bool
    episodes: tuple[EpisodeRow, ...]
    lab: LabReport | None = None
    claims: tuple[ComparisonClaim, ...] = ()
    # The judges' scores per agent configuration (B055.23); advisory, they decide nothing.
    judges: tuple[ConfigurationJudged, ...] = ()
    # Design note 135: the run's agents with measurements, and only those (B135.1).
    agents: tuple[AgentLine, ...] = ()
    # Design note 135: a layer run's step in flight since its last recorded one.
    now: InFlight | None = None
    # Design note 138 §7: the episodes a layer run's steps reused from other runs (a loop's
    # start from the baseline condition or the loop before), so a step's page links them.
    reused: tuple[EpisodeRow, ...] = ()


def _now(card: RunCard, log: Log) -> InFlight | None:
    """What a run plays now: a layer run's step in flight (note 135); B143.39, a baseline
    condition's episodes while one it started has not ended (its log records no end of its
    own, so a measured one has nothing in flight)."""
    if card.kind == "experiment":
        return in_flight(log)
    return in_flight(log) if card.kind == "baseline" and card.measuring else None


def reused_from(log: Log) -> tuple[str, ...]:
    """The runs a layer run's steps reused episodes from, in the order first named."""
    names = (s.reused_from for s in lab_state(log).steps if s.reused_from)
    return tuple(dict.fromkeys(names))


def run_detail(
    card: RunCard, log: Log, *, following: bool, sources: Mapping[str, Log] | None = None
) -> RunDetail:
    """`sources`: the logs of the runs `reused_from` names. B138.25: a layer run's agents are
    those of its configuration in effect, whichever run played its episodes."""
    claimed = fold_comparison(log).claimed if card.kind == "comparison" else None
    report = lab_report(log) if card.kind == "experiment" else None
    agents = run_agents(log)
    reused: tuple[EpisodeRow, ...] = ()
    if report is not None:
        state = lab_state(log)
        final = state.incumbent
        ids: frozenset[str] = (
            frozenset(r.episode_id for r in state.runs.get(config_key(final), ()) if r.episode_id)
            if final is not None
            else frozenset[str]()
        )
        everywhere = (*log, *(e for other in (sources or {}).values() for e in other))
        if ids:
            agents = run_agents(everywhere, only=ids)
        played = frozenset(r.episode_id for s in state.steps for r in s.runs if r.episode_id)
        reused = tuple(
            row
            for other in (sources or {}).values()
            for row in episodes(other)
            if row.episode_id in played
        )
    return RunDetail(
        card=card,
        following=following,
        episodes=episodes(log),
        lab=report,
        claims=claimed.claims if claimed is not None else (),
        judges=judged_configurations(log),
        agents=agents,
        now=_now(card, log),
        reused=reused,
    )
