"""Which adapter versions this environment may load (design note 163 §8), from the events
of its run `intake`: a version is proposed by its report, approved or refused by a person,
and retired by a person. Pure: the loader and control both fold the same events.

A version's state is its last decision: `proposed` once proposed, `approved` or `refused`
after a person's answer, `retired` after a person withdrew it. A version saved and tried,
never proposed, has no event and is `tried`. Only `approved` lets a load name it.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from habitat_core.events import (
    AdapterApproved,
    AdapterProposed,
    AdapterRefused,
    AdapterRetired,
    Envelope,
    RunStarted,
)
from habitat_core.town import TownLayout

INTAKE_RUN = "intake"
State = Literal["tried", "proposed", "approved", "refused", "retired"]


def intake_started(environment: str) -> RunStarted:
    """The run `intake`'s first event: a run of no department and no town, which holds the
    environment's adapter decisions only."""
    return RunStarted(
        run_id=INTAKE_RUN,
        workspace=environment or INTAKE_RUN,
        profile=INTAKE_RUN,
        seed=0,
        departments=(),
        agents=(),
        layout=TownLayout(width=1, height=1, rooms=(), spawn=()),
    )


@dataclass(frozen=True)
class Decision:
    """A version's state, with the event that set it."""

    digest: str
    state: State
    seq: int
    by: str
    reason: str
    report: str | None = None


def adapter_states(log: Iterable[Envelope]) -> Mapping[str, Decision]:
    """Each version's latest decision, by its digest."""
    found: dict[str, Decision] = {}
    for envelope in log:
        match envelope.payload:
            case AdapterProposed() as p:
                found[p.digest] = Decision(
                    p.digest, "proposed", envelope.seq, p.proposed_by, "", p.report
                )
            case AdapterApproved() as p:
                found[p.digest] = _decided(found, p.digest, "approved", envelope, p.reason)
            case AdapterRefused() as p:
                found[p.digest] = _decided(found, p.digest, "refused", envelope, p.reason)
            case AdapterRetired() as p:
                found[p.digest] = _decided(found, p.digest, "retired", envelope, p.reason)
            case _:
                pass
    return found


def _decided(
    found: Mapping[str, Decision], digest: str, state: State, envelope: Envelope, reason: str
) -> Decision:
    before = found.get(digest)
    return Decision(
        digest, state, envelope.seq, envelope.actor.id, reason, before.report if before else None
    )


def approved(log: Iterable[Envelope], digest: str) -> bool:
    found = adapter_states(log).get(digest)
    return found is not None and found.state == "approved"
