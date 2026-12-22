// Design note 146 §1 and §8: what to paint where. `floorPicture` turns a floor plan into draws
// from the atlas (floor tiles, the outer wall, furniture, trays, props, plants); `figureDraw`
// gives a figure's. Pure: positions are art pixels with the outer wall's corner at (0, 0), and
// a higher depth paints later. The Phaser adapter paints these and nothing else.
import { type AtlasMeta, type AtlasSprite, frameKey, TILE } from "./atlas";
import type { MapCase } from "./cases";
import type { FloorPlan, Tile, Zone } from "./floor-plan";
import type { Leg } from "./route";
import type { Figure } from "./scene";

export interface Draw {
  readonly sprite: string;
  /** A key of the sprite's frames in the atlas. */
  readonly frame: string;
  /** Mirrored left to right: a figure that walks to the left. */
  readonly flip?: boolean;
  /** The picture's top-left corner, in art pixels. */
  readonly x: number;
  readonly y: number;
  readonly depth: number;
}

export interface Fill {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
  readonly colour: string;
  readonly depth: number;
}

export interface FloorPicture {
  readonly draws: readonly Draw[];
  readonly fills: readonly Fill[];
}

/** The paint order's bands. The process line is painted on the floor, under the wall. */
export const DEPTH = {
  floor: 0,
  shadow: 1,
  flat: 2,
  line: 3,
  sky: 4,
  wall: 5,
  cap: 6,
  /** A thing that stands: this plus the bottom edge of its footprint, in art pixels. */
  objects: 100,
} as const;

/** What shows through a window. */
const SKY = "#b0deee";
/** Tiles of ground painted outside the wall, for the whole floor's margins. */
const MARGIN = { x: 14, y: 8 } as const;
/** A chair its sitter faces away from is painted behind them, under the desk in front. */
const BEHIND_SITTER = -20;

/** One of a tile sprite's numbered frames for a tile: mostly the first, the same every time. */
function pick(sprite: AtlasSprite | undefined, x: number, y: number): string {
  const numbered = Object.keys(sprite?.frames ?? {})
    .filter((name) => /^\d+$/.test(name))
    .sort((a, b) => Number(a) - Number(b));
  const first = numbered[0];
  if (first === undefined) return Object.keys(sprite?.frames ?? {})[0] ?? "0";
  const mixed = (BigInt(x) * 73856093n) ^ (BigInt(y) * 19349663n);
  const hash = Number(((mixed % 100n) + 100n) % 100n);
  if (hash < 70 || numbered.length === 1) return first;
  return numbered[1 + (hash % (numbered.length - 1))] ?? first;
}

function still(sprite: AtlasSprite | undefined, variant: string | null): string {
  const frames = sprite?.frames ?? {};
  const name =
    "default" in frames
      ? "default"
      : (Object.keys(frames).find((k) => !k.includes("@")) ?? "default");
  return frameKey(name, variant);
}

type Cell = "outside" | "wall" | "window" | "floor";

function cells(plan: FloorPlan): (x: number, y: number) => Cell {
  const windows = new Set(plan.windows);
  return (x, y) => {
    if (x < 0 || y < 0 || x >= plan.width || y >= plan.height) return "outside";
    if (x === plan.entrance.door.x && y === plan.entrance.door.y) return "floor";
    const inside = x > 0 && x < plan.width - 1 && y >= 3 && y < plan.height - 1;
    if (inside) return "floor";
    return (y === 1 || y === 2) && windows.has(x) ? "window" : "wall";
  };
}

function floorOf(plan: FloorPlan, x: number, y: number): string {
  const zone: Zone | undefined = plan.zones.find(
    (z) => x >= z.rect.x && x < z.rect.x + z.rect.w && y >= z.rect.y && y < z.rect.y + z.rect.h,
  );
  if (zone?.floor === "carpet") return "floor-carpet";
  if (zone?.floor === "dark") return "floor-rubber";
  return "floor-sidewalk";
}

