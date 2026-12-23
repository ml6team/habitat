"""What a person composes into a new context (design note 107 §6). Pure.

A person's reviews of an agent's episodes, with each episode's split and department from the
run's log, so only real people's reviews of train episodes seed the playbook; and the profile's
tool notes as guides, where the context has none for the tool.
"""

from collections.abc import Iterable, Mapping

from habitat_core.context import AgentContext
from habitat_core.events import Envelope, EpisodeReviewed, EpisodeStarted
from habitat_core.playbook import ReviewSeed


def review_seeds(log: Iterable[Envelope], agent: str) -> tuple[ReviewSeed, ...]:
    """Every review of the agent's recorded episodes, in log order, with who wrote it (the
    actor's kind) and the episode's split; reviews of episodes the log did not start, or of
    other agents' episodes, are left out."""
    started: dict[str, EpisodeStarted] = {}
    seeds: list[ReviewSeed] = []
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted(episode_id=str(episode)) as p if p.agent == agent:
                started[episode] = p
            case EpisodeReviewed(episode_id=episode, agent=reviewed) as p if reviewed == agent:
                found = started.get(episode)
                if found is not None:
                    seeds.append(
                        ReviewSeed(
                            episode=episode,
                            department=found.department,
                            split=found.split,
                            by=envelope.actor.kind,
                            verdict=p.verdict,
                            note=p.note,
                        )
                    )
            case _:
                pass
    return tuple(seeds)


def guides_from_notes(context: AgentContext, notes: Mapping[str, str]) -> dict[str, str]:
    """The context's guides with a profile's tool notes added for tools it has no guide for
    (ADR information-rule: tool text is context)."""
    return {**dict(notes), **context.tool_guides}
