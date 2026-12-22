// Design note 146 §1 (B146.7, B146.22): the floor plan. An open-plan floor inside one outer
// wall: departments as carpeted zones along the back wall (and on along the front when the back
// is full), the lab along the front, the lounge and a desk per person beside it or, when that
// makes the floor narrower, along the back: the floor is as wide as the organisation needs and
// no wider. One aisle between the rows. Pure: the same environment gives the same plan. All
// positions are tiles, with the outer wall's top-left corner at (0, 0).
import { BUSINESS_FUNCTIONS, type BusinessFunction } from "../floor/contract";
import { propOfFunction } from "./atlas";
import type { MapDepartment, MapEnvironment } from "./environment";

export interface Tile {
  readonly x: number;
  readonly y: number;
}

export interface Rect extends Tile {
  readonly w: number;
  readonly h: number;
}

export type ZoneKind = "department" | "lab" | "lounge" | "person";
export type ZoneRow = "back" | "front";
/** What a zone's floor is: slate carpet, the lab's dark floor, or the aisle's own. */
export type ZoneFloor = "carpet" | "dark" | "open";

export interface Occupant {
  readonly kind: "agent" | "person";
  readonly id: string;
}

export interface Seat {
  readonly tile: Tile;
  /** The way its sitter looks: up is towards the back wall, seen from behind. */
  readonly facing: "up" | "down";
  /** Whose seat it is; nobody's at a lab bench, which the agent on trial takes. */
  readonly occupant: Occupant | null;
}

export interface Furniture {
  readonly sprite: string;
  /** The top-left tile of its footprint. */
  readonly tile: Tile;
  readonly w: number;
  readonly h: number;
  readonly variant: string | null;
  /** Takes no floor: a rug, a lamp on a desk. */
  readonly flat: boolean;
  /** Somebody sits on it: a chair, a couch. */
  readonly seat: boolean;
}

export interface Zone {
  /** `department:<id>`, `person:<id>`, `lab` or `lounge`. */
  readonly id: string;
  readonly kind: ZoneKind;
  readonly row: ZoneRow;
  readonly department: string | null;
  readonly person: string | null;
  /** Its carpet: the zone's edge. */
  readonly rect: Rect;
  readonly floor: ZoneFloor;
  /** Where a case stops, and where the process line's spur ends: on the edge at the aisle. */
  readonly stop: Tile;
  /** Where its sign starts, beside the stop. */
  readonly sign: Tile;
  readonly seats: readonly Seat[];
  /** Where a visitor goes, nearest first: an agent studied in the lab, set aside in the lounge,
   * or waiting at a person's desk. None in a department. */
  readonly spots: readonly Tile[];
  /** A department's in-tray. */
  readonly tray: Tile | null;
  /** The lab's sealed booth: the top-left tile of its footprint, two tiles wide. An agent
   * graded under seal is inside it (note 146, open question 1). */
  readonly booth: Tile | null;
  /** A department's one prop, its function's (B146.22). */
  readonly prop: { readonly sprite: string; readonly tile: Tile } | null;
  readonly furniture: readonly Furniture[];
}

export interface FloorPlan {
  /** The floor with its outer wall, in tiles. The back wall's face is rows 1 and 2. */
  readonly width: number;
  readonly height: number;
  /** The open floor between the rows; cases travel along its trunk. */
  readonly aisle: { readonly top: number; readonly trunk: number; readonly bottom: number };
  /** Where cases come from: a door in the left wall on the trunk, a tray inside it. */
  readonly entrance: { readonly door: Tile; readonly tray: Tile };
  readonly zones: readonly Zone[];
  /** A plant on the strip of aisle floor that parts two neighbouring zones. */
  readonly plants: readonly Tile[];
  /** The back wall's columns that are windows. */
  readonly windows: readonly number[];
}

// --- The grid, as the approved mock-ups laid it (design note 146, mock-up version 7) ------------

const BACK = { top: 3, depth: 4 } as const;
const AISLE = { top: 7, trunk: 9, bottom: 11 } as const;
const FRONT = { top: 12, depth: 6 } as const;
const HEIGHT = 19;
/** A zone's width between its neighbours' parting strips, by what it holds. */
const LAB_WIDTH = 17;
const LOUNGE_WIDTH = 8;
const DESK_WIDTH = 8;
/** Room for this many visitors in the lab and the lounge: every agent, up to the number the
 * map draws without scaling (note 146, open question 4). */
const VISITORS = 14;