export function floorPicture(plan: FloorPlan, atlas: AtlasMeta): FloorPicture {
  const at = cells(plan);
  const isWall = (x: number, y: number) => at(x, y) === "wall" || at(x, y) === "window";
  const isFloor = (x: number, y: number) => at(x, y) === "floor";
  // A wall tile with floor in front of it shows its face; the tile above it is the face's top.
  const faceBottom = (x: number, y: number) => isWall(x, y) && isFloor(x, y + 1);
  const faceTop = (x: number, y: number) => isWall(x, y) && faceBottom(x, y + 1);
  const isCap = (x: number, y: number) =>
    at(x, y) === "wall" && !faceBottom(x, y) && !faceTop(x, y);

  const draws: Draw[] = [];
  const fills: Fill[] = [];
  const tile = (sprite: string, frame: string, x: number, y: number, depth: number) =>
    draws.push({ sprite, frame, x: x * TILE, y: y * TILE, depth });

  for (let y = -MARGIN.y; y < plan.height + MARGIN.y; y++) {
    for (let x = -MARGIN.x; x < plan.width + MARGIN.x; x++) {
      const cell = at(x, y);
      if (cell === "outside") {
        // A path leads to the entrance.
        const name = y === plan.entrance.door.y && x < 0 ? "floor-path" : "floor-grass";
        tile(name, pick(atlas.sprites[name], x, y), x, y, DEPTH.floor);
      } else if (cell === "floor") {
        const name = floorOf(plan, x, y);
        tile(name, pick(atlas.sprites[name], x, y), x, y, DEPTH.floor);
        if (faceBottom(x, y - 1)) tile("fx-wall-shadow", "0", x, y, DEPTH.shadow);
      }
      if (faceTop(x, y)) {
        const name = cell === "window" ? "wall-plaster-window" : "wall-plaster-face";
        if (cell === "window") {
          fills.push({
            x: x * TILE,
            y: y * TILE,
            w: TILE,
            h: 2 * TILE,
            colour: SKY,
            depth: DEPTH.sky,
          });
        }
        tile(name, pick(atlas.sprites[name], x, y), x, y, DEPTH.wall);
      }
      if (isCap(x, y)) {
        const mask =
          (isCap(x, y - 1) ? 1 : 0) +
          (isCap(x + 1, y) ? 2 : 0) +
          (isCap(x, y + 1) ? 4 : 0) +
          (isCap(x - 1, y) ? 8 : 0);
        tile("wall-plaster-cap", `m${mask}`, x, y, DEPTH.cap);
      }
    }
  }

  let placed = 0;
  const stand = (name: string, at: Tile, variant: string | null = null, nudge = 0) => {
    const sprite = atlas.sprites[name];
    const [ox, oy] = sprite?.origin ?? [0, 0];
    const deep = sprite?.footprint[1] ?? 1;
    placed += 1;
    draws.push({
      sprite: name,
      frame: still(sprite, variant),
      x: at.x * TILE - ox,
      y: at.y * TILE - oy,
      depth:
        sprite?.layer === "floor"
          ? DEPTH.flat
          : DEPTH.objects + (at.y + deep) * TILE + (sprite?.zbias ?? 0) + nudge + placed * 1e-4,
    });
  };
  for (const zone of plan.zones) {
    for (const furniture of zone.furniture) {
      const sitterFacesFloor =
        furniture.seat &&
        zone.seats.some(
          (s) =>
            s.facing === "down" && s.tile.x === furniture.tile.x && s.tile.y === furniture.tile.y,
        );
      stand(
        furniture.sprite,
        furniture.tile,
        furniture.variant,
        sitterFacesFloor ? BEHIND_SITTER : 0,
      );
    }
    if (zone.prop) stand(zone.prop.sprite, zone.prop.tile);
  }
  for (const plant of plan.plants) stand("plant-tall", plant);
  return { draws, fills };
}

