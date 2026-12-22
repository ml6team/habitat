"""Properties of the office floor and its paths (design note 030, B030.2 and B030.3)."""

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_core.town import adjacent, find_path, office_floor, room_at, walkable


@settings(max_examples=40, deadline=None)
@given(count=st.integers(min_value=1, max_value=8), seats=st.integers(min_value=1, max_value=6))
def test_b030_3_rooms_and_facilities_never_overlap(count: int, seats: int) -> None:
    layout = office_floor(tuple((f"d{i}", seats) for i in range(count)))
    cells: set[tuple[int, int]] = set()
    areas = [(r.x, r.y, r.width, r.height) for r in layout.rooms] + [
        (f.x, f.y, f.width, f.height) for f in layout.facilities
    ]
    for x, y, w, h in areas:
        area = {(i, j) for i in range(x, x + w) for j in range(y, y + h)}
        assert not cells & area
        cells |= area
        assert x > 0
        assert y > 0
        assert x + w < layout.width
        assert y + h < layout.height
    assert any(f.kind == "review_desk" for f in layout.facilities)
    for r in layout.rooms:
        assert len(r.seats) == seats
        assert all(walkable(layout, s) for s in (*r.seats, *r.waiting, r.door))


@settings(max_examples=40, deadline=None)
@given(
    count=st.integers(min_value=2, max_value=6),
    pick=st.data(),
)
def test_b030_2_paths_step_between_adjacent_walkable_tiles(count: int, pick: st.DataObject) -> None:
    layout = office_floor(tuple((f"d{i}", 3) for i in range(count)))
    a = pick.draw(st.sampled_from(layout.rooms))
    b = pick.draw(st.sampled_from(layout.rooms))
    start = pick.draw(st.sampled_from(a.seats))
    goal = pick.draw(st.sampled_from(b.seats))
    badges = (a.department, b.department)
    path = find_path(layout, start, goal, badges)
    assert path is not None
    previous = (start, *path[:-1]) if path else ()
    for x, y in zip(previous, path, strict=True):
        assert adjacent(x, y)
    assert all(walkable(layout, t) for t in path)
    entered = {r.department for t in path if (r := room_at(layout, t)) is not None}
    assert entered <= set(badges)
    assert find_path(layout, start, start, badges) == ()
