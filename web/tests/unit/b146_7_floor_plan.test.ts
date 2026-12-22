// Design note 146 §1 and §2 (B146.7, B146.8, B146.9, B146.22): the floor plan and the process
// line are pure functions of the environment. Binds web/features/146-floor-plan.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { OrganisationView } from "../../src/domain/types";
import { BUSINESS_FUNCTIONS } from "../../src/floor/contract";
import { propOfFunction } from "../../src/map/atlas";
import { environmentOf, type MapEnvironment } from "../../src/map/environment";
import {
  type FloorPlan,
  type Furniture,
  floorPlan,
  type Tile,
  type Zone,
  zoneOfDepartment,
  zoneOfPerson,
} from "../../src/map/floor-plan";
import { route, stations } from "../../src/map/route";

const FIXTURES = join(__dirname, "..", "fixtures", "map");

function organisation(name: string): OrganisationView {
  return JSON.parse(
    readFileSync(join(FIXTURES, `${name}.organisation.json`), "utf8"),
  ) as OrganisationView;
}

/** A made-up environment: `departments` of `agents` each, and `people` who answer requests. */
function made(
  departments: number,
  agents: number,
  people: number,
  functions: readonly (string | null)[] = [],
): MapEnvironment {
  const ids = Array.from({ length: departments }, (_, d) => `d${d}`);
  return {
    id: "made",
    name: "Made",
    departments: ids.map((id, d) => ({
      id,
      name: `Department ${d}`,
      function: functions[d] ?? null,
      requester: true,
      agents: Array.from({ length: agents }, (_, a) => `${id}-a${a}`),
      people: [],
    })),
    people: Array.from({ length: people }, (_, p) => ({
      id: `p${p}`,
      role: "reviewer",
    })),
    processes: [
      {
        id: "all",
        title: "All",
        steps: [
          ...ids.map((id) => ({ department: id, agent: `${id}-a0`, person: null })),
          { department: null, agent: null, person: "p0" },
        ],
      },
    ],
  };
}

interface Rect {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
}

function overlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

function inside(tile: Tile, rect: Rect): boolean {
  return (
    tile.x >= rect.x && tile.x < rect.x + rect.w && tile.y >= rect.y && tile.y < rect.y + rect.h
  );
}

function tilesOf(furniture: Furniture): Tile[] {
  return Array.from({ length: furniture.w * furniture.h }, (_, i) => ({
    x: furniture.tile.x + (i % furniture.w),
    y: furniture.tile.y + Math.floor(i / furniture.w),
  }));
}

function every(plan: FloorPlan, kind: Zone["kind"]): readonly Zone[] {
  return plan.zones.filter((zone) => zone.kind === kind);
}

const THREE = ["commerce-demo", "library-desk", "back-office"] as const;
// The library front desk declares no environment and names no agent in its organisation: the
// page hands the map the agents its event log placed, as here.
const LOGGED: Readonly<Record<string, readonly { id: string; department: string }[]>> = {
  "library-desk": [{ id: "quill", department: "desk" }],
};

function environment(name: (typeof THREE)[number]): MapEnvironment {
  return environmentOf(organisation(name), { agents: LOGGED[name] ?? [] });
}

