"""Property tests for design note 001 (B001.8 to B001.12) and the town rules."""

from itertools import pairwise

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.artefacts import artifact_id
from habitat_core.events import ClockAdvanced, Log
from habitat_core.jsonl import Loaded, export_jsonl, load
from habitat_core.state import check, fold, state_json
from habitat_core.town import Tile, adjacent, default_layout, find_path, walkable

from .factories import add, short_run

kinds = st.sampled_from(["prompt", "harness_profile", "env_stack", "improver_config"])
levels = st.integers(min_value=0, max_value=3)
contents = st.text(max_size=200)


@given(kinds, levels, contents)
def test_artifact_id_is_stable(kind: str, level: int, content: str) -> None:
    assert artifact_id(kind, level, content) == artifact_id(kind, level, content)
    assert artifact_id(kind, level, content).startswith("sha256:")


@given(kinds, levels, contents, contents)
def test_artifact_id_separates_content(kind: str, level: int, a: str, b: str) -> None:
    assert (artifact_id(kind, level, a) == artifact_id(kind, level, b)) == (a == b)


def extended(minutes: list[int]) -> Log:
    log = short_run()
    for minute in minutes:
        log = add(log, ClockAdvanced(minute=minute))
    return log


@settings(max_examples=30)
@given(st.lists(st.integers(min_value=0, max_value=10_000), max_size=15))
def test_appended_logs_check_clean_and_round_trip(minutes: list[int]) -> None:
    log = extended(minutes)
    assert check(log) == ()
    text = export_jsonl(log)
    loaded = load(text)
    assert isinstance(loaded, Loaded)
    assert loaded.log == log
    assert export_jsonl(loaded.log) == text
    assert state_json(fold(log)) == state_json(loaded.state)


departments = st.lists(
    st.sampled_from(["retail", "telecom", "airline", "banking_knowledge", "claims", "hr"]),
    min_size=1,
    max_size=6,
    unique=True,
)


@settings(max_examples=40)
@given(departments, st.data())
def test_paths_are_walkable_and_contiguous(names: list[str], data: st.DataObject) -> None:
    town = default_layout(tuple(names))
    tiles = [
        Tile(x=x, y=y)
        for x in range(town.width)
        for y in range(town.height)
        if walkable(town, Tile(x=x, y=y))
    ]
    start = data.draw(st.sampled_from(tiles))
    goal = data.draw(st.sampled_from(tiles))
    path = find_path(town, start, goal)
    assert path is not None, "every walkable tile is reachable"
    if start == goal:
        assert path == ()
        return
    assert path[-1] == goal
    assert adjacent(start, path[0])
    assert all(adjacent(a, b) for a, b in pairwise(path))
    assert all(walkable(town, t) for t in path)


@settings(max_examples=20)
@given(departments)
def test_every_room_has_a_reachable_seat(names: list[str]) -> None:
    town = default_layout(tuple(names))
    assert len(town.rooms) == len(names)
    for room in town.rooms:
        assert room.seats
        assert find_path(town, town.spawn[0], room.seats[0]) is not None
