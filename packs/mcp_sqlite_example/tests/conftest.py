"""Shared fixtures: one library environment and its evaluation suite per test session."""

import pytest
from habitat_core.domain import EnvState, ToolCall

from habitat_pack_library import environment, evaluation
from habitat_pack_library.pack import LibraryEnvironment
from habitat_pack_library.suite import LibrarySuite


@pytest.fixture(scope="session")
def pack() -> LibraryEnvironment:
    return environment("library", {})


@pytest.fixture(scope="session")
def suite(pack: LibraryEnvironment) -> LibrarySuite:
    return evaluation(pack)


def replay(pack: LibraryEnvironment, task_id: str, calls: tuple[ToolCall, ...]) -> EnvState:
    """The state after stepping `calls` from the task's start state."""
    state = pack.reset(task_id, 0)
    for call in calls:
        state = pack.step(state, call).state
    return state