describe("B146.7 a zone per department, a seat per agent and person", () => {
  for (const name of THREE) {
    it(`holds for ${name}`, () => {
      const env = environment(name);
      const plan = floorPlan(env);
      expect(env.departments.length).toBeGreaterThan(0);
      for (const department of env.departments) {
        const zones = plan.zones.filter((zone) => zone.department === department.id);
        expect(zones, department.id).toHaveLength(1);
        const zone = zoneOfDepartment(plan, department.id);
        expect(zone?.kind).toBe("department");
        const seated = (zone?.seats ?? []).map((seat) => seat.occupant);
        expect(seated).toEqual([
          ...department.agents.map((id) => ({ kind: "agent", id })),
          ...department.people.map((id) => ({ kind: "person", id })),
        ]);
      }
      expect(every(plan, "department")).toHaveLength(env.departments.length);
      expect(every(plan, "lab")).toHaveLength(1);
      expect(every(plan, "lounge")).toHaveLength(1);
      expect(env.people.length).toBeGreaterThan(0);
      for (const person of env.people) {
        const desk = zoneOfPerson(plan, person.id);
        expect(desk?.kind).toBe("person");
        expect(desk?.seats.map((seat) => seat.occupant)).toEqual([
          { kind: "person", id: person.id },
        ]);
      }
      expect(every(plan, "person")).toHaveLength(env.people.length);
    });
  }

  it("fills the back row in the environment's order, then the front row", () => {
    const plan = floorPlan(made(4, 2, 1));
    const departments = every(plan, "department");
    expect(departments.map((zone) => zone.department)).toEqual(["d0", "d1", "d2", "d3"]);
    expect(departments.every((zone) => zone.row === "back")).toBe(true);
    const xs = departments.map((zone) => zone.rect.x);
    expect([...xs].sort((a, b) => a - b)).toEqual(xs);
    for (const zone of plan.zones) {
      if (zone.kind !== "department") expect(zone.row, zone.id).toBe("front");
    }
    // More departments than the back row holds: the rest stand in the front row, still in order.
    const many = floorPlan(made(8, 3, 1));
    const rows = every(many, "department").map((zone) => zone.row);
    expect(rows).toContain("front");
    expect(rows.join(",")).toMatch(/^(back,)+(front,?)+$/);
  });

  it("gives an agent beyond the twelfth a seat too (scaling is a later note)", () => {
    const plan = floorPlan(made(3, 5, 1));
    const seats = every(plan, "department").flatMap((zone) => zone.seats);
    expect(seats).toHaveLength(15);
  });
});

