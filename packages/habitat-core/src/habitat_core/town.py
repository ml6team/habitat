"""The town's tile grid as values: rooms, doors, seats, and pure path finding.

Rooms are walled rectangles entered through one door tile. Everything outside a
room is open ground, except facilities and, on an office floor, the outer wall.
`default_layout` places departments in a row above a square (Phase 0, note 008);
`office_floor` lays out one enterprise floor from the organisation (note 030).
"""

import math
from collections import deque
from collections.abc import Iterable
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Tile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    x: int
    y: int

    def __hash__(self) -> int:
        return hash((self.x, self.y))


def _empty(value: object) -> bool:
    """Fields added after v0 are omitted when empty, so v0 layouts keep their hashes."""
    return value is None or value == () or value is False


class Room(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    department: str
    x: int
    y: int
    width: int
    height: int
    door: Tile
    seats: tuple[Tile, ...]
    # Added in Phase 4 (design note 030): where queued customers wait.
    waiting: tuple[Tile, ...] = Field(default=(), exclude_if=_empty)


# Design note 145 §2b: `library` and `sealed_room` are the two learning places added to a town
# drawn from the constitution; a recorded layout without them draws without them (B145.14).
FacilityKind = Literal["meeting", "review_desk", "coffee", "library", "sealed_room"]


class Facility(BaseModel):
    """A shared area in the centre column. Its tiles are furniture: nobody walks through."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: FacilityKind
    x: int
    y: int
    width: int
    height: int
    seats: tuple[Tile, ...] = Field(default=(), exclude_if=_empty)
    counter: Tile | None = Field(default=None, exclude_if=_empty)


class TownLayout(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    width: int
    height: int
    rooms: tuple[Room, ...]
    spawn: tuple[Tile, ...]
    # Added in Phase 4 (design note 030): the centre column, and an outer wall.
    facilities: tuple[Facility, ...] = Field(default=(), exclude_if=_empty)
    border: bool = Field(default=False, exclude_if=_empty)


ROOM_WIDTH = 7
ROOM_HEIGHT = 6
GAP = 1
SQUARE_HEIGHT = 5
SEATS_PER_ROOM = 3


def adjacent(a: Tile, b: Tile) -> bool:
    return abs(a.x - b.x) + abs(a.y - b.y) == 1


def _inside(room: Room, tile: Tile) -> bool:
    return room.x <= tile.x < room.x + room.width and room.y <= tile.y < room.y + room.height


def _on_wall(room: Room, tile: Tile) -> bool:
    return _inside(room, tile) and (
        tile.x in (room.x, room.x + room.width - 1) or tile.y in (room.y, room.y + room.height - 1)
    )


def room_at(layout: TownLayout, tile: Tile) -> Room | None:
    return next((room for room in layout.rooms if _inside(room, tile)), None)


def in_bounds(layout: TownLayout, tile: Tile) -> bool:
    return 0 <= tile.x < layout.width and 0 <= tile.y < layout.height


def facility_at(layout: TownLayout, tile: Tile) -> Facility | None:
    return next(
        (
            f
            for f in layout.facilities
            if f.x <= tile.x < f.x + f.width and f.y <= tile.y < f.y + f.height
        ),
        None,
    )


def _on_border(layout: TownLayout, tile: Tile) -> bool:
    return layout.border and (tile.x in (0, layout.width - 1) or tile.y in (0, layout.height - 1))


def walkable(layout: TownLayout, tile: Tile) -> bool:
    if not in_bounds(layout, tile) or _on_border(layout, tile):
        return False
    if facility_at(layout, tile) is not None:
        return False
    room = room_at(layout, tile)
    return room is None or tile == room.door or not _on_wall(room, tile)


def _furniture(layout: TownLayout, tile: Tile) -> bool:
    """On an office floor, workstations and waiting spots are someone's place: a path ends
    at one but never crosses one, so walks keep to the walking row (note 030)."""
    return layout.border and any(tile in r.seats or tile in r.waiting for r in layout.rooms)


def passable(
    layout: TownLayout,
    tile: Tile,
    badges: frozenset[str] | None,
    goals: frozenset[Tile] = frozenset(),
) -> bool:
    """Walkable, and inside a room only for holders of its department's badge (note 030)."""
    if not walkable(layout, tile):
        return False
    if tile not in goals and _furniture(layout, tile):
        return False
    if badges is None:
        return True
    room = room_at(layout, tile)
    return room is None or room.department in badges


def _neighbours(tile: Tile) -> tuple[Tile, ...]:
    return (
        Tile(x=tile.x, y=tile.y - 1),
        Tile(x=tile.x + 1, y=tile.y),
        Tile(x=tile.x, y=tile.y + 1),
        Tile(x=tile.x - 1, y=tile.y),
    )


def find_path(
    layout: TownLayout,
    start: Tile,
    goal: Tile,
    badges: Iterable[str] | None = None,
) -> tuple[Tile, ...] | None:
    """Shortest walkable path from start to goal, excluding start. Breadth-first, so
    the result is deterministic for equal inputs. `()` when start equals goal. With
    `badges`, rooms of other departments are closed (note 030)."""
    allowed = frozenset(badges) if badges is not None else None
    if start == goal:
        return ()
    ends = frozenset({goal})
    if not passable(layout, goal, allowed, ends):
        return None
    came_from: dict[Tile, Tile] = {}
    seen = {start}
    frontier = deque([start])
    while frontier:
        current = frontier.popleft()
        for step in _neighbours(current):
            if step in seen or not passable(layout, step, allowed, ends):
                continue
            seen.add(step)
            came_from[step] = current
            if step == goal:
                return _unwind(came_from, start, goal)
            frontier.append(step)
    return None


def paths_from(
    layout: TownLayout, start: Tile, goals: Iterable[Tile], badges: Iterable[str] | None
) -> dict[Tile, tuple[Tile, ...]]:
    """Shortest paths from `start` to each reachable goal, by one breadth-first search:
    the same paths `find_path` returns, for many goals at once."""
    allowed = frozenset(badges) if badges is not None else None
    wanted = frozenset(goals)
    found: dict[Tile, tuple[Tile, ...]] = {start: ()} if start in wanted else {}
    came_from: dict[Tile, Tile] = {}
    seen = {start}
    frontier = deque([start])
    while frontier and len(found) < len(wanted):
        current = frontier.popleft()
        for step in _neighbours(current):
            if step in seen or not passable(layout, step, allowed, wanted):
                continue
            seen.add(step)
            came_from[step] = current
            if step in wanted:
                # A goal is somewhere to stop, not a way through.
                found[step] = _unwind(came_from, start, step)
                continue
            frontier.append(step)
    return found


def walk_minutes(path: tuple[Tile, ...], tiles_per_minute: int) -> int:
    """Walking time stands for the cost of switching context (note 030)."""
    return math.ceil(len(path) / max(tiles_per_minute, 1))


def seat_room(layout: TownLayout, seat: Tile) -> Room | None:
    return next((room for room in layout.rooms if seat in room.seats), None)


def _unwind(came_from: dict[Tile, Tile], start: Tile, goal: Tile) -> tuple[Tile, ...]:
    path = [goal]
    while path[-1] in came_from and came_from[path[-1]] != start:
        path.append(came_from[path[-1]])
    return tuple(reversed(path))


def default_layout(departments: tuple[str, ...]) -> TownLayout:
    """Departments in a row, each a walled room with its door facing the square below."""
    width = GAP + len(departments) * (ROOM_WIDTH + GAP)
    rooms = tuple(
        _room(name, GAP + i * (ROOM_WIDTH + GAP), GAP) for i, name in enumerate(departments)
    )
    square_y = GAP + ROOM_HEIGHT + 1
    spawn = tuple(Tile(x=x, y=square_y + 2) for x in range(1, width - 1))
    return TownLayout(width=width, height=square_y + SQUARE_HEIGHT, rooms=rooms, spawn=spawn)


def _room(department: str, x: int, y: int) -> Room:
    door = Tile(x=x + ROOM_WIDTH // 2, y=y + ROOM_HEIGHT - 1)
    seats = tuple(Tile(x=x + 1 + 2 * i, y=y + 1) for i in range(SEATS_PER_ROOM))
    return Room(
        department=department,
        x=x,
        y=y,
        width=ROOM_WIDTH,
        height=ROOM_HEIGHT,
        door=door,
        seats=seats,
    )


# --- The office floor (design note 030) ---------------------------------------------------

FLOOR_ROOM_HEIGHT = 11
DESK_PITCH = 5
CENTRE_WIDTH = 8
SIDE_CORRIDOR = 2
ROW_CORRIDOR = 3
HEADER_ROWS = 2
SEAT_ROW = 6
WALK_ROW = 7
WAITING_ROW = 8
FACILITY_ROWS: tuple[tuple[FacilityKind, int], ...] = (
    ("meeting", 6),
    ("review_desk", 8),
    ("coffee", 7),
)


def floor_room_width(seats: int) -> int:
    return DESK_PITCH * seats + 4


def office_floor(departments: tuple[tuple[str, int], ...]) -> TownLayout:
    """One enterprise floor: two rooms per row beside a centre column (note 030).

    `departments` are (id, workstations) in organisation order. Every room has the
    width of the widest, so the columns align.
    """
    if not departments:
        raise ValueError("an office floor needs at least one department")
    width = floor_room_width(max(seats for _, seats in departments))
    rows = math.ceil(len(departments) / 2)
    left = 2
    centre = left + width + SIDE_CORRIDOR
    right = centre + CENTRE_WIDTH + SIDE_CORRIDOR
    top = 1 + HEADER_ROWS
    bottom = top + rows * FLOOR_ROOM_HEIGHT + (rows - 1) * ROW_CORRIDOR
    rooms = tuple(
        _floor_room(
            name,
            seats,
            x=left if i % 2 == 0 else right,
            y=top + (i // 2) * (FLOOR_ROOM_HEIGHT + ROW_CORRIDOR),
            width=width,
            door_on_right=i % 2 == 0,
        )
        for i, (name, seats) in enumerate(departments)
    )
    facilities = _facilities(centre, top, bottom)
    corridors = (left + width, right - 1)
    spawn = tuple(Tile(x=x, y=y) for x in corridors for y in range(top, bottom))
    return TownLayout(
        width=right + width + 2,
        height=bottom + 2,
        rooms=rooms,
        spawn=spawn,
        facilities=facilities,
        border=True,
    )


def _floor_room(
    department: str, seats: int, *, x: int, y: int, width: int, door_on_right: bool
) -> Room:
    door = Tile(x=x + width - 1 if door_on_right else x, y=y + WALK_ROW)
    return Room(
        department=department,
        x=x,
        y=y,
        width=width,
        height=FLOOR_ROOM_HEIGHT,
        door=door,
        seats=tuple(Tile(x=x + 3 + DESK_PITCH * i, y=y + SEAT_ROW) for i in range(seats)),
        waiting=tuple(Tile(x=wx, y=y + WAITING_ROW) for wx in range(x + width // 2, x + width - 2)),
    )


def _facilities(x: int, top: int, bottom: int) -> tuple[Facility, ...]:
    """Meeting nook, review desk and coffee area, top to bottom; the review desk is centred
    on the floor and always present, the others only where they fit."""
    review_height = dict(FACILITY_ROWS)["review_desk"]
    review_y = (top + bottom) // 2 - review_height // 2
    review = Facility(
        kind="review_desk",
        x=x,
        y=review_y,
        width=CENTRE_WIDTH,
        height=review_height,
        seats=(Tile(x=x + CENTRE_WIDTH // 2, y=review_y + 4),),
        counter=Tile(x=x + CENTRE_WIDTH // 2, y=review_y + 2),
    )
    found = [review]
    meeting_height = dict(FACILITY_ROWS)["meeting"]
    if review_y - top - 2 >= meeting_height:
        found.insert(
            0, Facility(kind="meeting", x=x, y=top, width=CENTRE_WIDTH, height=meeting_height)
        )
    coffee_height = dict(FACILITY_ROWS)["coffee"]
    coffee_y = bottom - coffee_height
    if coffee_y - (review_y + review_height) >= 2:
        found.append(
            Facility(kind="coffee", x=x, y=coffee_y, width=CENTRE_WIDTH, height=coffee_height)
        )
    return tuple(found)
