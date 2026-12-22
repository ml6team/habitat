"""B107.10 as properties: the merge is deterministic, keeps ids unique, puts counts on the item
version they name, prunes harmful reflection items, flags harmful people's items and never
exceeds the cap (design note 107 §4). Pure."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.context import PLAYBOOK_LIMIT, PlaybookItem, item_version
from habitat_core.playbook import (
    AddItem,
    DeleteItem,
    Delta,
    ItemCount,
    UpdateItem,
    merge,
)
from tests.context_samples import item

EVIDENCE = ("e1", "e2", "e3")
WORDS = ("order", "refund", "lookup", "confirm", "address", "exchange", "cancel", "user", "date")
DEPARTMENTS = frozenset({"retail"})

texts = st.lists(st.sampled_from(WORDS), min_size=2, max_size=6).map(
    lambda words: " ".join(words).capitalize() + "."
)
episodes = st.lists(st.sampled_from((*EVIDENCE, "v1")), min_size=0, max_size=3).map(tuple)


@st.composite
def playbooks(draw: st.DrawFn) -> tuple[PlaybookItem, ...]:
    size = draw(st.integers(min_value=0, max_value=PLAYBOOK_LIMIT))
    return tuple(
        item(
            f"p{i}",
            draw(texts),
            source=draw(st.sampled_from(("reflection", "reflection", "person"))),
            helpful=draw(st.integers(0, 3)),
            harmful=draw(st.integers(0, 3)),
        )
        for i in range(1, size + 1)
    )


@st.composite
def deltas(draw: st.DrawFn, ids: tuple[str, ...]) -> tuple[Delta, ...]:
    found: list[Delta] = []
    for _ in range(draw(st.integers(0, 6))):
        kind = draw(st.sampled_from(("add", "update", "delete")))
        target = draw(st.sampled_from((*ids, "p999")))
        if kind == "add":
            found.append(
                AddItem.model_validate(
                    {
                        "op": "add",
                        "type": "strategy",
                        "scope": {"department": draw(st.sampled_from(("retail", "airline")))},
                        "text": draw(texts),
                        "episodes": list(draw(episodes)),
                    }
                )
            )
        elif kind == "update":
            found.append(
                UpdateItem(op="update", id=target, text=draw(texts), episodes=draw(episodes))
            )
        else:
            found.append(DeleteItem(op="delete", id=target, reason="no longer useful"))
    return tuple(found)


@st.composite
def cases(
    draw: st.DrawFn,
) -> tuple[tuple[PlaybookItem, ...], tuple[Delta, ...], tuple[ItemCount, ...]]:
    playbook = draw(playbooks())
    ids = tuple(i.id for i in playbook) or ("p1",)
    counts = tuple(
        ItemCount(
            item=i.id,
            version=item_version(i),
            helpful=draw(st.integers(0, 2)),
            harmful=draw(st.integers(0, 2)),
        )
        for i in playbook
        if draw(st.booleans())
    )
    return playbook, draw(deltas(ids)), counts


def _merge(case: tuple[tuple[PlaybookItem, ...], tuple[Delta, ...], tuple[ItemCount, ...]]):
    playbook, found, counts = case
    return merge(
        playbook, found, evidence=frozenset(EVIDENCE), departments=DEPARTMENTS, counts=counts
    )


@settings(max_examples=200, deadline=None)
@given(cases())
def test_the_merge_is_deterministic_unique_and_capped(case) -> None:
    first, second = _merge(case), _merge(case)
    assert first == second
    ids = [i.id for i in first.playbook]
    assert len(ids) == len(set(ids))
    assert len(first.playbook) <= PLAYBOOK_LIMIT
    for found in first.playbook:
        assert set(found.episodes) <= {*EVIDENCE, "e0"}
        assert found.scope.department in DEPARTMENTS


@settings(max_examples=200, deadline=None)
@given(cases())
def test_harmful_reflection_items_leave_and_people_s_stay(case) -> None:
    playbook, _, _ = case
    merged = _merge(case)
    for found in merged.playbook:
        if found.source == "reflection":
            assert found.harmful <= found.helpful
    people = {i.id for i in playbook if i.source == "person"}
    assert people <= {i.id for i in merged.playbook}


@settings(max_examples=200, deadline=None)
@given(cases())
def test_counts_land_on_the_version_they_name(case) -> None:
    playbook, _, counts = case
    merged = merge(playbook, (), evidence=frozenset(), departments=DEPARTMENTS, counts=counts)
    added = {c.item: c for c in counts}
    before = {i.id: i for i in playbook}
    for found in merged.playbook:
        count = added.get(found.id)
        old = before[found.id]
        expected_helpful = old.helpful + (count.helpful if count else 0)
        expected_harmful = old.harmful + (count.harmful if count else 0)
        assert (found.helpful, found.harmful) == (expected_helpful, expected_harmful)