describe("B146.7 zones do not overlap, whatever the environment's size", () => {
  const sizes: [number, number, number][] = [];
  for (let d = 1; d <= 8; d++) {
    for (let a = 1; a <= 5; a++) for (let p = 1; p <= 3; p++) sizes.push([d, a, p]);
  }

  it("keeps every zone apart, inside the outer wall and off the aisle", () => {
    for (const [d, a, p] of sizes) {
      const plan = floorPlan(made(d, a, p));
      const label = `${d} departments, ${a} agents, ${p} people`;
      const floor: Rect = { x: 1, y: 3, w: plan.width - 2, h: plan.height - 4 };
      const aisle: Rect = {
        x: 0,
        y: plan.aisle.top,
        w: plan.width,
        h: plan.aisle.bottom - plan.aisle.top + 1,
      };
      expect(plan.aisle.trunk, label).toBeGreaterThan(plan.aisle.top);
      expect(plan.aisle.trunk, label).toBeLessThan(plan.aisle.bottom);
      for (const [i, zone] of plan.zones.entries()) {
        expect(
          inside(zone.rect, floor) &&
            inside({ x: zone.rect.x + zone.rect.w - 1, y: zone.rect.y + zone.rect.h - 1 }, floor),
          `${label}: ${zone.id} inside the wall`,
        ).toBe(true);
        expect(overlap(zone.rect, aisle), `${label}: ${zone.id} off the aisle`).toBe(false);
        for (const other of plan.zones.slice(i + 1)) {
          expect(overlap(zone.rect, other.rect), `${label}: ${zone.id} and ${other.id}`).toBe(
            false,
          );
        }
        const points = [
          ...zone.seats.map((seat) => seat.tile),
          ...zone.spots,
          ...(zone.tray ? [zone.tray] : []),
          ...(zone.prop ? [zone.prop.tile] : []),
          ...zone.furniture.flatMap(tilesOf),
        ];
        for (const tile of points) {
          expect(inside(tile, zone.rect), `${label}: ${zone.id} holds its own`).toBe(true);
        }
        // A zone's stop and its sign are on its edge that faces the aisle.
        expect(inside(zone.stop, zone.rect), `${label}: ${zone.id} stop`).toBe(true);
        expect(inside(zone.sign, zone.rect), `${label}: ${zone.id} sign`).toBe(true);
      }
    }
  });

  it("stands no two pieces of furniture, and no two seats, on one tile", () => {
    for (const [d, a, p] of sizes) {
      const plan = floorPlan(made(d, a, p, ["sales"]));
      const taken = new Set<string>();
      const solid = [
        ...plan.zones.flatMap((zone) => [
          ...zone.furniture.filter((f) => !f.flat).flatMap(tilesOf),
          ...(zone.tray ? [zone.tray] : []),
          ...(zone.prop ? [zone.prop.tile] : []),
        ]),
        ...plan.plants,
        plan.entrance.tray,
      ];
      for (const tile of solid) {
        const key = `${tile.x},${tile.y}`;
        expect(taken.has(key), `${d}/${a}/${p}: two things on ${key}`).toBe(false);
        taken.add(key);
      }
      const places = plan.zones.flatMap((zone) => [
        ...zone.seats.map((s) => s.tile),
        ...zone.spots,
      ]);
      expect(new Set(places.map((t) => `${t.x},${t.y}`)).size).toBe(places.length);
      // Nobody stands inside a desk, a rack or a tray; a chair or a couch is where one sits.
      for (const zone of plan.zones) {
        for (const spot of zone.spots) {
          const blocked = zone.furniture
            .filter((f) => !f.flat && !f.seat)
            .flatMap(tilesOf)
            .some((t) => t.x === spot.x && t.y === spot.y);
          expect(blocked, `${d}/${a}/${p}: a spot of ${zone.id} inside furniture`).toBe(false);
        }
      }
    }
  });

  it("gives the lab two benches and room for every agent in the lab and the lounge", () => {
    for (const [d, a, p] of sizes) {
      const plan = floorPlan(made(d, a, p));
      const lab = every(plan, "lab")[0];
      const lounge = every(plan, "lounge")[0];
      expect(lab?.seats).toHaveLength(2);
      expect(lab?.seats.every((seat) => seat.occupant === null)).toBe(true);
      expect(lab?.spots.length).toBeGreaterThanOrEqual(Math.min(d * a, 12));
      expect(lounge?.spots.length).toBeGreaterThanOrEqual(Math.min(d * a, 12));
      for (const desk of every(plan, "person")) {
        expect(desk.spots.length).toBeGreaterThanOrEqual(4);
      }
    }
  });
});

describe("B146.7 a row narrower than the floor spreads its zones along it", () => {
  it("leaves the same room either side of a small organisation's departments", () => {
    for (const count of [1, 2, 3]) {
      const plan = floorPlan(made(count, 1, 1));
      const back = plan.zones.filter((zone) => zone.row === "back");
      const first = back[0]?.rect;
      const last = back.at(-1)?.rect;
      if (!first || !last) throw new Error("the back row has a zone");
      const left = first.x - 1;
      const right = plan.width - 1 - (last.x + last.w);
      expect(Math.abs(left - right), `${count} departments`).toBeLessThanOrEqual(2);
      const gaps = back
        .slice(1)
        .map((zone, i) => zone.rect.x - ((back[i]?.rect.x ?? 0) + (back[i]?.rect.w ?? 0)));
      expect(new Set(gaps).size).toBeLessThanOrEqual(1);
    }
  });
});

