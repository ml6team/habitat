"""Playing a journey (design note 127): a customer's agent visiting companies in turn.

Each visit is an ordinary episode at its company, with the company's agent in its seat and
the customer's agent in the customer's: τ's simulator on the visit's task, given the handover
notes of the visits before. The visits play in order, every one of them whatever the earlier
ones' outcomes, as a customer goes on with its errands; the journey passes when every visit
passes. The run log records `JourneyStarted` before the first visit and `JourneyCompleted`
after the last.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
from habitat_core.context import AgentContext
from habitat_core.events import JourneyCompleted, JourneyStarted
from habitat_core.harness import HarnessProfile
from habitat_core.journeys import Journey, StepOutcome, handover, journey_outcome
from habitat_core.record import journey_case

from habitat_control.shell.runner import (
    SYSTEM,
    EpisodeError,
    Finished,
    Pieces,
    Settings,
    ensure_run,
    run_episode,
)
from habitat_control.shell.services import Registry


@dataclass(frozen=True, slots=True)
class JourneyFinished:
    journey: Journey
    steps: tuple[Finished, ...]
    notes: tuple[str, ...]
    outcome: StepOutcome

    @property
    def seconds(self) -> float | None:
        found = [s.seconds for s in self.steps]
        return None if None in found else round(sum(s or 0.0 for s in found), 6)

    @property
    def cost_usd(self) -> float | None:
        found = [s.cost_usd for s in self.steps]
        return None if None in found else round(sum(c or 0.0 for c in found), 6)


def fetch_journey(
    registry: Registry, department: str, journey_id: str, client: Callable[[], httpx.Client]
) -> Journey:
    """A journey's visits, as its process department's pack lists them (note 127)."""
    url = f"{registry.services['env'].url}/departments/{department}/journeys/{journey_id}"
    with client() as http:
        found = http.get(url)
    if found.status_code == 404:
        raise EpisodeError(f"{department} has no journey {journey_id!r}")
    found.raise_for_status()
    return Journey.model_validate(found.json())


def titles(settings: Settings) -> dict[str, str]:
    """Each department's room title, as the handover notes name the companies."""
    return {d.id: d.title or d.name for d in settings.workspace.org.departments}


def _client() -> httpx.Client:
    return httpx.Client(timeout=httpx.Timeout(900, connect=10))


def run_visit(
    settings: Settings,
    registry: Registry,
    company: str,
    task: str,
    agent: str,
    *,
    run_id: str,
    seed: int = 0,
    client: Callable[[], httpx.Client] | None = None,
    meter_work: str | None = None,
    episode_id: str | None = None,
    journey_id: str | None = None,
    notes: str = "",
    pieces: Mapping[str, Pieces] | None = None,
    context: AgentContext | None = None,
    profile: HarnessProfile | None = None,
    on_session: Callable[[str, str], None] | None = None,
    case: str | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> Finished:
    """One visit of a journey: an episode at `company` on `task`, its agent (its team, front
    desk first, when the company has one) on its pieces, the customer reading `notes` (the
    hand-over of the visits before). Design note 156 §3: a visit replay plays one alone."""
    crew = settings.workspace.org.teams.get(company)
    seats = {r.agent for r in crew.roles} if crew is not None else {agent}
    given = dict(pieces or {})
    return run_episode(
        settings,
        registry,
        department=company,
        task_id=task,
        agent=agent,
        seed=seed,
        run_id=run_id,
        client=client or _client,
        with_baselines=False,
        meter_work=meter_work,
        episode_id=episode_id,
        context=context,
        profile=profile,
        journey_id=journey_id,
        visit_notes=notes,
        team=crew is not None,
        pieces={a: p for a, p in given.items() if a in seats} or None,
        on_session=on_session,
        case=case,
        **{k: v for k, v in (overrides or {}).items() if v is not None},
    )


def run_journey(
    settings: Settings,
    registry: Registry,
    journey: Journey,
    agents: Mapping[str, str],
    *,
    run_id: str,
    seed: int = 0,
    client: Callable[[], httpx.Client] | None = None,
    meter_work: str | None = None,
    frozen: Mapping[str, tuple[AgentContext, HarnessProfile]] | None = None,
    episode_id: str | None = None,
    overrides: Mapping[str, Any] | None = None,
    pieces: Mapping[str, Pieces] | None = None,
    on_session: Callable[[str, str], None] | None = None,
) -> JourneyFinished:
    """Play one journey visit by visit and record it (B127.1, B127.2, B127.4). `agents` names
    each company's agent; `frozen` gives an agent the context and harness profile it runs with
    instead of its active ones (a baseline version's, note 119); `episode_id` names the visits'
    episodes (`<id>-<visit>`); `overrides` passes `run_episode`'s other settings (a model
    option, a customer member). Design note 143: a store with a team in `org.yaml` is played by
    its team, front desk first (B143.2); `pieces` gives each agent, each seat of a team
    included, its own context, harness profile and model option."""
    missing = [s.company for s in journey.steps if s.company not in agents]
    if missing:
        raise EpisodeError(f"journey {journey.id}: no agent for the visit to {', '.join(missing)}")
    pinned = frozen or {}
    rooms = titles(settings)
    store = ensure_run(settings, run_id, seed)

    def record(payload: object) -> int:
        return store.append(payload, SYSTEM, datetime.now(UTC)).seq  # type: ignore[arg-type]

    # Design note 150 §1: the journey played once is one case, named by its id and the
    # sequence number of its start; every visit's episode names it.
    opened = record(
        JourneyStarted(
            journey=journey.id,
            template=journey.template,
            steps=tuple(
                {"company": s.company, "task": s.task, "agent": agents[s.company]}
                for s in journey.steps
            ),
            seed=seed,
        )
    )
    given = dict(pieces or {})
    for agent, (context, profile) in pinned.items():
        found = given.get(agent)
        given[agent] = Pieces(
            context=context, profile=profile, option=found.option if found else None
        )
    steps: list[Finished] = []
    notes: list[tuple[str, str]] = []
    for index, step in enumerate(journey.steps):
        agent = agents[step.company]
        context, profile = pinned.get(agent, (None, None))
        finished = run_visit(
            settings, registry, step.company, step.task, agent, run_id=run_id, seed=seed,
            client=client, meter_work=meter_work,
            episode_id=f"{episode_id}-{index}" if episode_id else None,
            journey_id=journey.id, notes=handover(notes, rooms), pieces=given,
            context=context, profile=profile, on_session=on_session,
            case=journey_case(journey.id, opened), overrides=overrides,
        )  # fmt: skip
        steps.append(finished)
        notes.append((step.company, finished.record.customer_note or ""))
    played = JourneyFinished(
        journey=journey,
        steps=tuple(steps),
        notes=tuple(n for _, n in notes),
        outcome=journey_outcome([s.report.outcome for s in steps], len(journey.steps)),
    )
    record(
        JourneyCompleted(
            journey=journey.id,
            episodes=tuple(s.episode_id for s in steps),
            outcomes=tuple(s.report.outcome for s in steps),
            notes=played.notes,
            outcome=played.outcome,
            seconds=played.seconds,
            cost_usd=played.cost_usd,
        )
    )
    return played
