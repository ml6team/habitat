// Design note 146 §1 and §4 (B146.13): the scene and the floor's picture are pure. Binds
// web/features/146-scene.feature, except its last scenario, which runs in a browser.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { compileArt, readSources } from "../../scripts/art.ts";
import type { Envelope, OrganisationView } from "../../src/domain/types";
import { agentNow } from "../../src/floor/agent-now";
import {
  type AgentNow,
  type AgentNowState,
  PLACE_OF_STATE,
  vocabularyOf,
} from "../../src/floor/contract";
import { TILE } from "../../src/map/atlas";
import { environmentOf, type MapEnvironment } from "../../src/map/environment";
import { floorPlan, type Tile, type Zone } from "../../src/map/floor-plan";
import { bubbleOf, tagsOf } from "../../src/map/overlay";
import { caseDraws, type Draw, figureDraw, floorPicture } from "../../src/map/picture";
import { type Figure, looksOf, sceneFrom, zoneOfState } from "../../src/map/scene";

const WEB = join(__dirname, "..", "..");
const META = compileArt(readSources(join(WEB, "art"))).meta;

const ENV: MapEnvironment = {
  id: "made",
  name: "Made",
  departments: [
    {
      id: "d0",
      name: "First",
      function: "sales",
      requester: true,
      agents: ["a", "b"],
      people: ["q"],
    },
    {
      id: "d1",
      name: "Second",
      function: null,
      requester: false,
      agents: ["c", "d", "e"],
      people: [],
    },
  ],
  people: [
    { id: "p", role: "reviewer" },
    { id: "q", role: "colleague" },
  ],
  processes: [],
};
const PLAN = floorPlan(ENV);

function state(agent: string, value: AgentNowState, department = "d0"): [string, AgentNow] {
  return [
    agent,
    { agent, department, state: value, place: PLACE_OF_STATE[value], words: "", working: false },
  ];
}

function zone(id: string): Zone {
  const found = PLAN.zones.find((z) => z.id === id);
  if (!found) throw new Error(`no zone ${id}`);
  return found;
}

function figure(figures: readonly Figure[], id: string): Figure {
  const found = figures.find((f) => f.id === id);
  if (!found) throw new Error(`no figure ${id}`);
  return found;
}

function within(tile: Tile, z: Zone): boolean {
  const r = z.rect;
  return tile.x >= r.x && tile.x < r.x + r.w && tile.y >= r.y && tile.y < r.y + r.h;
}

