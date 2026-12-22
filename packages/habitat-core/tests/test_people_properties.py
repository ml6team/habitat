"""Properties of raising requests (design note 061): B061.7 and B061.9."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.canonical import sha256_hex
from habitat_core.events import (
    ArtefactPromoted,
    CaseHandedOff,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    Log,
    TaskQueued,
)
from habitat_core.people import PeopleRouting, due_requests, sampled
from habitat_core.problems import Problem
from habitat_core.state import check
from tests import layer_logs as lg

ROUTING = PeopleRouting.model_validate(
    {
        "version": 0,
        "routes": {
            "review_desk": {"simulated": True, "sample": {"default": 0.3}},
            "gate": {"simulated": True},
        },
    }
)

Step = tuple[str, int]
steps = st.lists(
    st.tuples(
        st.sampled_from(
            ["episode", "handoff", "case", "tamper", "recommend", "hold", "auto", "approve", "due"]
        ),
        st.integers(min_value=0, max_value=3),
    ),
    max_size=25,
)


def _episode(log: Log, n: int, *, handoff: bool, case: bool, outcome: str) -> Log:
    task, case_id, episode = str(n), (f"case-{n}" if case else None), f"ep-{n}"
    log = lg.add(log, TaskQueued(department="retail", task_id=task, case=case_id))
    log = lg.add(
        log,
        EpisodeStarted(
            agent="ava", department="retail", task_id=task, split="train", seed=0, case=case_id
        ),
    )
    log = lg.add(
        log,
        EpisodeGraded(
            episode_id=episode, agent="ava", department="retail", task_id=task,
            outcome=outcome,  # type: ignore[arg-type]
            basis=("DB",), checks=(), reported=(), termination="agent_closed", governed=True,
            trajectory="sha256:" + sha256_hex(episode), case=case_id,
        ),
        lg.GRADER,
    )  # fmt: skip
    if handoff and case:
        log = lg.add(
            log,
            CaseHandedOff(
                agent="ava", department="retail", task_id=task, case=case_id, episode_id=episode
            ),
        )
    return lg.add(
        log,
        EpisodeCompleted(
            agent="ava", department="retail", task_id=task, passed=outcome == "pass",
            reward_basis=("DB",), case=case_id, handed_off=handoff or None, episode_id=episode,
        ),
    )  # fmt: skip


def _decide(log: Log, n: int, outcome: str, mode: str = "supervised") -> Log:
    active = next(
        (
            e.payload.artefact
            for e in reversed(log)
            if isinstance(e.payload, ArtefactPromoted) and e.payload.agent == "ava"
        ),
        None,
    )
    assert active is not None
    candidate = lg.art("context", "ava", 100 + len(log))
    log = lg.propose(log, "ava", "context", candidate, active)
    log = lg.decide(log, "ava", "context", candidate, active, outcome, mode=mode)  # type: ignore[arg-type]
    if outcome == "promote" and mode == "autonomous":
        promoted = ArtefactPromoted(
            agent="ava", layer="context", artefact=candidate, previous=active,
            gate=lg.last_seq(log), reason="autonomous gate",
        )  # fmt: skip
        log = lg.add(log, promoted, lg.GATE)
    return log


def _approve_latest(log: Log) -> Log:
    from habitat_core.approvals import answer

    found = answer(log, "ava", "context", None, approve=True, reason="yes")
    return log if isinstance(found, Problem) else lg.add(log, found, lg.PERSON)


def _raise(log: Log) -> Log:
    for payload in due_requests(log, ROUTING):
        log = lg.add(log, payload)
    return log


@settings(max_examples=60, deadline=None)
@given(steps)
def test_raising_what_is_due_twice_raises_nothing(found: list[Step]) -> None:
    """B061.7: append what is due, fold again: nothing more; the log checks clean."""
    log = lg.seed(lg.started(), "ava", "context")
    for n, (kind, variant) in enumerate(found):
        match kind:
            case "episode":
                log = _episode(log, n, handoff=False, case=False, outcome="pass")
            case "handoff":
                log = _episode(log, n, handoff=True, case=False, outcome="fail")
            case "case":
                log = _episode(log, n, handoff=variant % 2 == 0, case=True, outcome="pass")
            case "tamper":
                log = _episode(log, n, handoff=False, case=False, outcome="tamper")
            case "recommend":
                log = _decide(log, n, "promote")
            case "hold":
                log = _decide(log, n, "hold")
            case "auto":
                log = _decide(log, n, "promote", "autonomous")
            case "approve":
                log = _approve_latest(log)
            case _:
                log = _raise(log)
        assert check(log) == (), check(log)
    log = _raise(log)
    assert check(log) == ()
    assert due_requests(log, ROUTING) == ()


@given(st.lists(st.text(min_size=1, max_size=12), min_size=1, max_size=40, unique=True))
def test_the_sample_is_a_fixed_draw_per_episode(keys: list[str]) -> None:
    """B061.9: the same episode is drawn alike every time; a rate of 0 draws none, 1 all."""
    for key in keys:
        assert sampled(key, 0.3) == sampled(key, 0.3)
        assert not sampled(key, 0.0)
        assert sampled(key, 1.0)
        assert sampled(key, 0.2) <= sampled(key, 0.4)


def test_the_share_sampled_approaches_the_rate() -> None:
    """B061.9: over many episodes the share drawn approaches the rate."""
    drawn = sum(sampled(f"episode-{n}", 0.05) for n in range(20_000))
    assert abs(drawn / 20_000 - 0.05) < 0.005
