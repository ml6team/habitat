// Design note 146 §4 and §6 (B146.13, B146.19): motion. A figure walks along the process line
// when a logged event changes its place, and an agent carries a case to the next department
// when it hands one on. A trip starts at an event and takes a fixed time; where a figure is at
// a second follows from the trips and that second alone. Pure: no clock is read here.
import type { Envelope } from "../domain/types";
import { EMPTY_NOW, nowOf, stepNow } from "../floor/agent-now";
import type { Vocabulary } from "../floor/contract";
import { STEP_OF_PROCESS } from "./cases";
import type { MapEnvironment } from "./environment";
import type { FloorPlan, Tile, Zone } from "./floor-plan";
import { type Figure, sceneFrom } from "./scene";

/** One walk of one figure, starting at an event. */
export interface Trip {
  /** The scene figure that walks. */
  readonly figure: string;
  /** How many of the log's events are applied when it sets off. */
  readonly index: number;
  /** Tile to tile, every leg straight; it ends on the figure's scene tile. */
  readonly path: readonly Tile[];
  /** It carries a case file up to this waypoint of the path; 0 carries nothing. */
  readonly carries: number;
  /** Seconds it waits at its start before it sets off: the second figure of an agent on
   * trial follows the first, so the two read as two. */
  readonly delay?: number;
}

/** Tiles a second. */
export const WALK_SPEED = 7;
/** No walk one way takes longer than this, however far: a long one is walked faster. */
export const WALK_SECONDS = 3;
/** How long the old way's figure waits before it follows the new way's to the benches. */
export const FOLLOW_SECONDS = 0.5;
/** Walk frames a second. */
const STEPS_PER_SECOND = 8;

function same(a: Tile, b: Tile): boolean {
  return a.x === b.x && a.y === b.y;
}

function zoneAt(plan: FloorPlan, tile: Tile): Zone | null {
  return (
    plan.zones.find(
      (z) =>
        tile.x >= z.rect.x &&
        tile.x < z.rect.x + z.rect.w &&
        tile.y >= z.rect.y &&
        tile.y < z.rect.y + z.rect.h,
    ) ?? null
  );
}

/** The tiles of a zone nobody walks through: its furniture, tray, prop and booth. A chair or
 * a couch is no obstacle: it is where one sits. */
function blockedOf(zone: Zone): ReadonlySet<string> {
  const blocked = new Set<string>();
  for (const f of zone.furniture) {
    if (f.flat || f.seat) continue;
    for (let i = 0; i < f.w * f.h; i++) {
      blocked.add(`${f.tile.x + (i % f.w)},${f.tile.y + Math.floor(i / f.w)}`);
    }
  }
  if (zone.tray) blocked.add(`${zone.tray.x},${zone.tray.y}`);
  if (zone.prop) blocked.add(`${zone.prop.tile.x},${zone.prop.tile.y}`);
  if (zone.booth) {
    blocked.add(`${zone.booth.x},${zone.booth.y}`);
    blocked.add(`${zone.booth.x + 1},${zone.booth.y}`);
  }
  return blocked;
}

/** From a tile of a zone to the trunk: a side step to a column that is clear down to the
 * zone's edge at the aisle, along that edge to the zone's stop, then the spur. A tile on the
 * aisle goes straight to the trunk. */
function wayOut(plan: FloorPlan, tile: Tile): Tile[] {
  const trunk = plan.aisle.trunk;
  const zone = zoneAt(plan, tile);
  if (!zone) return [{ x: tile.x, y: trunk }];
  const blocked = blockedOf(zone);
  const edge = zone.stop.y;
  const clear = (x: number): boolean => {
    if (x < zone.rect.x || x >= zone.rect.x + zone.rect.w) return false;
    const [lo, hi] = [Math.min(tile.y, edge), Math.max(tile.y, edge)];
    for (let y = lo; y <= hi; y++) {
      if (x === tile.x && y === tile.y) continue;
      if (blocked.has(`${x},${y}`)) return false;
    }
    return true;
  };
  const column = [0, 1, -1, 2, -2, 3, -3].map((d) => tile.x + d).find(clear) ?? tile.x;
  return [
    { x: column, y: tile.y },
    { x: column, y: edge },
    zone.stop,
    { x: zone.stop.x, y: trunk },
  ];
}