/** The footprint of each sprite the plan places, in tiles; a test holds it to the atlas. */
export const FOOTPRINT: Readonly<Record<string, readonly [number, number]>> = {
  desk: [2, 1],
  chair: [1, 1],
  "desk-lamp": [1, 1],
  "lab-pegboard": [2, 1],
  "lab-rack": [1, 1],
  "lab-bench": [3, 1],
  "lab-booth": [2, 1],
  "mail-box-stack": [2, 1],
  "break-arcade": [1, 1],
  "break-beanbag": [1, 1],
  "floor-lamp": [1, 1],
  "lobby-couch": [3, 1],
  rug: [3, 2],
  "break-coffee-table": [2, 1],
  "plant-tall": [1, 1],
  "owner-desk": [3, 1],
  "owner-chair": [1, 1],
  bookshelf: [2, 1],
};

function piece(
  sprite: string,
  x: number,
  y: number,
  options: { variant?: string; flat?: boolean; seat?: boolean } = {},
): Furniture {
  const [w, h] = FOOTPRINT[sprite] ?? [1, 1];
  return {
    sprite,
    tile: { x, y },
    w,
    h,
    variant: options.variant ?? null,
    flat: options.flat ?? false,
    seat: options.seat ?? false,
  };
}

function isFunction(value: string | null): value is BusinessFunction {
  return value !== null && (BUSINESS_FUNCTIONS as readonly string[]).includes(value);
}

/** A department's seats: one per agent and person, and one empty desk when it has nobody yet. */
function seatsOf(department: MapDepartment): number {
  return Math.max(1, department.agents.length + department.people.length);
}

/** A department's zone is a tray column, the spur's column, then a desk and a gap per seat; the
 * last gap holds the prop. */
function departmentWidth(department: MapDepartment): number {
  return 2 + 3 * seatsOf(department);
}

function department(department: MapDepartment, x0: number, row: ZoneRow): Zone {
  const top = row === "back" ? BACK.top : FRONT.top;
  const depth = row === "back" ? BACK.depth : FRONT.depth;
  // Along the back wall the desks stand against it; along the front they stand clear of the
  // aisle, their sign and stop on the aisle's side.
  const deskRow = row === "back" ? top : top + 3;
  const edge = row === "back" ? top + depth - 1 : top;
  const occupants: Occupant[] = [
    ...department.agents.map((id) => ({ kind: "agent" as const, id })),
    ...department.people.map((id) => ({ kind: "person" as const, id })),
  ];
  const count = seatsOf(department);
  const desks = Array.from({ length: count }, (_, i) => x0 + 3 + 3 * i);
  return {
    id: `department:${department.id}`,
    kind: "department",
    row,
    department: department.id,
    person: null,
    rect: { x: x0 + 1, y: top, w: departmentWidth(department), h: depth },
    floor: "carpet",
    stop: { x: x0 + 2, y: edge },
    sign: { x: x0 + 3, y: edge },
    seats: desks.flatMap((x, i) => {
      const occupant = occupants[i];
      return occupant
        ? [{ tile: { x: x + 1, y: deskRow + 1 }, facing: "up" as const, occupant }]
        : [];
    }),
    spots: [],
    booth: null,
    tray: { x: x0 + 1, y: top + 2 },
    prop: isFunction(department.function)
      ? { sprite: propOfFunction(department.function), tile: { x: x0 + 2 + 3 * count, y: top + 2 } }
      : null,
    furniture: desks.flatMap((x, i) => [
      piece("desk", x, deskRow),
      piece("chair", x + 1, deskRow + 1, {
        seat: true,
        // A person's chair is not an agent's teal.
        ...(occupants[i]?.kind === "person" ? { variant: "rust" } : {}),
      }),
    ]),
  };
}

/** The free tiles of some rows, the nearest to a column first: where visitors stand. */
function spotsNear(
  centre: number,
  rows: readonly number[],
  from: number,
  to: number,
  taken: readonly Furniture[],
): Tile[] {
  const blocked = new Set(
    taken
      .filter((f) => !f.flat)
      .flatMap((f) =>
        Array.from(
          { length: f.w * f.h },
          (_, i) => `${f.tile.x + (i % f.w)},${f.tile.y + Math.floor(i / f.w)}`,
        ),
      ),
  );
  const columns = Array.from({ length: to - from + 1 }, (_, i) => from + i).sort(
    (a, b) => Math.abs(a - centre) - Math.abs(b - centre) || a - b,
  );
  return rows.flatMap((y) =>
    columns.filter((x) => !blocked.has(`${x},${y}`)).map((x) => ({ x, y })),
  );
}

/** The lab: where a failure is studied and a change is tried. A pegboard, racks and a workbench
 * on a dark floor, and two benches where the old way and the new way get the same case. */
