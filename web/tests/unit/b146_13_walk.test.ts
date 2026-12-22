// Design note 146 §4, §6 (B146.13, B146.19): motion is a pure function of the log and the clock.
// Binds web/features/146-motion.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Envelope, OrganisationView } from "../../src/domain/types";
import { agentNow } from "../../src/floor/agent-now";
import { vocabularyOf } from "../../src/floor/contract";
import { environmentOf } from "../../src/map/environment";
import { type FloorPlan, floorPlan, type Tile, type Zone } from "../../src/map/floor-plan";
import { tagsOf } from "../../src/map/overlay";
import { carriedDraws, figureDraw } from "../../src/map/picture";
import { sceneFrom } from "../../src/map/scene";
import {
  FOLLOW_SECONDS,
  shownFigures,
  type Trip,
  tripSeconds,
  tripsOf,
  WALK_SECONDS,
  WALK_SPEED,
  walkingAt,
  walkPath,
} from "../../src/map/walk";

const WEB = join(__dirname, "..", "..");
const LOG = readFileSync(join(WEB, "..", "fixtures", "back-office", "events.jsonl"), "utf8")
  .split("\n")
  .filter((line) => line.trim() !== "")
  .map((line) => JSON.parse(line) as Envelope);
const VIEW = JSON.parse(
  readFileSync(join(WEB, "tests", "fixtures", "map", "back-office.organisation.json"), "utf8"),
) as OrganisationView;
const ENV = environmentOf(VIEW);
const PLAN = floorPlan(ENV);
const WORDS = vocabularyOf({ person: ENV.people[0]?.role ?? "person" });
const TRIPS = tripsOf(LOG, PLAN, ENV, WORDS);

function zone(plan: FloorPlan, id: string): Zone {
  const found = plan.zones.find((z) => z.id === id);
  if (!found) throw new Error(`no zone ${id}`);
  return found;
}

function inside(tile: Tile, z: Zone): boolean {
  const r = z.rect;
  return tile.x >= r.x && tile.x < r.x + r.w && tile.y >= r.y && tile.y < r.y + r.h;
}

/** Every tile a path passes, corners included. */
function tilesOn(path: readonly Tile[]): Tile[] {
  const tiles: Tile[] = [];
  for (const [i, from] of path.entries()) {
    const to = path[i + 1];
    if (!to) {
      tiles.push(from);
      break;
    }
    const steps = Math.abs(to.x - from.x) + Math.abs(to.y - from.y);
    for (let s = 0; s < steps; s++) {
      tiles.push({
        x: from.x + Math.sign(to.x - from.x) * s,
        y: from.y + Math.sign(to.y - from.y) * s,
      });
    }
  }
  return tiles;
}

function solid(z: Zone): Set<string> {
  const taken = new Set<string>();
  for (const f of z.furniture) {
    // A chair or a couch is where one sits, not an obstacle.
    if (f.flat || f.seat) continue;
    for (let i = 0; i < f.w * f.h; i++) {
      taken.add(`${f.tile.x + (i % f.w)},${f.tile.y + Math.floor(i / f.w)}`);
    }
  }
  if (z.tray) taken.add(`${z.tray.x},${z.tray.y}`);
  if (z.prop) taken.add(`${z.prop.tile.x},${z.prop.tile.y}`);
  if (z.booth) {
    taken.add(`${z.booth.x},${z.booth.y}`);
    taken.add(`${z.booth.x + 1},${z.booth.y}`);
  }
  return taken;
}