/** The frame a figure shows: seated from behind or from the front, or standing. */
function frameOf(figure: Figure): string {
  if (figure.walk) {
    const way = figure.walk.direction;
    return `walk-${way === "up" || way === "down" ? way : "side"}-${figure.walk.step}`;
  }
  if (figure.pose === "sit") {
    return figure.facing === "up" ? `sit-up-${figure.tile.x % 2}` : "sit-down-0";
  }
  return figure.facing === "up" ? "idle-up-0" : "idle-down-0";
}

/** A figure is one tile wide and two high, its feet on its tile. It paints over what stands
 * behind it and under the back of its own chair. */
export function figureDraw(figure: Figure, _atlas: AtlasMeta): Draw {
  return {
    sprite: figure.body,
    frame: frameKey(frameOf(figure), figure.look),
    // Whole art pixels, so a figure on its way stays sharp.
    x: Math.round(figure.tile.x * TILE),
    y: Math.round(figure.tile.y * TILE) - TILE,
    depth: DEPTH.objects + (figure.tile.y + 1) * TILE + 0.5,
    // The side frames face right.
    ...(figure.walk?.direction === "left" ? { flip: true } : {}),
  };
}

/** The file a figure carries on its way: held in front of it, over the figure. */
export function carriedDraws(figures: readonly Figure[]): Draw[] {
  return figures
    .filter((figure) => figure.walk?.carrying)
    .map((figure) => ({
      sprite: "case-file",
      frame: "default",
      x: Math.round(figure.tile.x * TILE) + (figure.walk?.direction === "left" ? -2 : 6),
      y: Math.round(figure.tile.y * TILE) - 7,
      depth: DEPTH.objects + (figure.tile.y + 1) * TILE + 0.6,
    }));
}

// --- The process line (note 146 §2) ------------------------------------------------------------

/** The line's colours by what the step is: an agent's, a person's, a change. Body and edge. */
export const LINE = {
  agent: ["#2e8c8c", "#1b5c64"],
  person: ["#d8982f", "#a76b1d"],
  change: ["#c2653c", "#8d4027"],
} as const;

export interface LineStyle {
  readonly colours: readonly [string, string];
  /** A step on trial is dashed. */
  readonly dashed: boolean;
}

/** How a leg is drawn: a person's in its own colour; a step a change added or moved in the
 * colour of a change, dashed while the change is on trial (B146.18). */
export function lineStyle(
  leg: Leg,
  change: { readonly changed: ReadonlySet<number>; readonly status: "adopted" | "trial" } | null,
): LineStyle {
  if (change?.changed.has(leg.step)) {
    return { colours: LINE.change, dashed: change.status === "trial" };
  }
  return { colours: leg.kind === "person" ? LINE.person : LINE.agent, dashed: false };
}

const LINE_HALF = 2;
const DASH = 5;

/** A leg as painted rectangles: five art pixels wide through the middle of its tiles, its lower
 * or right pixel darker. Later legs paint over earlier ones. */
export function legFills(leg: Leg, style: LineStyle, order: number): Fill[] {
  const fills: Fill[] = [];
  const depth = DEPTH.line + order * 1e-3;
  const [body, edge] = style.colours;
  for (const [i, from] of leg.points.entries()) {
    const to = leg.points[i + 1];
    if (!to) continue;
    const a = { x: from.x * TILE + TILE / 2, y: from.y * TILE + TILE / 2 };
    const b = { x: to.x * TILE + TILE / 2, y: to.y * TILE + TILE / 2 };
    const across = a.y === b.y;
    const lo = Math.min(across ? a.x : a.y, across ? b.x : b.y) - LINE_HALF;
    const hi = Math.max(across ? a.x : a.y, across ? b.x : b.y) + LINE_HALF + 1;
    const runs: [number, number][] = [];
    if (style.dashed) {
      for (let at = lo; at < hi; at += 2 * DASH) runs.push([at, Math.min(at + DASH, hi)]);
    } else runs.push([lo, hi]);
    for (const [start, end] of runs) {
      const long = end - start;
      fills.push(
        across
          ? { x: start, y: a.y - LINE_HALF, w: long, h: 2 * LINE_HALF, colour: body, depth }
          : { x: a.x - LINE_HALF, y: start, w: 2 * LINE_HALF, h: long, colour: body, depth },
        across
          ? { x: start, y: a.y + LINE_HALF, w: long, h: 1, colour: edge, depth }
          : { x: a.x + LINE_HALF, y: start, w: 1, h: long, colour: edge, depth },
      );
    }
  }
  return fills;
}

