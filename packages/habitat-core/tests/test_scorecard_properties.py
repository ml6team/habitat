"""Properties of the scorecard (design note 062): B062.7 and B059.12."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.events import EpisodeCompleted, EpisodeStarted, Log, TaskQueued
from habitat_core.floor_types import UsageTotals
from habitat_core.scorecard import scorecard
from tests import layer_logs as lg

episodes = st.lists(
    st.tuples(
        st.sampled_from(["ava", "ben", "cleo"]),
        st.booleans(),
        st.none() | st.integers(min_value=0, max_value=5000),
        st.none() | st.floats(min_value=0, max_value=300, allow_nan=False),
    ),
    max_size=30,
)
HOMES = {"ava": "retail", "ben": "telecom", "cleo": "banking_knowledge"}


def run(found: list[tuple[str, bool, int | None, float | None]]) -> Log:
    log = lg.started()
    for n, (agent, passed, tokens, seconds) in enumerate(found):
        department = HOMES[agent]
        log = lg.add(log, TaskQueued(department=department, task_id=str(n)))
        log = lg.add(
            log,
            EpisodeStarted(
                agent=agent, department=department, task_id=str(n), split="train", seed=0
            ),
        )
        log = lg.add(
            log,
            EpisodeCompleted(
                agent=agent, department=department, task_id=str(n), passed=passed,
                reward_basis=("DB",), seconds=seconds,
                usage=None if tokens is None else UsageTotals(calls=1, input_tokens=tokens),
            ),
        )  # fmt: skip
    return log


@settings(max_examples=80, deadline=None)
@given(episodes)
def test_every_scope_folds_its_own_episodes(
    found: list[tuple[str, bool, int | None, float | None]],
) -> None:
    """B062.7: counts add up across scopes; every rate is a ratio of the scope's own sums."""
    view = scorecard(run(found))
    environment = view.environment
    assert environment.episodes == len(found) == sum(a.episodes for a in view.agents)
    assert environment.episodes == sum(d.episodes for d in view.departments)
    assert environment.passes == sum(a.passes for a in view.agents)
    assert environment.tokens.total == sum(a.tokens.total for a in view.agents)
    for card in (environment, *view.agents, *view.departments):
        expected = card.passes / card.episodes if card.episodes else None
        assert card.success == expected
        used = card.tokens.episodes
        assert card.tokens.per_episode == (card.tokens.total / used if used else None)


@settings(max_examples=40, deadline=None)
@given(episodes)
def test_the_fold_is_the_same_twice(
    found: list[tuple[str, bool, int | None, float | None]],
) -> None:
    """B059.12: folding the same log twice gives equal scorecards."""
    log = run(found)
    assert scorecard(log).model_dump_json() == scorecard(log).model_dump_json()


def test_a_department_weighs_its_episodes_not_its_agents() -> None:
    """B062.7: one busy agent and one idle one do not weigh alike."""
    found = [("ava", True, None, None)] * 8 + [("cleo", False, None, None)] * 2
    log = run([(a, p, t, s) for a, p, t, s in found])
    view = scorecard(log)
    rates = [a.success for a in view.agents if a.success is not None]
    assert view.environment.success == 0.8
    assert sum(rates) / len(rates) == 0.5