describe("B146.13 an agent stands where agentNow says", () => {
  it("seats a working or a free agent at its own desk, seen from behind", () => {
    const scene = sceneFrom(PLAN, ENV, new Map([state("a", "working"), state("b", "free")]));
    for (const id of ["a", "b"]) {
      const seat = zone("department:d0").seats.find((s) => s.occupant?.id === id);
      expect(figure(scene.figures, id)).toMatchObject({
        kind: "agent",
        tile: seat?.tile,
        zone: "department:d0",
        pose: "sit",
        facing: "up",
      });
    }
    expect(figure(scene.figures, "a").state).toBe("working");
  });

  it("draws an agent the log has not named yet at its desk, free", () => {
    const scene = sceneFrom(PLAN, ENV, new Map());
    expect(scene.figures.filter((f) => f.kind === "agent").map((f) => f.id)).toEqual([
      "a",
      "b",
      "c",
      "d",
      "e",
    ]);
    expect(figure(scene.figures, "c")).toMatchObject({ zone: "department:d1", state: "free" });
    expect(scene.unplaced).toEqual([]);
  });

  it("puts a studied agent in the lab, standing at the workbench", () => {
    const scene = sceneFrom(PLAN, ENV, new Map([state("a", "studied")]));
    expect(figure(scene.figures, "a")).toMatchObject({
      zone: "lab",
      tile: zone("lab").spots[0],
      pose: "stand",
      facing: "down",
    });
  });

  it("puts an agent graded under seal inside the lab's booth; a second one stands in the lab", () => {
    const lab = zone("lab");
    if (!lab.booth) throw new Error("the lab has a booth");
    const now = new Map([state("a", "studied"), state("c", "sealed", "d1"), state("e", "sealed")]);
    const scene = sceneFrom(PLAN, ENV, now);
    expect(figure(scene.figures, "c")).toMatchObject({
      zone: "lab",
      tile: lab.booth,
      pose: "inside",
    });
    expect(figure(scene.figures, "e")).toMatchObject({
      zone: "lab",
      tile: lab.spots[1],
      pose: "stand",
    });
    // Its name tag is over the booth, and it says nothing.
    const tag = tagsOf(scene.figures, ENV, new Map()).find((t) => t.id === "c");
    expect(tag).toMatchObject({
      x: (lab.booth.x + 1) * TILE,
      y: (lab.booth.y - 2) * TILE,
      below: false,
    });
    const said = new Map(
      [...now].map(([id, n]) => [id, { ...n, words: "Being graded under seal" }]),
    );
    expect(bubbleOf(scene.figures, said, ENV, "c", PLAN.width)).toBeNull();
  });

  it("draws the booth with its blind down only while an agent is inside", () => {
    const lab = zone("lab");
    const boothOf = (now: Parameters<typeof sceneFrom>[2]) =>
      caseDraws(PLAN, [], sceneFrom(PLAN, ENV, now).figures, META).filter(
        (d) => d.sprite === "lab-booth",
      );
    expect(boothOf(new Map()).map((d) => d.frame)).toEqual(["default"]);
    expect(boothOf(new Map([state("c", "sealed", "d1")])).map((d) => d.frame)).toEqual(["sealed"]);
    expect(lab.furniture.some((f) => f.sprite === "lab-booth")).toBe(false);
  });

  it("B146.14 seats the agent on trial at both lab benches, the old way and the new", () => {
    const scene = sceneFrom(PLAN, ENV, new Map([state("b", "on_trial")]));
    const benches = zone("lab").seats;
    expect(scene.figures.filter((f) => f.agent === "b").map((f) => [f.id, f.way, f.tile])).toEqual([
      ["b:old", "old", benches[0]?.tile],
      ["b:new", "new", benches[1]?.tile],
    ]);
    for (const f of scene.figures.filter((x) => x.agent === "b")) {
      expect(f).toMatchObject({ zone: "lab", pose: "sit", facing: "up", state: "on_trial" });
      // The same agent: the same body and look at both benches.
      expect([f.body, f.look]).toEqual([
        figure(scene.figures, "b:old").body,
        figure(scene.figures, "b:old").look,
      ]);
    }
    // Its own desk is empty meanwhile.
    const own = zone("department:d0").seats.find((s) => s.occupant?.id === "b");
    expect(scene.figures.some((f) => f.tile.x === own?.tile.x && f.tile.y === own?.tile.y)).toBe(
      false,
    );
    // Everyone else is one figure, with no way.
    expect(figure(scene.figures, "a")).toMatchObject({ agent: "a", way: null });
  });

  it("B146.14 gives the benches to the first agent on trial; a second one stands in the lab", () => {
    const scene = sceneFrom(
      PLAN,
      ENV,
      new Map([state("b", "on_trial"), state("c", "on_trial", "d1")]),
    );
    expect(scene.figures.filter((f) => f.agent === "b")).toHaveLength(2);
    expect(scene.figures.filter((f) => f.agent === "c")).toEqual([
      expect.objectContaining({ id: "c", way: null, zone: "lab", tile: zone("lab").spots[0] }),
    ]);
  });

  it("stands an agent that waits for a person at that person's desk, facing them", () => {
    const scene = sceneFrom(
      PLAN,
      ENV,
      new Map([state("a", "at_your_door"), state("d", "at_your_door", "d1")]),
    );
    const desk = zone("person:p");
    expect(figure(scene.figures, "a")).toMatchObject({
      zone: "person:p",
      tile: desk.spots[0],
      pose: "stand",
      facing: "up",
    });
    expect(figure(scene.figures, "d").tile).toEqual(desk.spots[1]);
  });

  it("puts an agent that is set aside in the lounge, on the couch while it has room", () => {
    const now = new Map(["a", "b", "c", "d"].map((id) => state(id, "set_aside")));
    const scene = sceneFrom(PLAN, ENV, now);
    const lounge = zone("lounge");
    expect(["a", "b", "c", "d"].map((id) => figure(scene.figures, id).tile)).toEqual(
      lounge.spots.slice(0, 4),
    );
    expect(figure(scene.figures, "a")).toMatchObject({
      zone: "lounge",
      pose: "sit",
      facing: "down",
    });
    expect(figure(scene.figures, "d")).toMatchObject({ pose: "stand", facing: "down" });
  });

  it("seats a person at their own desk facing the floor, and one in a department at theirs", () => {
    const scene = sceneFrom(PLAN, ENV, new Map());
    expect(figure(scene.figures, "p")).toMatchObject({
      kind: "person",
      zone: "person:p",
      tile: zone("person:p").seats[0]?.tile,
      pose: "sit",
      facing: "down",
      state: null,
    });
    // A person who both works in a department and answers requests sits in the department.
    expect(figure(scene.figures, "q")).toMatchObject({ zone: "department:d0", facing: "up" });
    expect(scene.figures.filter((f) => f.id === "q")).toHaveLength(1);
  });

  it("names the zone of each state", () => {
    const zones = (
      ["working", "free", "studied", "on_trial", "sealed", "at_your_door", "set_aside"] as const
    ).map((s) => zoneOfState(PLAN, ENV, "a", s)?.id);
    expect(zones).toEqual([
      "department:d0",
      "department:d0",
      "lab",
      "lab",
      "lab",
      "person:p",
      "lounge",
    ]);
  });
});