describe("B146.13 a walk follows the process line", () => {
  const places = PLAN.zones.flatMap((z) =>
    [...z.seats.map((s) => s.tile), ...z.spots.slice(0, 3), ...(z.booth ? [z.booth] : [])].map(
      (tile) => ({ zone: z, tile }),
    ),
  );

  it("leaves a zone at its stop, runs along the trunk and enters the other at its stop", () => {
    for (const from of places) {
      for (const to of places) {
        if (from.zone.id === to.zone.id) continue;
        const path = walkPath(PLAN, from.tile, to.tile);
        const label = `${from.zone.id} to ${to.zone.id}`;
        expect(path[0], label).toEqual(from.tile);
        expect(path.at(-1), label).toEqual(to.tile);
        const tiles = tilesOn(path).map((t) => `${t.x},${t.y}`);
        for (const stop of [from.zone.stop, to.zone.stop]) {
          expect(tiles, label).toContain(`${stop.x},${stop.y}`);
          expect(tiles, label).toContain(`${stop.x},${PLAN.aisle.trunk}`);
        }
        // Every leg is straight.
        for (const [i, point] of path.entries()) {
          const next = path[i + 1];
          if (next) expect(point.x === next.x || point.y === next.y, label).toBe(true);
        }
        // Outside its two zones it is on the aisle and nowhere else.
        for (const tile of tilesOn(path)) {
          const onAisle = tile.y >= PLAN.aisle.top && tile.y <= PLAN.aisle.bottom;
          expect(inside(tile, from.zone) || inside(tile, to.zone) || onAisle, label).toBe(true);
        }
      }
    }
  });

  it("crosses no desk, rack, tray, prop or booth on its way", () => {
    for (const from of places) {
      for (const to of places) {
        if (from.zone.id === to.zone.id) continue;
        const blocked = new Set([...solid(from.zone), ...solid(to.zone)]);
        const between = tilesOn(walkPath(PLAN, from.tile, to.tile)).slice(1, -1);
        for (const tile of between) {
          expect(
            blocked.has(`${tile.x},${tile.y}`),
            `${from.zone.id} to ${to.zone.id} at ${tile.x},${tile.y}`,
          ).toBe(false);
        }
      }
    }
  });

  it("stays inside a zone between two of its tiles, and is one point for no move", () => {
    const lab = zone(PLAN, "lab");
    const [a, b] = [lab.spots[0], lab.seats[1]?.tile];
    if (!a || !b) throw new Error("the lab has a spot and two benches");
    const path = walkPath(PLAN, a, b);
    for (const tile of tilesOn(path)) expect(inside(tile, lab)).toBe(true);
    expect(walkPath(PLAN, a, a)).toEqual([a]);
  });
});