describe("B146.7 the floor is scaled to the organisation", () => {
  it("is 25 tiles wide for one department, one agent and one person", () => {
    const plan = floorPlan(made(1, 1, 1));
    expect(plan.width).toBe(25);
    expect(plan.zones.filter((z) => z.row === "back").map((z) => z.kind)).toEqual([
      "department",
      "lounge",
      "person",
    ]);
    expect(plan.zones.filter((z) => z.row === "front").map((z) => z.kind)).toEqual(["lab"]);
  });

  it("is narrower than the mock-up's floor for the back office and the library front desk", () => {
    for (const name of ["back-office", "library-desk"] as const) {
      expect(floorPlan(environment(name)).width, name).toBeLessThan(37);
    }
  });

  it("is never wider than its widest row needs, and no row could give a zone away", () => {
    for (let d = 1; d <= 8; d++) {
      for (let a = 1; a <= 5; a++) {
        for (let p = 1; p <= 3; p++) {
          const plan = floorPlan(made(d, a, p));
          const need = (row: Zone["row"]) =>
            plan.zones.filter((z) => z.row === row).reduce((sum, z) => sum + z.rect.w + 1, 0);
          const label = `${d}/${a}/${p}`;
          expect(plan.width - 1, label).toBe(Math.max(need("back"), need("front")));
          // Moving the lounge or a desk from the wider row to the other never helps.
          const [wide, narrow] =
            need("back") > need("front")
              ? (["back", "front"] as const)
              : (["front", "back"] as const);
          for (const zone of plan.zones.filter((z) => z.row === wide && z.kind !== "department")) {
            if (zone.kind === "lab") continue;
            expect(need(narrow) + zone.rect.w + 1, `${label}: ${zone.id}`).toBeGreaterThanOrEqual(
              need(wide),
            );
          }
          expect(every(plan, "lab")[0]?.row, label).toBe("front");
        }
      }
    }
  });

  it("keeps a back zone's sign row clear, and its person against the wall", () => {
    const plan = floorPlan(made(1, 1, 1));
    for (const zone of plan.zones.filter((z) => z.row === "back" && z.kind !== "department")) {
      expect(zone.rect).toMatchObject({ y: 3, h: 4 });
      expect(zone.sign.y).toBe(6);
      for (const spot of zone.spots) expect(spot.y, zone.id).toBeLessThan(6);
    }
    const desk = every(plan, "person")[0];
    expect(desk?.seats[0]).toMatchObject({ facing: "down" });
    expect(desk?.seats[0]?.tile.y).toBe(3);
  });
});

describe("B146.7 the same environment gives the same plan", () => {
  it("is equal on a second derivation, for each of the three environments", () => {
    for (const name of THREE) {
      expect(floorPlan(environment(name))).toEqual(floorPlan(environment(name)));
      expect(JSON.stringify(floorPlan(environment(name)))).toBe(
        JSON.stringify(floorPlan(environment(name))),
      );
    }
  });
});

describe("B146.7 the approved mock-up's organisation gives the approved geometry", () => {
  const plan = floorPlan(made(4, 2, 1));

  it("is 37 tiles wide and 19 deep, with the trunk on row 9", () => {
    expect([plan.width, plan.height]).toEqual([37, 19]);
    expect(plan.aisle).toEqual({ top: 7, trunk: 9, bottom: 11 });
    expect(plan.entrance).toEqual({ door: { x: 0, y: 9 }, tray: { x: 1, y: 10 } });
  });

  it("stands the departments along the back wall, nine tiles apart", () => {
    const departments = every(plan, "department");
    expect(departments.map((zone) => zone.rect)).toEqual(
      [0, 9, 18, 27].map((x0) => ({ x: x0 + 1, y: 3, w: 8, h: 4 })),
    );
    const first = departments[0];
    expect(first?.seats.map((seat) => seat.tile)).toEqual([
      { x: 4, y: 4 },
      { x: 7, y: 4 },
    ]);
    expect(first?.seats.every((seat) => seat.facing === "up")).toBe(true);
    expect(first?.tray).toEqual({ x: 1, y: 5 });
    expect(first?.stop).toEqual({ x: 2, y: 6 });
    expect(first?.furniture.filter((f) => f.sprite === "desk").map((f) => f.tile)).toEqual([
      { x: 3, y: 3 },
      { x: 6, y: 3 },
    ]);
    expect(plan.plants).toEqual(
      expect.arrayContaining([
        { x: 9, y: 5 },
        { x: 18, y: 5 },
        { x: 27, y: 5 },
      ]),
    );
  });

  it("stands the lab, the lounge and the person's desk along the front, in that order", () => {
    const front = plan.zones.filter((zone) => zone.row === "front");
    expect(front.map((zone) => zone.kind)).toEqual(["lab", "lounge", "person"]);
    expect(front.map((zone) => zone.rect)).toEqual([
      { x: 1, y: 12, w: 17, h: 6 },
      { x: 19, y: 12, w: 8, h: 6 },
      { x: 28, y: 12, w: 8, h: 6 },
    ]);
    const [lab, , desk] = front;
    expect(lab?.floor).toBe("dark");
    expect(lab?.seats.map((seat) => seat.tile)).toEqual([
      { x: 9, y: 16 },
      { x: 14, y: 16 },
    ]);
    expect(lab?.stop).toEqual({ x: 2, y: 12 });
    expect(desk?.seats[0]).toMatchObject({ tile: { x: 31, y: 15 }, facing: "down" });
    expect(desk?.spots[0]).toEqual({ x: 31, y: 17 });
  });
});

