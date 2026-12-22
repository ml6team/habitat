"""State differences as JSON Pointer paths (design notes 013, 014)."""

from hypothesis import given
from hypothesis import strategies as st
from pydantic import JsonValue

from habitat_core.diff import StateChange, diff

json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=5),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=4), children, max_size=4)
    ),
    max_leaves=20,
)


def test_changed_and_added_leaves_are_reported_with_paths() -> None:
    before: JsonValue = {"orders": {"#W1": {"status": "pending"}}, "a/b": [1, 2]}
    after: JsonValue = {"orders": {"#W1": {"status": "cancelled"}, "#W2": 1}, "a/b": [1]}
    assert diff(before, after) == (
        StateChange(path="/a~1b/1", before=2, after=None),
        StateChange(path="/orders/#W1/status", before="pending", after="cancelled"),
        StateChange(path="/orders/#W2", before=None, after=1),
    )


@given(json_values)
def test_a_document_has_no_differences_from_itself(value: JsonValue) -> None:
    assert diff(value, value) == ()


@given(json_values, json_values, st.integers(min_value=0, max_value=5))
def test_the_limit_takes_a_prefix_of_the_full_diff(
    before: JsonValue, after: JsonValue, limit: int
) -> None:
    full = diff(before, after, limit=10_000)
    assert diff(before, after, limit=limit) == full[:limit]