function tidy(points: readonly Tile[]): Tile[] {
  const out: Tile[] = [];
  for (const point of points) {
    const last = out.at(-1);
    if (last && same(last, point)) continue;
    // A point on the straight line between its neighbours is no corner.
    const before = out.at(-2);
    if (
      last &&
      before &&
      ((before.x === last.x && last.x === point.x) || (before.y === last.y && last.y === point.y))
    ) {
      out[out.length - 1] = point;
      continue;
    }
    out.push(point);
  }
  return out;
}

/** The way from one tile to another: along the process line between two zones, and inside one
 * zone when both are in it. Every leg is straight. */
export function walkPath(plan: FloorPlan, from: Tile, to: Tile): readonly Tile[] {
  if (same(from, to)) return [from];
  const a = zoneAt(plan, from);
  const b = zoneAt(plan, to);
  if (a && b && a.id === b.id) return tidy([from, { x: to.x, y: from.y }, to]);
  return tidy([from, ...wayOut(plan, from), ...wayOut(plan, to).reverse(), to]);
}

function lengthOf(path: readonly Tile[]): number {
  let total = 0;
  for (const [i, point] of path.entries()) {
    const next = path[i + 1];
    if (next) total += Math.abs(next.x - point.x) + Math.abs(next.y - point.y);
  }
  return total;
}

/** How long a trip takes: its length at walking speed, a long way one way no longer than
 * `WALK_SECONDS`; a trip there and back twice that at most. */
export function tripSeconds(trip: Trip): number {
  const round = trip.carries > 0 && trip.carries < trip.path.length - 1;
  return Math.min(lengthOf(trip.path) / WALK_SPEED, round ? 2 * WALK_SECONDS : WALK_SECONDS);
}

/** The trips a log makes on a floor: one for each change of a figure's place, and one there
 * and back for each case an agent hands on to another department. In the log's order. */
export function tripsOf(
  log: readonly Envelope[],
  plan: FloorPlan,
  environment: MapEnvironment,
  vocabulary: Vocabulary,
): readonly Trip[] {
  const trips: Trip[] = [];
  let fold = EMPTY_NOW;
  let figures = sceneFrom(plan, environment, nowOf(fold, vocabulary)).figures;

  for (const [i, envelope] of log.entries()) {
    const { payload } = envelope;
    if (payload.type === "CaseHandedOff") {
      const carry = carryOf(payload.case ?? payload.task_id, payload.agent, i + 1);
      if (carry) trips.push(carry);
    }
    const next = stepNow(fold, envelope);
    if (next === fold) continue;
    fold = next;
    const after = sceneFrom(plan, environment, nowOf(fold, vocabulary)).figures;
    for (const figure of after) {
      // An agent on trial is two figures: both set off from where the one was, and after the
      // trial the one sets off from the new way's bench.
      const before =
        figures.find((f) => f.id === figure.id) ??
        figures.find((f) => f.agent === figure.agent && f.way === "new") ??
        figures.find((f) => f.agent === figure.agent);
      if (!before || same(before.tile, figure.tile)) continue;
      const path = walkPath(plan, before.tile, figure.tile);
      const toPerson = zoneOf(figure)?.kind === "person" && figure.kind === "agent";
      trips.push({
        figure: figure.id,
        index: i + 1,
        path,
        // What a person is asked about is carried all the way to their desk.
        carries: toPerson ? path.length - 1 : 0,
        ...(figure.way === "old" && before.id !== figure.id ? { delay: FOLLOW_SECONDS } : {}),
      });
    }
    figures = after;
  }
  return trips;

  function zoneOf(figure: Figure): Zone | null {
    return plan.zones.find((z) => z.id === figure.zone) ?? null;
  }

  /** The agent that hands a case on walks it to the next step's department and comes back. */
  function carryOf(task: string, agent: string, index: number): Trip | null {
    const match = STEP_OF_PROCESS.exec(task);
    const process = match ? environment.processes.find((p) => p.id === match[1]) : undefined;
    if (!match || !process) return null;
    const agentSteps = process.steps.flatMap((step, at) => (step.person ? [] : [at]));
    const here = agentSteps[Number(match[3])];
    const next = here === undefined ? undefined : process.steps[here + 1];
    const figure = figures.find((f) => f.id === agent);
    if (!next || next.person || !figure || figure.pose !== "sit") return null;
    const to = plan.zones.find((z) => z.department === next.department);
    if (!to || to.id === figure.zone) return null;
    const out = walkPath(plan, figure.tile, to.stop);
    return {
      figure: agent,
      index,
      path: [...out, ...out.slice(0, -1).reverse()],
      carries: out.length - 1,
    };
  }
}

