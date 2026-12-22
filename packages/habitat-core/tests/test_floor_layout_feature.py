"""Step definitions for features/floor_layout.feature (design note 030)."""

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.floor import workspace_layout
from habitat_core.jsonl import Loaded, load
from habitat_core.town import (
    Room,
    Tile,
    TownLayout,
    adjacent,
    find_path,
    office_floor,
    room_at,
    walk_minutes,
    walkable,
)
from habitat_core.workspace import Workspace, process_departments
from tests.floors import reference_layout
from tests.workspaces import reference_workspace

scenarios("floor_layout.feature")

V0_SAMPLE = Path(__file__).parent / "fixtures" / "sample-run-v0.jsonl"
V0_HEAD = "6c2926e78bb5"  # pragma: allowlist secret (the v0 log's head hash)


class Ctx:
    def __init__(self) -> None:
        self.layout: TownLayout = reference_layout()
        self.other: TownLayout | None = None
        self.badges: tuple[str, ...] = ()
        self.path: tuple[Tile, ...] | None = None
        self.minutes = 0
        self.loaded: Loaded | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def room(layout: TownLayout, department: str) -> Room:
    return next(r for r in layout.rooms if r.department == department)


@given("the reference office floor")
def reference(ctx: Ctx) -> None:
    ctx.layout = reference_layout()


@given(parsers.parse("an office floor for {count:d} departments with {seats:d} seats each"))
def small_floor(ctx: Ctx, count: int, seats: int) -> None:
    ctx.layout = office_floor(tuple((f"d{i}", seats) for i in range(count)))


@when("a path is found for an agent with only the telecom badge to a seat in retail")
def telecom_to_retail(ctx: Ctx) -> None:
    ctx.badges = ("telecom",)
    start = room(ctx.layout, "telecom").seats[0]
    ctx.path = find_path(ctx.layout, start, room(ctx.layout, "retail").seats[0], ctx.badges)


@then("there is no path")
def no_path(ctx: Ctx) -> None:
    assert ctx.path is None


@then("no path for that agent to any telecom seat enters another department's room")
def stays_in_badges(ctx: Ctx) -> None:
    start = ctx.layout.spawn[0]
    for seat in room(ctx.layout, "telecom").seats:
        path = find_path(ctx.layout, start, seat, ctx.badges)
        assert path is not None
        entered = {r.department for t in path if (r := room_at(ctx.layout, t)) is not None}
        assert entered <= {"telecom"}


@when("a path is found for an agent with every badge from a retail seat to a banking seat")
def every_badge(ctx: Ctx) -> None:
    ctx.badges = tuple(r.department for r in ctx.layout.rooms)
    ctx.path = find_path(
        ctx.layout,
        room(ctx.layout, "retail").seats[0],
        room(ctx.layout, "banking_knowledge").seats[3],
        ctx.badges,
    )


@then("every step is between adjacent tiles and none is a wall")
def adjacent_steps(ctx: Ctx) -> None:
    assert ctx.path
    start = room(ctx.layout, "retail").seats[0]
    for a, b in zip((start, *ctx.path[:-1]), ctx.path, strict=True):
        assert adjacent(a, b)
    assert all(walkable(ctx.layout, t) for t in ctx.path)


@then("a path from a tile to itself is empty")
def empty_path(ctx: Ctx) -> None:
    seat = room(ctx.layout, "retail").seats[0]
    assert find_path(ctx.layout, seat, seat, ctx.badges) == ()


def _cells(x: int, y: int, width: int, height: int) -> set[tuple[int, int]]:
    return {(i, j) for i in range(x, x + width) for j in range(y, y + height)}


@then("no room or facility overlaps another")
def no_overlap(ctx: Ctx) -> None:
    areas = [_cells(r.x, r.y, r.width, r.height) for r in ctx.layout.rooms] + [
        _cells(f.x, f.y, f.width, f.height) for f in ctx.layout.facilities
    ]
    for i, a in enumerate(areas):
        for b in areas[i + 1 :]:
            assert not a & b