describe("B146.22 one prop per function", () => {
  it("shows each of the twelve functions' prop once, at the zone's prop tile", () => {
    const env = made(12, 1, 1, [...BUSINESS_FUNCTIONS]);
    const zones = every(floorPlan(env), "department");
    for (const [i, id] of BUSINESS_FUNCTIONS.entries()) {
      const zone = zones[i];
      expect(zone?.prop?.sprite).toBe(propOfFunction(id));
      expect(zone?.furniture.filter((f) => f.sprite.startsWith("fn-"))).toHaveLength(0);
    }
    expect(new Set(zones.map((zone) => zone.prop?.sprite)).size).toBe(12);
  });

  it("stands the prop on the same tile of every zone of the same size", () => {
    const zones = every(floorPlan(made(3, 2, 1, ["sales", "finance", "sales"])), "department");
    const offsets = zones.map((zone) => ({
      x: (zone.prop?.tile.x ?? 0) - zone.rect.x,
      y: (zone.prop?.tile.y ?? 0) - zone.rect.y,
    }));
    expect(offsets).toEqual([
      { x: 7, y: 2 },
      { x: 7, y: 2 },
      { x: 7, y: 2 },
    ]);
    expect(zones[0]?.prop?.sprite).toBe(zones[2]?.prop?.sprite);
    expect(zones[0]?.prop?.sprite).not.toBe(zones[1]?.prop?.sprite);
  });

  it("shows none for a department with no function, or one outside the twelve", () => {
    const zones = every(floorPlan(made(3, 2, 1, [null, "people", "supply_chain"])), "department");
    expect(zones.map((zone) => zone.prop)).toEqual([null, null, null]);
  });
});