export type Direction = "up" | "down" | "left" | "right";

/** A figure on its way. */
export interface Walking {
  /** Where it is, in tiles: between two tiles of its path. */
  readonly x: number;
  readonly y: number;
  readonly direction: Direction;
  /** Which of the four walk frames. */
  readonly step: number;
  readonly carrying: boolean;
}

function along(trip: Trip, share: number, elapsed: number): Walking {
  let left = share * lengthOf(trip.path);
  for (const [i, point] of trip.path.entries()) {
    const next = trip.path[i + 1];
    if (!next) break;
    const leg = Math.abs(next.x - point.x) + Math.abs(next.y - point.y);
    if (left <= leg || i === trip.path.length - 2) {
      const part = leg === 0 ? 0 : Math.min(1, left / leg);
      const direction: Direction =
        next.x > point.x ? "right" : next.x < point.x ? "left" : next.y > point.y ? "down" : "up";
      return {
        x: point.x + (next.x - point.x) * part,
        y: point.y + (next.y - point.y) * part,
        direction,
        step: Math.floor(elapsed * STEPS_PER_SECOND) % 4,
        carrying: i < trip.carries,
      };
    }
    left -= leg;
  }
  const end = trip.path.at(-1) ?? { x: 0, y: 0 };
  return { x: end.x, y: end.y, direction: "down", step: 0, carrying: false };
}

/** Who is on the way at second `t`, by figure. For each figure its latest trip that has set off
 * (`applied` events are applied) counts, for as long as it takes; `secondOf` says when a
 * number of applied events was reached. */
export function walkingAt(
  trips: readonly Trip[],
  secondOf: (index: number) => number,
  applied: number,
  t: number,
): ReadonlyMap<string, Walking> {
  const latest = new Map<string, Trip>();
  for (const trip of trips) if (trip.index <= applied) latest.set(trip.figure, trip);
  const walking = new Map<string, Walking>();
  for (const [figure, trip] of latest) {
    const since = t - secondOf(trip.index);
    const elapsed = since - (trip.delay ?? 0);
    const seconds = tripSeconds(trip);
    if (since < 0 || elapsed >= seconds || seconds === 0) continue;
    // Until its delay is over it stands where it sets off from.
    walking.set(figure, along(trip, Math.max(0, elapsed) / seconds, Math.max(0, elapsed)));
  }
  return walking;
}

/** The figures as they are shown: one that walks is between tiles, on its feet; the others are
 * where the scene puts them. */
export function shownFigures(
  figures: readonly Figure[],
  walking: ReadonlyMap<string, Walking>,
): readonly Figure[] {
  if (walking.size === 0) return figures;
  return figures.map((figure) => {
    const walk = walking.get(figure.id);
    if (!walk) return figure;
    return {
      ...figure,
      tile: { x: walk.x, y: walk.y },
      pose: "stand" as const,
      facing: "down" as const,
      walk: { direction: walk.direction, step: walk.step, carrying: walk.carrying },
    };
  });
}