function lab(x0: number): Zone {
  const top = FRONT.top;
  const benches = [x0 + 8, x0 + 13];
  const furniture = [
    piece("lab-pegboard", x0 + 1, top + 2),
    piece("lab-rack", x0 + 3, top + 2),
    piece("lab-rack", x0 + 4, top + 2),
    piece("lab-bench", x0 + 2, top + 5),
    piece("mail-box-stack", x0 + 6, top + 5),
    ...benches.flatMap((x) => [
      piece("desk", x, top + 3),
      piece("desk-lamp", x, top + 3, { variant: "teal", flat: true }),
      piece("chair", x + 1, top + 4, { seat: true }),
    ]),
    piece("break-arcade", x0 + 11, top + 2),
    piece("break-beanbag", x0 + 16, top + 5, { seat: true }),
  ];
  // The booth stands at the lab's far end, behind the second bench.
  const booth = { x: x0 + 15, y: top + 2 };
  return {
    id: "lab",
    kind: "lab",
    row: "front",
    department: null,
    person: null,
    rect: { x: x0 + 1, y: top, w: LAB_WIDTH, h: FRONT.depth },
    floor: "dark",
    stop: { x: x0 + 2, y: top },
    sign: { x: x0 + 6, y: top },
    seats: benches.map((x) => ({ tile: { x: x + 1, y: top + 4 }, facing: "up", occupant: null })),
    // At the workbench, between it and the racks.
    spots: spotsNear(x0 + 3, [top + 4, top + 3], x0 + 1, x0 + 7, furniture).slice(0, VISITORS),
    booth,
    tray: null,
    prop: null,
    furniture,
  };
}

/** The lounge: where an agent sits that is set aside. A couch and plants on open floor. Along
 * the back its couch stands against the wall. */
function lounge(x0: number, row: ZoneRow): Zone {
  const top = row === "back" ? BACK.top : FRONT.top;
  const depth = row === "back" ? BACK.depth : FRONT.depth;
  const edge = row === "back" ? top + depth - 1 : top;
  // The couch's row: clear of the aisle's edge, where the sign is.
  const base = row === "back" ? top : top + 2;
  const furniture = [
    piece("floor-lamp", x0 + 2, base),
    piece("lobby-couch", x0 + 3, base, { seat: true }),
    piece("rug", x0 + 3, base + 1, { flat: true }),
    piece("break-coffee-table", x0 + 4, base + 2),
    piece("plant-tall", x0 + 7, base, { variant: "teal" }),
  ];
  const couch = [x0 + 4, x0 + 3, x0 + 5].map((x) => ({ x, y: base }));
  const standing = row === "back" ? [base + 1, base + 2] : [base + 1, base + 2, base + 3];
  return {
    id: "lounge",
    kind: "lounge",
    row,
    department: null,
    person: null,
    rect: { x: x0 + 1, y: top, w: LOUNGE_WIDTH, h: depth },
    floor: "open",
    stop: { x: x0 + 2, y: edge },
    sign: { x: x0 + 4, y: edge },
    seats: [],
    spots: [...couch, ...spotsNear(x0 + 4, standing, x0 + 1, x0 + 8, furniture)].slice(0, VISITORS),
    booth: null,
    tray: null,
    prop: null,
    furniture,
  };
}

/** A person's desk: where a person decides, and where an agent waits for them. Along the front
 * the agent stands before the desk; along the back the person sits against the wall and the
 * agent stands beside the desk, clear of the sign. */
function desk(person: string, x0: number, row: ZoneRow): Zone {
  const back = row === "back";
  const top = back ? BACK.top : FRONT.top;
  const depth = back ? BACK.depth : FRONT.depth;
  const edge = back ? top + depth - 1 : top;
  const chair = back ? top : top + 3;
  const furniture = [
    piece("owner-chair", x0 + 4, chair, { seat: true }),
    piece("owner-desk", x0 + 3, chair + 1),
    piece("bookshelf", x0 + 7, back ? top : top + 2),
    piece("plant-tall", x0 + 8, chair + 2),
  ];
  return {
    id: `person:${person}`,
    kind: "person",
    row,
    department: null,
    person,
    rect: { x: x0 + 1, y: top, w: DESK_WIDTH, h: depth },
    floor: "carpet",
    stop: { x: x0 + 2, y: edge },
    sign: { x: x0 + 3, y: edge },
    seats: [
      { tile: { x: x0 + 4, y: chair }, facing: "down", occupant: { kind: "person", id: person } },
    ],
    spots: spotsNear(x0 + 4, [back ? chair + 1 : chair + 2], x0 + 1, x0 + 8, furniture),
    booth: null,
    tray: null,
    prop: null,
    furniture,
  };
}