describe("B146.8 three environments, one code path", () => {
  it("reads the commerce demo: its four units, the team of three, its journeys as processes", () => {
    const view = organisation("commerce-demo");
    const env = environment("commerce-demo");
    const declared = view.environments[0];
    expect(env.id).toBe(declared?.id);
    expect(env.name).toBe(declared?.name);
    expect(env.departments.map((d) => d.id)).toEqual(declared?.units);
    // The department that only holds the environment's processes is no unit and has no zone.
    expect(view.departments.length).toBe(env.departments.length + 1);
    const team = Object.entries(view.teams ?? {})[0];
    expect(env.departments.find((d) => d.id === team?.[0])?.agents).toEqual(
      team?.[1].roles.map((role) => role.agent),
    );
    for (const department of env.departments) {
      expect(department.agents[0]).toBe(
        view.teams?.[department.id]?.front ?? declared?.agents?.[department.id],
      );
      expect(department.function).toBe("customer_service");
    }
    expect(env.processes.map((p) => p.title)).toEqual(view.scenarios.map((s) => s.title));
    expect(env.processes[0]?.steps.map((s) => s.department)).toEqual(
      view.scenarios[0]?.visits.map((visit) => visit.store),
    );
  });

  it("reads the library front desk: no environment declared, its agent from the log", () => {
    const view = organisation("library-desk");
    const env = environment("library-desk");
    expect(view.environments).toHaveLength(0);
    expect(env.departments.map((d) => d.id)).toEqual(view.departments.map((d) => d.id));
    expect(env.departments[0]?.name).toBe(view.departments[0]?.name);
    expect(env.departments[0]?.agents).toEqual(["quill"]);
    expect(env.departments[0]?.function).toBeNull();
    // It declares no process: its one department is the one to show.
    expect(env.processes).toHaveLength(1);
    expect(env.processes[0]?.steps).toEqual([{ department: "desk", agent: "quill", person: null }]);
    // Without a log, the department still has its zone and its process, with nobody named.
    const bare = environmentOf(view);
    expect(bare.departments[0]?.agents).toEqual([]);
    expect(floorPlan(bare).zones.some((zone) => zone.department === "desk")).toBe(true);
    expect(bare.processes[0]?.steps).toEqual([{ department: "desk", agent: null, person: null }]);
  });

  it("reads the back office: no requester, its declared processes, its person by role", () => {
    const view = organisation("back-office");
    const env = environment("back-office");
    expect(env.departments.every((d) => !d.requester)).toBe(true);
    expect(env.departments.map((d) => d.function)).toEqual(["finance", "operations"]);
    expect(env.processes.map((p) => p.id)).toEqual(view.processes.map((p) => p.id));
    const word = view.environments[0]?.vocabulary?.person;
    expect(env.people).toEqual([{ id: word, role: word }]);
    const withPerson = env.processes.find((p) => p.steps.some((s) => s.person !== null));
    expect(withPerson?.steps.map((s) => [s.department, s.person])).toEqual([
      ["ledger_office", null],
      [null, word],
      ["yard_office", null],
    ]);
  });

  it("gives each a plan and a line through the same functions, with its own names", () => {
    const seen = new Set<string>();
    for (const name of THREE) {
      const env = environment(name);
      const plan = floorPlan(env);
      for (const process of env.processes) {
        const legs = route(plan, process);
        expect(legs, `${name}: ${process.id}`).toHaveLength(process.steps.length);
        expect(stations(env, process)).toHaveLength(process.steps.length);
      }
      const ids = plan.zones.map((zone) => zone.id).join(" ");
      expect(seen.has(ids)).toBe(false);
      seen.add(ids);
      expect(plan.zones.map((zone) => zone.department).filter(Boolean)).toEqual(
        env.departments.map((d) => d.id),
      );
    }
  });

  it("picks the environment asked for, and the first when none is", () => {
    const view = organisation("back-office");
    const id = view.environments[0]?.id ?? "";
    expect(environmentOf(view, { environment: id }).id).toBe(id);
    expect(environmentOf(view, { environment: "no-such" }).id).toBe(id);
  });
});