describe("B146.13 nobody shares a tile", () => {
  it("gives each of several agents in one place its own tile, in the log's order", () => {
    const now = new Map(["e", "c", "a", "d", "b"].map((id) => state(id, "studied")));
    const scene = sceneFrom(PLAN, ENV, now);
    expect(["e", "c", "a", "d", "b"].map((id) => figure(scene.figures, id).tile)).toEqual(
      zone("lab").spots.slice(0, 5),
    );
    const tiles = scene.figures.map((f) => `${f.tile.x},${f.tile.y}`);
    expect(new Set(tiles).size).toBe(tiles.length);
  });

  it("lists an agent with no place on the floor as not placed, and does not draw it", () => {
    const scene = sceneFrom(PLAN, ENV, new Map([state("stranger", "working", "elsewhere")]));
    expect(scene.unplaced).toEqual(["stranger"]);
    expect(scene.figures.some((f) => f.id === "stranger")).toBe(false);
    // In a place every agent can be, a stranger is drawn like any other.
    const studied = sceneFrom(PLAN, ENV, new Map([state("stranger", "studied", "elsewhere")]));
    expect(figure(studied.figures, "stranger").zone).toBe("lab");
  });
});

describe("B146.13 a log's every prefix gives a scene", () => {
  const repo = join(WEB, "..");
  const log = readFileSync(join(repo, "fixtures", "back-office", "events.jsonl"), "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
  const view = JSON.parse(
    readFileSync(join(WEB, "tests", "fixtures", "map", "back-office.organisation.json"), "utf8"),
  ) as OrganisationView;
  const env = environmentOf(view);
  const plan = floorPlan(env);
  const vocabulary = vocabularyOf({ person: env.people[0]?.role ?? "person" });

  it("keeps every figure in the zone its state names, each on its own tile", () => {
    const seen = new Set<AgentNowState>();
    for (let end = 0; end <= log.length; end++) {
      const now = agentNow(log.slice(0, end), vocabulary);
      const scene = sceneFrom(plan, env, now);
      expect(scene.unplaced, `after ${end} events`).toEqual([]);
      const tiles = scene.figures.map((f) => `${f.tile.x},${f.tile.y}`);
      expect(new Set(tiles).size, `after ${end} events`).toBe(tiles.length);
      for (const f of scene.figures) {
        const z = plan.zones.find((candidate) => candidate.id === f.zone);
        expect(z && within(f.tile, z), `${f.id} after ${end} events`).toBe(true);
        if (f.kind !== "agent" || f.state === null) continue;
        seen.add(f.state);
        expect(f.zone).toBe(zoneOfState(plan, env, f.agent, f.state)?.id);
      }
      expect(sceneFrom(plan, env, agentNow(log.slice(0, end), vocabulary))).toEqual(scene);
    }
    // The log takes its agents through the lab, a person's desk and back.
    expect([...seen]).toEqual(
      expect.arrayContaining(["working", "free", "on_trial", "sealed", "at_your_door"]),
    );
  });
});

describe("Agents wear teal, people their own clothes (note 146 §4)", () => {
  const TEAL = { z: "T", Z: "6" };
  const recolour = JSON.parse(readFileSync(join(WEB, "art", "recolour.json"), "utf8")) as {
    variants: Record<string, Record<string, Record<string, string>>>;
  };
  const sources: Record<string, string> = {
    staff: readFileSync(join(WEB, "art", "oddboro", "characters", "staff.px"), "utf8"),
    "staff-b": readFileSync(join(WEB, "art", "oddboro", "characters", "staff-b.px"), "utf8"),
  };

  function swaps(body: string, look: string): Record<string, string> {
    const added = recolour.variants[body]?.[look];
    if (added) return added;
    const line = sources[body]?.split("\n").find((l) => l.startsWith(`variant ${look} `));
    if (!line) throw new Error(`${body} has no look ${look}`);
    return Object.fromEntries(
      line
        .split(/\s+/)
        .slice(2)
        .map((pair) => [pair[0], pair[2]]),
    );
  }

  it("gives every agent the teal top, and no person", () => {
    const twelve: MapEnvironment = {
      ...ENV,
      departments: [0, 1, 2].map((d) => ({
        id: `d${d}`,
        name: `D${d}`,
        function: null,
        requester: true,
        agents: [0, 1, 2, 3].map((a) => `d${d}a${a}`),
        people: [],
      })),
      people: [0, 1, 2, 3, 4].map((p) => ({ id: `p${p}`, role: "reviewer" })),
    };
    const looks = looksOf(twelve);
    const agents = twelve.departments.flatMap((d) => d.agents).map((id) => looks.get(id));
    const people = twelve.people.map((p) => looks.get(p.id));
    for (const look of agents) {
      expect(look).toBeDefined();
      if (!look || look.look === null) throw new Error("an agent has a look");
      expect(META.sprites[look.body]?.variants).toContain(look.look);
      expect(swaps(look.body, look.look)).toMatchObject(TEAL);
    }
    expect(new Set(agents.map((l) => `${l?.body}/${l?.look}`)).size).toBe(12);
    for (const look of people) {
      expect(look).toBeDefined();
      if (!look || look.look === null) continue;
      expect(META.sprites[look.body]?.variants).toContain(look.look);
      expect(swaps(look.body, look.look).z).not.toBe("T");
    }
    expect(looksOf(twelve)).toEqual(looks);
  });

  it("keeps the base bodies' own top off teal, so a person in the base look is no agent", () => {
    // The teal keys of the palette are t, T, 6, 7; the bodies draw their top in z and Z.
    const palette = JSON.parse(readFileSync(join(WEB, "art", "palette.json"), "utf8")) as {
      colors: Record<string, { hex: string }>;
    };
    expect(palette.colors.z?.hex).not.toBe(palette.colors.T?.hex);
  });
});

describe("The floor is painted from the atlas (note 146 §1, §8)", () => {
  const picture = floorPicture(PLAN, META);
  const isFloorTile = (d: Draw) =>
    d.sprite.startsWith("floor-") && META.sprites[d.sprite]?.layer === "floor";
  const at = (draws: readonly Draw[], x: number, y: number) =>
    draws.filter((d) => d.x === x * TILE && d.y === y * TILE);

  it("lays one floor tile on every tile inside the wall, by its zone's floor", () => {
    // A floor tile, not a floor lamp: the atlas says which sprites are floor.
    const floors = picture.draws.filter((d) => isFloorTile(d));
    for (let y = 3; y < PLAN.height - 1; y++) {
      for (let x = 1; x < PLAN.width - 1; x++) {
        const here = at(floors, x, y);
        expect(here, `${x},${y}`).toHaveLength(1);
        const z = PLAN.zones.find((candidate) => within({ x, y }, candidate));
        const want =
          z?.floor === "carpet"
            ? "floor-carpet"
            : z?.floor === "dark"
              ? "floor-rubber"
              : "floor-sidewalk";
        expect(here[0]?.sprite, `${x},${y}`).toBe(want);
      }
    }
    // The entrance is a gap in the left wall on the trunk, with a path to it from outside.
    expect(at(floors, 0, PLAN.aisle.trunk)[0]?.sprite).toBe("floor-sidewalk");
    expect(at(floors, -1, PLAN.aisle.trunk)[0]?.sprite).toBe("floor-path");
    expect(at(floors, -1, PLAN.aisle.trunk - 1)[0]?.sprite).toBe("floor-grass");
  });

  it("faces the back wall on every column, with a window where the plan has one", () => {
    for (let x = 1; x < PLAN.width - 1; x++) {
      const face = picture.draws.filter(
        (d) => d.x === x * TILE && d.y === TILE && d.sprite.startsWith("wall-plaster-"),
      );
      expect(face.map((d) => d.sprite)).toEqual([
        PLAN.windows.includes(x) ? "wall-plaster-window" : "wall-plaster-face",
      ]);
    }
    expect(picture.fills).toHaveLength(PLAN.windows.length);
    const caps = picture.draws.filter((d) => d.sprite === "wall-plaster-cap");
    expect(at(caps, 0, 0)).toHaveLength(1);
    expect(at(caps, PLAN.width - 1, PLAN.height - 1)).toHaveLength(1);
    expect(at(caps, 0, PLAN.aisle.trunk)).toHaveLength(0);
  });

  it("paints every piece of furniture, tray, prop and plant once, from a frame the atlas holds", () => {
    for (const draw of picture.draws) {
      const sprite = META.sprites[draw.sprite];
      expect(sprite?.frames[draw.frame], `${draw.sprite} ${draw.frame}`).toBeDefined();
    }
    const count = (name: string) => picture.draws.filter((d) => d.sprite === name).length;
    const furniture = PLAN.zones.flatMap((z) => z.furniture);
    for (const name of new Set(furniture.map((f) => f.sprite))) {
      if (name === "plant-tall") continue;
      expect(count(name), name).toBe(furniture.filter((f) => f.sprite === name).length);
    }
    expect(count("plant-tall")).toBe(
      PLAN.plants.length + furniture.filter((f) => f.sprite === "plant-tall").length,
    );
    // The trays are painted with the cases, full or empty (caseDraws).
    expect(count("tray")).toBe(0);
    expect(count("fn-sales")).toBe(1);
  });

  it("stands a thing on its tile by its origin", () => {
    const desk = PLAN.zones[0]?.furniture.find((f) => f.sprite === "desk");
    const drawn = picture.draws.find((d) => d.sprite === "desk");
    const origin = META.sprites.desk?.origin ?? [0, 0];
    expect(drawn).toMatchObject({
      x: (desk?.tile.x ?? 0) * TILE - origin[0],
      y: (desk?.tile.y ?? 0) * TILE - origin[1],
    });
  });

  it("paints back to front", () => {
    const depth = (name: string, tile: Tile): number => {
      const sprite = META.sprites[name];
      const found = picture.draws.find(
        (d) =>
          d.sprite === name &&
          d.x === tile.x * TILE - (sprite?.origin[0] ?? 0) &&
          d.y === tile.y * TILE - (sprite?.origin[1] ?? 0),
      );
      if (!found) throw new Error(`no ${name} at ${tile.x},${tile.y}`);
      return found.depth;
    };
    const scene = sceneFrom(PLAN, ENV, new Map([state("b", "at_your_door")]));
    const draw = (id: string) => figureDraw(figure(scene.figures, id), META);
    // The floor under everything, the wall under every object.
    const floor = Math.max(...picture.draws.filter((d) => isFloorTile(d)).map((d) => d.depth));
    const wall = Math.max(
      ...picture.draws.filter((d) => d.sprite.startsWith("wall-")).map((d) => d.depth),
    );
    const objects = Math.min(
      ...picture.draws.filter((d) => d.sprite === "desk").map((d) => d.depth),
    );
    expect(floor).toBeLessThan(wall);
    expect(wall).toBeLessThan(objects);
    // An agent at its desk: over the desk behind it, under the back of its chair.
    const a = figure(scene.figures, "a");
    expect(draw("a").depth).toBeGreaterThan(depth("desk", { x: a.tile.x - 1, y: a.tile.y - 1 }));
    expect(draw("a").depth).toBeLessThan(depth("chair", a.tile));
    // A person at their desk: over their chair, under the desk in front of them.
    const p = figure(scene.figures, "p");
    expect(draw("p").depth).toBeGreaterThan(depth("owner-chair", p.tile));
    expect(draw("p").depth).toBeLessThan(depth("owner-desk", { x: p.tile.x - 1, y: p.tile.y + 1 }));
    // An agent waiting in front of that desk paints over it.
    expect(draw("b").depth).toBeGreaterThan(
      depth("owner-desk", { x: p.tile.x - 1, y: p.tile.y + 1 }),
    );
  });

  it("draws a figure from its body's frame for its pose, in its look", () => {
    const scene = sceneFrom(PLAN, ENV, new Map([state("b", "studied")]));
    const a = figure(scene.figures, "a");
    const drawn = figureDraw(a, META);
    expect(drawn.sprite).toBe(a.body);
    expect(drawn.frame).toMatch(new RegExp(`^sit-up-[01]@${a.look}$`));
    expect(drawn).toMatchObject({ x: a.tile.x * TILE, y: a.tile.y * TILE - TILE });
    expect(figureDraw(figure(scene.figures, "b"), META).frame).toMatch(/^idle-down-0@/);
    expect(figureDraw(figure(scene.figures, "p"), META).frame).toMatch(/^sit-down-0/);
    for (const f of scene.figures) {
      const d = figureDraw(f, META);
      expect(META.sprites[d.sprite]?.frames[d.frame], `${f.id}: ${d.frame}`).toBeDefined();
    }
  });
});