/** A place that is not a department and may stand in either row: the lounge, a person's desk. */
interface Movable {
  readonly width: number;
  readonly make: (row: ZoneRow) => (x0: number) => Zone;
}

function bits(mask: number): number {
  let count = 0;
  for (let rest = mask; rest > 0; rest >>= 1) count += rest & 1;
  return count;
}

export function floorPlan(environment: MapEnvironment): FloorPlan {
  const { departments, people } = environment;
  const pitch = (width: number): number => width + 1;
  const widths = departments.map((d) => pitch(departmentWidth(d)));
  const sum = (from: number, to: number): number =>
    widths.slice(from, to).reduce((total, w) => total + w, 0);
  const movable: readonly Movable[] = [
    { width: pitch(LOUNGE_WIDTH), make: (row) => (x0) => lounge(x0, row) },
    ...people.map((person) => ({
      width: pitch(DESK_WIDTH),
      make: (row: ZoneRow) => (x0: number) => desk(person.id, x0, row),
    })),
  ];
  const moved = (mask: number, at: boolean): readonly Movable[] =>
    movable.filter((_, i) => ((mask >> i) & 1) === (at ? 1 : 0));
  const wide = (items: readonly Movable[]): number =>
    items.reduce((total, item) => total + item.width, 0);

  // The floor is scaled to the organisation: of every way to share the zones between the two
  // rows, the one that makes the narrowest floor. The first `back` departments stand along the
  // back wall and the rest go on along the front; the lab is always in front. Between equally
  // narrow floors: as many departments at the back as that allows, then as few of the lounge
  // and the people's desks moved to the back, the lounge before a desk.
  const masks = Array.from({ length: 2 ** movable.length }, (_, mask) => mask).sort(
    (a, b) => bits(a) - bits(b) || a - b,
  );
  let back = departments.length;
  let atBack = 0;
  let span = Number.POSITIVE_INFINITY;
  for (let k = departments.length; k >= Math.min(1, departments.length); k--) {
    for (const mask of masks) {
      const width = Math.max(
        sum(0, k) + wide(moved(mask, true)),
        sum(k, departments.length) + pitch(LAB_WIDTH) + wide(moved(mask, false)),
      );
      if (width < span) {
        span = width;
        back = k;
        atBack = mask;
      }
    }
  }

  const zones: Zone[] = [];
  const plants: Tile[] = [];
  // A row narrower than the floor spreads its zones evenly along it.
  const place = (
    row: ZoneRow,
    widthsOf: readonly number[],
    make: readonly ((x0: number) => Zone)[],
  ) => {
    const spare = span - widthsOf.reduce((total, w) => total + w, 0);
    const gap = make.length > 0 ? Math.floor(spare / make.length) : 0;
    let x0 = Math.floor(gap / 2);
    for (const [i, zone] of make.entries()) {
      if (i > 0) plants.push({ x: x0, y: (row === "back" ? BACK.top : FRONT.top) + 2 });
      zones.push(zone(x0));
      x0 += (widthsOf[i] ?? 0) + gap;
    }
  };
  place(
    "back",
    [...widths.slice(0, back), ...moved(atBack, true).map((item) => item.width)],
    [
      ...departments.slice(0, back).map((d) => (x0: number) => department(d, x0, "back")),
      ...moved(atBack, true).map((item) => item.make("back")),
    ],
  );
  place(
    "front",
    [...widths.slice(back), pitch(LAB_WIDTH), ...moved(atBack, false).map((item) => item.width)],
    [
      ...departments.slice(back).map((d) => (x0: number) => department(d, x0, "front")),
      lab,
      ...moved(atBack, false).map((item) => item.make("front")),
    ],
  );

  const width = span + 1;
  return {
    width,
    height: HEIGHT,
    aisle: { ...AISLE },
    entrance: { door: { x: 0, y: AISLE.trunk }, tray: { x: 1, y: AISLE.trunk + 1 } },
    zones,
    plants,
    windows: Array.from({ length: width - 2 }, (_, i) => i + 1).filter((x) => x % 3 !== 0),
  };
}

export function zoneOfDepartment(plan: FloorPlan, id: string): Zone | null {
  return plan.zones.find((zone) => zone.department === id) ?? null;
}

export function zoneOfPerson(plan: FloorPlan, id: string): Zone | null {
  return plan.zones.find((zone) => zone.person === id) ?? null;
}