// --- Cases as files (note 146 §4) --------------------------------------------------------------

/** A case is a yellow file: in a tray while it waits, on the desk of whoever has it. What else
 * changes with the run is painted here too: the trays, full while a case waits in them, and
 * the lab's booth, sealed while an agent is graded in it. */
export function caseDraws(
  plan: FloorPlan,
  cases: readonly MapCase[],
  figures: readonly Figure[],
  atlas: AtlasMeta,
): Draw[] {
  const draws: Draw[] = [];
  const tray = atlas.sprites.tray;
  const [tx, ty] = tray?.origin ?? [0, 0];
  const waiting = new Set(
    cases.flatMap((c) => c.steps.filter((s) => s.status === "queued").map((s) => s.department)),
  );
  const entering = cases.some((c) => c.steps.length === 1 && c.steps[0]?.status === "queued");
  const trayAt = (at: Tile, full: boolean, order: number) =>
    draws.push({
      sprite: "tray",
      frame: full ? "default" : "empty",
      x: at.x * TILE - tx,
      y: at.y * TILE - ty,
      depth: DEPTH.objects + (at.y + 1) * TILE + order * 1e-4,
    });
  for (const [i, zone] of plan.zones.entries()) {
    if (zone.tray) trayAt(zone.tray, zone.department !== null && waiting.has(zone.department), i);
    // The lab's booth: its blind is down and its lamp lit while an agent is inside.
    if (zone.booth) {
      const booth = atlas.sprites["lab-booth"];
      const [bx, by] = booth?.origin ?? [0, 0];
      draws.push({
        sprite: "lab-booth",
        frame: figures.some((f) => f.pose === "inside" && f.zone === zone.id)
          ? "sealed"
          : "default",
        x: zone.booth.x * TILE - bx,
        y: zone.booth.y * TILE - by,
        depth: DEPTH.objects + (zone.booth.y + 1) * TILE,
      });
    }
  }
  trayAt(plan.entrance.tray, entering, plan.zones.length);

  // On a desk the file lies left of the screen; the desk is the tile left of and behind a seat
  // whose sitter faces the wall, and in front of one whose sitter faces the floor.
  const onDesk = (seat: Tile, facing: "up" | "down") =>
    draws.push(
      facing === "up"
        ? {
            sprite: "case-file",
            frame: "default",
            x: (seat.x - 1) * TILE + 2,
            y: (seat.y - 1) * TILE - 9,
            depth: DEPTH.objects + seat.y * TILE + 2,
          }
        : {
            sprite: "case-file",
            frame: "default",
            x: (seat.x - 1) * TILE + 34,
            y: (seat.y + 1) * TILE - 13,
            depth: DEPTH.objects + (seat.y + 2) * TILE + 2,
          },
    );
  // B146.14: on trial, the old way and the new way each have the same case on their bench.
  for (const figure of figures) {
    if (figure.way !== null && figure.pose === "sit") onDesk(figure.tile, "up");
  }
  for (const found of cases) {
    if (found.trial) continue;
    if (found.request !== null && found.at.person !== null) {
      const desk = plan.zones.find((z) => z.id === `person:${found.at.person}`)?.seats[0];
      if (desk) onDesk(desk.tile, desk.facing);
      continue;
    }
    const step = found.steps.find((s) => s.status === "working");
    const holder = step?.agent ? figures.find((f) => f.id === step.agent) : undefined;
    // Only while its agent sits at a desk: an agent in the lab or the lounge left it behind.
    if (holder && holder.pose === "sit" && holder.facing === "up") onDesk(holder.tile, "up");
  }
  return draws;
}