describe("B146.13 an agent walks when the log moves it", () => {
  it("makes one trip for each change of a figure's place, starting at that event", () => {
    let before = sceneFrom(PLAN, ENV, agentNow([], WORDS)).figures;
    const expected: [string, number][] = [];
    for (let end = 1; end <= LOG.length; end++) {
      const after = sceneFrom(PLAN, ENV, agentNow(LOG.slice(0, end), WORDS)).figures;
      for (const figure of after) {
        const was =
          before.find((f) => f.id === figure.id) ?? before.find((f) => f.agent === figure.agent);
        if (was && (was.tile.x !== figure.tile.x || was.tile.y !== figure.tile.y)) {
          expected.push([figure.id, end]);
        }
      }
      before = after;
    }
    const moves = TRIPS.filter((t) => t.carries === 0 || t.carries === t.path.length - 1);
    expect(moves.map((t) => [t.figure, t.index])).toEqual(expected);
    expect(expected.length).toBeGreaterThan(3);
    // Each ends where the scene puts the figure after that event.
    for (const trip of moves) {
      const scene = sceneFrom(PLAN, ENV, agentNow(LOG.slice(0, trip.index), WORDS));
      expect(trip.path.at(-1)).toEqual(scene.figures.find((f) => f.id === trip.figure)?.tile);
    }
  });

  it("sends both figures of an agent on trial from its own place to the two benches", () => {
    const benches = zone(PLAN, "lab").seats.map((s) => s.tile);
    const old = TRIPS.find((t) => t.figure === "mira:old");
    const fresh = TRIPS.find((t) => t.figure === "mira:new");
    expect(old?.index).toBe(fresh?.index);
    expect(old?.path[0]).toEqual(fresh?.path[0]);
    expect([old?.path.at(-1), fresh?.path.at(-1)]).toEqual(benches);
    // After the trial the one figure sets off from the new way's bench.
    const after = TRIPS.find((t) => t.figure === "mira" && t.index > (fresh?.index ?? 0));
    expect(after?.path[0]).toEqual(benches[1]);
  });

  it("lets the old way's figure follow the new way's, standing at the start until then", () => {
    const old = TRIPS.find((t) => t.figure === "mira:old");
    const fresh = TRIPS.find((t) => t.figure === "mira:new");
    if (!old || !fresh) throw new Error("the log has a trial");
    expect(old.delay).toBe(FOLLOW_SECONDS);
    expect(fresh.delay).toBeUndefined();
    const at = walkingAt([old, fresh], () => 20, old.index, 20 + FOLLOW_SECONDS / 2);
    expect(at.get("mira:old")).toMatchObject({ x: old.path[0]?.x, y: old.path[0]?.y });
    const ahead = at.get("mira:new");
    expect(ahead && (ahead.x !== fresh.path[0]?.x || ahead.y !== fresh.path[0]?.y)).toBe(true);
    // On the way each is tagged by the agent's name alone; seated, by its way.
    const scene = sceneFrom(PLAN, ENV, agentNow(LOG.slice(0, old.index), WORDS));
    const names = new Map([["mira", "Mira"]]);
    const tags = (figures: typeof scene.figures) =>
      tagsOf(figures, ENV, names)
        .filter((t) => t.agent === "mira")
        .map((t) => t.name);
    expect(tags(shownFigures(scene.figures, at))).toEqual(["Mira", "Mira"]);
    expect(tags(scene.figures)).toEqual(["Mira, the old way", "Mira, the new way"]);
  });

  it("starts no trip for an event that moves nobody, and none before the first event", () => {
    expect(tripsOf([], PLAN, ENV, WORDS)).toEqual([]);
    expect(tripsOf(LOG.slice(0, 3), PLAN, ENV, WORDS)).toEqual([]);
    expect(tripsOf(LOG, PLAN, ENV, WORDS)).toEqual(TRIPS);
  });
});

describe("B146.13 a case is carried to its next step", () => {
  const handOvers = LOG.flatMap((e, i) =>
    e.payload.type === "CaseHandedOff" ? [{ at: i + 1, payload: e.payload }] : [],
  );
  const carries = TRIPS.filter((t) => t.carries > 0 && t.carries < t.path.length - 1);

  it("walks the case to the next department's stop and comes back without it", () => {
    // Odo hands a change request on to the ledger office, twice.
    const odo = carries.filter((t) => t.figure === "odo");
    expect(odo.map((t) => t.index)).toEqual(
      handOvers.filter((h) => h.payload.agent === "odo").map((h) => h.at),
    );
    const seat = zone(PLAN, "department:yard_office").seats[0]?.tile;
    for (const trip of odo) {
      expect(trip.path[0]).toEqual(seat);
      expect(trip.path.at(-1)).toEqual(seat);
      expect(trip.path[trip.carries]).toEqual(zone(PLAN, "department:ledger_office").stop);
    }
  });

  it("makes nobody walk for a hand-over inside one department", () => {
    // Mira hands an invoice match on to Pell, at the next desk.
    expect(handOvers.some((h) => h.payload.agent === "mira")).toBe(true);
    expect(carries.some((t) => t.figure === "mira")).toBe(false);
  });

  it("carries what a person is asked about all the way to their desk", () => {
    const desk = zone(PLAN, `person:${ENV.people[0]?.id}`);
    const waiting = TRIPS.filter((t) => {
      const end = t.path.at(-1);
      return end !== undefined && inside(end, desk);
    });
    expect(waiting.length).toBeGreaterThan(0);
    for (const trip of waiting) expect(trip.carries).toBe(trip.path.length - 1);
  });
});