describe("B146.9 a process is a strip of stations and a line with a spur per step", () => {
  const env = environment("back-office");
  const plan = floorPlan(env);

  it("lists the stations in order, numbered from one, a person's by the person", () => {
    for (const process of env.processes) {
      const strip = stations(env, process);
      expect(strip.map((s) => s.number)).toEqual(process.steps.map((_, i) => i + 1));
      for (const [i, station] of strip.entries()) {
        const step = process.steps[i];
        expect(station.kind).toBe(step?.person ? "person" : "agent");
        expect(station.department).toBe(step?.department ?? null);
        expect(station.person).toBe(step?.person ?? null);
        expect(station.zone).toBe(
          step?.person
            ? zoneOfPerson(plan, step.person)?.id
            : zoneOfDepartment(plan, step?.department ?? "")?.id,
        );
      }
    }
  });

  it("names a station by its department, or by its person's role", () => {
    const process = env.processes.find((p) => p.steps.some((s) => s.person !== null));
    if (!process) throw new Error("the fixture has a process with a person's step");
    const names = stations(env, process).map((s) => s.name);
    expect(names).toEqual([
      env.departments.find((d) => d.id === "ledger_office")?.name,
      "The controller",
      env.departments.find((d) => d.id === "yard_office")?.name,
    ]);
  });

  it("draws one leg per step, ending at the stop of that step's zone", () => {
    for (const process of env.processes) {
      const legs = route(plan, process);
      const strip = stations(env, process);
      expect(legs.map((leg) => leg.step)).toEqual(process.steps.map((_, i) => i));
      for (const [i, leg] of legs.entries()) {
        const zone = plan.zones.find((z) => z.id === strip[i]?.zone);
        expect(leg.zone).toBe(zone?.id);
        expect(leg.kind).toBe(strip[i]?.kind);
        expect(leg.points.at(-1)).toEqual(zone?.stop);
      }
    }
  });

  it("starts at the entrance and runs along the trunk, then one spur", () => {
    for (const name of THREE) {
      const e = environment(name);
      const p = floorPlan(e);
      for (const process of e.processes) {
        const legs = route(p, process);
        expect(legs[0]?.points[0]).toEqual(p.entrance.door);
        for (const [i, leg] of legs.entries()) {
          const previous = legs[i - 1];
          if (previous) {
            // A leg starts on the trunk under the stop the case comes from.
            expect(leg.points[0]).toEqual({ x: previous.points.at(-1)?.x, y: p.aisle.trunk });
          }
          for (const [j, point] of leg.points.entries()) {
            const next = leg.points[j + 1];
            if (!next) continue;
            expect(point.x === next.x || point.y === next.y).toBe(true);
            // Every segment but the last lies on the trunk; the last is the spur.
            if (j < leg.points.length - 2) expect(point.y).toBe(p.aisle.trunk);
          }
          const spur = leg.points.slice(-2);
          expect(spur[0]?.x).toBe(spur[1]?.x);
          expect(spur[0]?.y).toBe(p.aisle.trunk);
        }
      }
    }
  });

  it("leads a person's step to that person's desk, in the front row", () => {
    const process = env.processes.find((p) => p.steps.some((s) => s.person !== null));
    if (!process) throw new Error("the fixture has a process with a person's step");
    const leg = route(plan, process).find((l) => l.kind === "person");
    const desk = zoneOfPerson(plan, "controller");
    expect(leg?.zone).toBe(desk?.id);
    expect(leg?.points.at(-1)).toEqual(desk?.stop);
    expect(desk?.row).toBe("front");
  });

  it("leaves out a step whose zone the plan does not have, and says so", () => {
    const process = {
      id: "odd",
      title: "Odd",
      steps: [
        { department: "ledger_office", agent: "mira", person: null },
        { department: "nowhere", agent: "ghost", person: null },
      ],
    };
    const legs = route(plan, process);
    expect(legs.map((leg) => leg.step)).toEqual([0]);
    expect(stations(env, process)[1]?.zone).toBeNull();
  });
});

describe("The plan places only what the art holds (note 146 §8)", () => {
  it("knows each placed sprite's footprint as the atlas has it", async () => {
    const { compileArt, readSources } = await import("../../scripts/art.ts");
    const { FOOTPRINT } = await import("../../src/map/floor-plan");
    const sprites = compileArt(readSources(join(__dirname, "..", "..", "art"))).meta.sprites;
    for (const [name, footprint] of Object.entries(FOOTPRINT)) {
      expect(sprites[name]?.footprint, name).toEqual(footprint);
    }
    const placed = floorPlan(made(2, 2, 1)).zones.flatMap((zone) => zone.furniture);
    for (const furniture of placed) {
      expect(FOOTPRINT[furniture.sprite], furniture.sprite).toBeDefined();
      if (furniture.variant) {
        expect(sprites[furniture.sprite]?.variants, furniture.sprite).toContain(furniture.variant);
      }
    }
    expect(sprites.tray && sprites["plant-tall"] && sprites["case-file"]).toBeTruthy();
  });
});