@then("every seat and waiting tile lies inside its room, off the walls")
def seats_inside(ctx: Ctx) -> None:
    for r in ctx.layout.rooms:
        for tile in (*r.seats, *r.waiting):
            assert r.x < tile.x < r.x + r.width - 1
            assert r.y < tile.y < r.y + r.height - 1


@then("every door is in the wall facing the centre")
def doors_face_centre(ctx: Ctx) -> None:
    centre = ctx.layout.width / 2
    for r in ctx.layout.rooms:
        facing = r.x + r.width - 1 if r.x + r.width / 2 < centre else r.x
        assert r.door.x == facing
        assert r.y < r.door.y < r.y + r.height - 1


@then("the floor has a review desk")
def review_desk(ctx: Ctx) -> None:
    assert any(f.kind == "review_desk" for f in ctx.layout.facilities)


@when(
    "a path is found for an agent with the retail and airline badges from a retail seat to "
    "an airline seat"
)
def two_badges(ctx: Ctx) -> None:
    ctx.badges = ("retail", "airline")
    ctx.path = find_path(
        ctx.layout,
        room(ctx.layout, "retail").seats[1],
        room(ctx.layout, "airline").seats[2],
        ctx.badges,
    )


@then("the path passes through the retail door and the airline door")
def through_doors(ctx: Ctx) -> None:
    assert ctx.path is not None
    assert room(ctx.layout, "retail").door in ctx.path
    assert room(ctx.layout, "airline").door in ctx.path


@when("the floor is laid out again for the same departments")
def again(ctx: Ctx) -> None:
    ctx.other = reference_layout()


@then("the two layouts are equal")
def equal(ctx: Ctx) -> None:
    assert ctx.other is not None
    assert ctx.other == ctx.layout
    assert ctx.other.model_dump_json() == ctx.layout.model_dump_json()


@when(parsers.parse("a walk of {tiles:d} tiles is timed at 8 tiles a minute"))
def timed(ctx: Ctx, tiles: int) -> None:
    ctx.minutes = walk_minutes(tuple(Tile(x=i, y=0) for i in range(tiles)), 8)


@then(parsers.parse("it takes {minutes:d} minutes"))
def takes(ctx: Ctx, minutes: int) -> None:
    assert ctx.minutes == minutes


@given("the sample run recorded before Phase 4")
def v0_sample(ctx: Ctx) -> None:
    assert V0_SAMPLE.is_file()


@when("it is checked and folded")
def checked(ctx: Ctx) -> None:
    loaded = load(V0_SAMPLE.read_text(encoding="utf-8"))
    assert isinstance(loaded, Loaded), loaded
    ctx.loaded = loaded


@then("it has no problems and its head hash is unchanged")
def unchanged(ctx: Ctx) -> None:
    assert ctx.loaded is not None
    assert ctx.loaded.state.head.startswith(V0_HEAD)
    assert ctx.loaded.state.layout is not None
    assert ctx.loaded.state.layout.facilities == ()


@given("the reference workspace", target_fixture="workspace")
def the_reference_workspace() -> Workspace:
    return reference_workspace()


@when("its floor is laid out")
def lay_out(ctx: Ctx, workspace: Workspace) -> None:
    ctx.layout = workspace_layout(workspace)


@then("every unit has a room and the process department has none")
def units_only(ctx: Ctx, workspace: Workspace) -> None:
    process = process_departments(workspace.org)
    assert process == {"commerce"}
    units = [d.id for d in workspace.org.departments if d.id not in process]
    assert [r.department for r in ctx.layout.rooms] == units


@then("the floor is as high as two rows of rooms")
def two_rows(ctx: Ctx, workspace: Workspace) -> None:
    units = tuple((d.id, d.seats) for d in workspace.org.departments if d.id != "commerce")
    assert len(units) == 4
    assert ctx.layout == office_floor(units)
    assert {f.kind for f in ctx.layout.facilities} == {"meeting", "review_desk", "coffee"}
