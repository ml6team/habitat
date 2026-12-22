"""Design note 135 (B135.1, B135.3): a run's agents with measurements, a team's included."""

from datetime import UTC, datetime, timedelta

from habitat_core.events import Actor, EpisodeCompleted, Log, Payload, append
from habitat_core.floor_types import UsageTotals
from habitat_core.runs import run_agents

T0 = datetime(2026, 10, 23, 20, 0, tzinfo=UTC)
SYSTEM = Actor(kind="system", id="control")


def add(log: Log, *payloads: Payload) -> Log:
    for payload in payloads:
        log = append(
            log, run="team", at=T0 + timedelta(minutes=len(log)), actor=SYSTEM, payload=payload
        )
    return log


def done(
    index: int, passed: bool, seats: tuple[str, ...] = (), tokens: dict[str, int] | None = None
) -> EpisodeCompleted:
    return EpisodeCompleted(
        agent="gus", department="retail", task_id=str(index), passed=passed,
        reward_basis=("DB",), episode_id=f"e{index}", seconds=60.0,
        usage=UsageTotals(calls=4, input_tokens=900, output_tokens=100),
        seats=seats, agent_tokens=tokens or {},
    )  # fmt: skip


def test_only_seated_agents_are_listed_and_a_team_episode_counts_for_each_seat() -> None:
    log = add(
        (),
        done(1, True, ("gus", "lena", "ava"), {"gus": 300, "lena": 500, "ava": 200}),
        done(2, False, ("gus", "lena"), {"gus": 400, "lena": 600}),
        done(3, True, ("gus",), {"gus": 700}),
    )
    rows = {r.agent: r for r in run_agents(log)}
    # Jun and the airline's agents held no seat: they are not listed (B135.1).
    assert list(rows) == ["gus", "lena", "ava"]
    assert (rows["gus"].episodes, rows["gus"].passes, rows["gus"].opened) == (3, 2, 3)
    assert (rows["lena"].episodes, rows["lena"].passes, rows["lena"].opened) == (2, 1, 0)
    assert rows["lena"].tokens_per_episode == 550
    assert (rows["gus"].handovers_given, rows["lena"].handovers_received) == (2, 2)
    assert (rows["lena"].handovers_given, rows["ava"].handovers_received) == (1, 1)
    assert rows["ava"].rate == 1.0


def test_an_episode_recorded_before_seats_counts_for_the_agent_that_opened_it() -> None:
    (row,) = run_agents(add((), done(1, True)))
    assert (row.agent, row.episodes, row.tokens_per_episode) == ("gus", 1, 1000)


def test_a_run_without_completed_episodes_lists_nobody() -> None:
    assert run_agents(()) == ()


def test_the_step_in_flight_is_read_from_its_round_and_option() -> None:
    from habitat_core.events import EpisodeStarted
    from habitat_core.runs import in_flight

    def started(index: int, round_: str | None, option: str | None) -> EpisodeStarted:
        return EpisodeStarted(
            agent="gus", department="retail", task_id=str(index), split="validation", seed=0,
            round=round_, model_option=option,
        )  # fmt: skip

    probe = add(
        (),
        started(1, "panel", "e4b-low"),
        started(2, "panel", "e4b-low"),
        started(3, "panel", "e4b-low"),
        done(1, True),
        done(2, False),
    )
    found = in_flight(probe)
    assert found is not None
    assert (found.layer, found.option, found.started, found.completed) == ("model", "e4b-low", 3, 2)
    # B135.6: the step's passes so far, so the panel shows its effect before it is recorded.
    assert found.passed == 1
    rounds = add((), started(3, "lab-s0-2-prompt", None))
    found = in_flight(rounds)
    assert found is not None
    assert (found.layer, found.step) == ("prompt", 2)
    assert in_flight(()) is None
