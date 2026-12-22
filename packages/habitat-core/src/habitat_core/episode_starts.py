"""Which start each episode event belongs to (design notes 069 and 085). Pure.

A gate runs its two arms on one task at once, so an agent, a department and a task do not name
an episode in flight; its id does. The rule is the log check's (`state`, B069.1):

- an `EpisodeGraded`, `CaseHandedOff` or `EpisodeCompleted` that names an episode id belongs to
  the open start with that id;
- otherwise it belongs to an open start of its agent, department and case or task (the floor's
  cases, logs before note 069): a grade to the first such start without an id that is not yet
  graded; a handoff or a completion to one graded first, then one without an id, then the
  oldest;
- a completion closes its start; an event with no open start belongs to none.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .events import CaseHandedOff, Envelope, EpisodeCompleted, EpisodeGraded, EpisodeStarted

EpisodeKey = tuple[str, str, str]


def episode_key(agent: str, department: str, task_id: str, case: str | None) -> EpisodeKey:
    """The agent, the department and the case, or the task when there is no case."""
    return (agent, department, case if case is not None else task_id)


@dataclass(slots=True)
class _Open:
    """A start not yet completed. Mutated only inside `starts_of`."""

    start: Envelope
    key: EpisodeKey
    id: str | None
    graded: bool = False


def _named(open_: list[_Open], episode_id: str | None) -> _Open | None:
    if episode_id is None:
        return None
    return next((o for o in open_ if o.id == episode_id), None)


def _for_grade(open_: list[_Open], key: EpisodeKey, episode_id: str) -> _Open | None:
    named = _named(open_, episode_id)
    if named is not None:
        return named
    return next((o for o in open_ if o.id is None and o.key == key and not o.graded), None)


def _for_close(open_: list[_Open], key: EpisodeKey, episode_id: str | None) -> _Open | None:
    named = _named(open_, episode_id)
    if named is not None:
        return named
    same = [o for o in open_ if o.key == key]
    return min(same, key=lambda o: (not o.graded, o.id is not None, open_.index(o)), default=None)


def starts_of(log: Iterable[Envelope]) -> Mapping[int, Envelope]:
    """The start each grade, handoff and completion in the log belongs to, by the event's seq;
    an event that belongs to no open start is absent."""
    open_: list[_Open] = []
    found: dict[int, Envelope] = {}
    for envelope in log:
        match envelope.payload:
            case EpisodeStarted() as p:
                key = episode_key(p.agent, p.department, p.task_id, p.case)
                open_.append(_Open(start=envelope, key=key, id=p.episode_id))
            case EpisodeGraded() as p:
                key = episode_key(p.agent, p.department, p.task_id, p.case)
                owner = _for_grade(open_, key, p.episode_id)
                if owner is not None:
                    owner.graded = True
                    found[envelope.seq] = owner.start
            case CaseHandedOff() as p:
                key = episode_key(p.agent, p.department, p.task_id, p.case)
                owner = _for_close(open_, key, p.episode_id)
                if owner is not None:
                    found[envelope.seq] = owner.start
            case EpisodeCompleted() as p:
                key = episode_key(p.agent, p.department, p.task_id, p.case)
                owner = _for_close(open_, key, p.episode_id)
                if owner is not None:
                    found[envelope.seq] = owner.start
                    open_.remove(owner)
            case _:
                pass
    return MappingProxyType(found)
