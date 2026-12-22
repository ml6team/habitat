"""A comparison's log and its gate's log as one log in order of time, for the stage (design
note 145 §2e).

`make gate` records the sealed measurement, the gate's decision, the request to a person and
the person's answer in the gate's own run, not in the comparison's. The stage reads one log, so
a replay that shows the whole story joins the two:

1. both runs' envelopes in order of their time, the comparison's first on a tie;
2. the gate run's own `RunStarted` dropped (the comparison's names the floor);
3. every field that names an event by its sequence number rewritten to the joined numbering:
   a request's subject when it is a decision or a promotion, and the `request` and `gate` fields
   of the answers;
4. the envelopes appended again under the comparison's run id, so the joined log is a chain of
   its own: a replay file, never a record of either run.

    uv run --script scripts/stage_join.py <comparison events.jsonl> <gate events.jsonl> <out>
"""

from collections.abc import Mapping

from habitat_core.events import (
    ArtefactPromoted,
    Envelope,
    EpisodeReviewed,
    Log,
    Payload,
    PersonRequested,
    PluginApproved,
    PromotionDeclined,
    RequestAcknowledged,
    RequestWithdrawn,
    RolledBack,
    RunStarted,
    append,
)

_NAMED_BY_SEQ = ("decision", "promotion")


def _renumbered(payload: Payload, seqs: Mapping[int, int]) -> Payload:
    """The payload with every sequence number it names moved to the joined log's."""

    def moved(seq: int | None) -> int | None:
        return None if seq is None else seqs.get(seq, seq)

    match payload:
        case PersonRequested() if (
            payload.subject.kind in _NAMED_BY_SEQ and payload.subject.id.isdigit()
        ):
            subject = payload.subject.model_copy(update={"id": str(moved(int(payload.subject.id)))})
            return payload.model_copy(update={"subject": subject})
        case ArtefactPromoted():
            return payload.model_copy(
                update={"request": moved(payload.request), "gate": moved(payload.gate)}
            )
        case PromotionDeclined():
            return payload.model_copy(
                update={"request": moved(payload.request), "gate": moved(payload.gate)}
            )
        case RolledBack() | PluginApproved() | EpisodeReviewed():
            return payload.model_copy(update={"request": moved(payload.request)})
        case RequestAcknowledged() | RequestWithdrawn():
            return payload.model_copy(update={"request": moved(payload.request)})
        case _:
            return payload


def join_logs(comparison: Log, gate: Log) -> Log:
    """The two runs' events as one log in order of time, renumbered (pure)."""
    tagged = [(e.at, 0, e.seq, e) for e in comparison] + [
        (e.at, 1, e.seq, e) for e in gate if not isinstance(e.payload, RunStarted)
    ]
    tagged.sort(key=lambda t: (t[0], t[1], t[2]))
    run = comparison[0].run if comparison else (gate[0].run if gate else "joined")
    seqs: dict[int, dict[int, int]] = {0: {}, 1: {}}
    for index, (_, side, seq, _) in enumerate(tagged):
        seqs[side][seq] = index
    joined: Log = ()
    for _, side, _, envelope in tagged:
        joined = _appended(joined, run, envelope, seqs[side])
    return joined


def _appended(log: Log, run: str, envelope: Envelope, seqs: Mapping[int, int]) -> Log:
    return append(
        log,
        run=run,
        at=envelope.at,
        actor=envelope.actor,
        payload=_renumbered(envelope.payload, seqs),
    )