describe("B146.19 a trip takes a fixed time and ends where the scene says", () => {
  const trip: Trip = {
    figure: "a",
    index: 5,
    path: [
      { x: 2, y: 4 },
      { x: 2, y: 9 },
      { x: 11, y: 9 },
    ],
    carries: 0,
  };
  const started = (index: number) => (index === 5 ? 10 : 0);

  it("places the figure as far along the path as the time passed", () => {
    expect(tripSeconds(trip)).toBeCloseTo(14 / WALK_SPEED);
    expect(walkingAt([trip], started, 5, 9.9).size).toBe(0);
    const start = walkingAt([trip], started, 5, 10).get("a");
    expect(start).toMatchObject({ x: 2, y: 4, direction: "down" });
    const half = walkingAt([trip], started, 5, 10 + 7 / WALK_SPEED).get("a");
    expect(half?.x).toBeCloseTo(4);
    expect(half?.y).toBeCloseTo(9);
    expect(half?.direction).toBe("right");
    // Its time is up: it is on its scene tile again.
    expect(walkingAt([trip], started, 5, 10.001 + 14 / WALK_SPEED).size).toBe(0);
    // Not set off yet: its event is not applied.
    expect(walkingAt([trip], started, 4, 10.5).size).toBe(0);
  });

  it("walks a long way faster, never longer than the limit", () => {
    const far: Trip = {
      ...trip,
      path: [
        { x: 0, y: 9 },
        { x: 90, y: 9 },
      ],
    };
    expect(tripSeconds(far)).toBe(WALK_SECONDS);
    expect(walkingAt([far], started, 5, 10 + WALK_SECONDS / 2).get("a")?.x).toBeCloseTo(45);
    for (const found of TRIPS) {
      const round = found.carries > 0 && found.carries < found.path.length - 1;
      expect(tripSeconds(found)).toBeLessThanOrEqual(round ? 2 * WALK_SECONDS : WALK_SECONDS);
    }
  });

  it("lets a figure's latest trip count, and gives the same places for the same second", () => {
    const later: Trip = {
      ...trip,
      index: 6,
      path: [
        { x: 11, y: 9 },
        { x: 11, y: 4 },
      ],
    };
    const when = (index: number) => (index === 5 ? 10 : 10.2);
    const at = walkingAt([trip, later], when, 6, 10.3).get("a");
    expect(at?.x).toBe(11);
    expect(at?.direction).toBe("up");
    expect(walkingAt([trip, later], when, 6, 10.3)).toEqual(
      walkingAt([trip, later], when, 6, 10.3),
    );
  });

  it("shows a walking figure on its feet between tiles, and the others as the scene has them", () => {
    const scene = sceneFrom(PLAN, ENV, agentNow(LOG, WORDS));
    expect(shownFigures(scene.figures, new Map())).toBe(scene.figures);
    const first = scene.figures[0];
    if (!first) throw new Error("the scene has a figure");
    const walking = new Map([
      [first.id, { x: 3.5, y: 9, direction: "left" as const, step: 2, carrying: true }],
    ]);
    const shown = shownFigures(scene.figures, walking);
    expect(shown[0]).toMatchObject({ tile: { x: 3.5, y: 9 }, pose: "stand" });
    expect(shown.slice(1)).toEqual(scene.figures.slice(1));
    const draw = figureDraw(shown[0] as (typeof shown)[number], {
      tile: 16,
      width: 0,
      height: 0,
      sprites: {},
    });
    expect(draw.frame).toMatch(/^walk-side-2/);
    expect(draw.flip).toBe(true);
    expect(draw.x).toBe(56);
    // The file it carries is drawn with it; nobody else carries one.
    expect(carriedDraws(shown)).toHaveLength(1);
    expect(carriedDraws(scene.figures)).toEqual([]);
  });
});
