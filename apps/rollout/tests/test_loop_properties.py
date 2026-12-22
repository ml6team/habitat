"""Properties of the pure loop (design note 015)."""

from hypothesis import given
from hypothesis import strategies as st

from habitat_rollout.core.loop import (
    CallTools,
    LoopSettings,
    LoopState,
    Proposal,
    ProposedCall,
    Stop,
    next_action,
)

names = st.sampled_from(("find", "cancel", "ghost"))
proposals = st.builds(
    Proposal,
    reply=st.sampled_from(("", "hello")),
    calls=st.lists(st.builds(ProposedCall, name=names, arguments=st.just({})), max_size=2).map(
        tuple
    ),
)


@given(st.lists(proposals, max_size=60), st.integers(min_value=1, max_value=20))
def test_no_episode_takes_more_steps_than_its_budget(steps: list[Proposal], budget: int) -> None:
    settings = LoopSettings(max_steps=budget)
    state = LoopState()
    for proposal in steps:
        state, action = next_action(state, proposal, frozenset({"find", "cancel"}), settings)
        if isinstance(action, Stop):
            break
    assert state.steps <= budget


@given(st.lists(proposals, max_size=40))
def test_an_unlisted_tool_is_never_sent(steps: list[Proposal]) -> None:
    state = LoopState()
    for proposal in steps:
        state, action = next_action(state, proposal, frozenset({"find", "cancel"}), LoopSettings())
        if isinstance(action, CallTools):
            assert all(c.name != "ghost" for c in action.calls)
        if isinstance(action, Stop):
            break


def test_titles_are_removed_from_tool_schemas_at_every_depth() -> None:
    from habitat_rollout.core.render import prompt_schema

    schema = {
        "title": "Args",
        "type": "object",
        "properties": {"query": {"title": "Query", "type": "string"}},
    }
    assert prompt_schema(schema) == {"type": "object", "properties": {"query": {"type": "string"}}}


def test_an_argument_called_title_is_kept() -> None:
    from habitat_rollout.core.render import prompt_schema

    schema = {"type": "object", "properties": {"title": {"title": "Title", "type": "string"}}}
    assert prompt_schema(schema) == {"type": "object", "properties": {"title": {"type": "string"}}}
