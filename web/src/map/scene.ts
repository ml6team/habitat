// Design note 146 §4 (B146.13): the scene. Every agent and person as a figure on a tile, where
// `agentNow` says the agent is: studied or on trial in the lab, under seal in its booth, waiting for a person
// at that person's desk, set aside in the lounge, otherwise at its own desk. Pure: the same
// plan, environment and states give the same scene.
import type { AgentNow, AgentNowState } from "../floor/contract";
import type { MapEnvironment } from "./environment";
import type { FloorPlan, Tile, Zone } from "./floor-plan";

export type Body = "staff" | "staff-b";

export interface Look {
  readonly body: Body;
  /** A variant of the body's sprite; none is the body as drawn. */
  readonly look: string | null;
}

export interface Figure extends Look {
  /** Unique on the floor: the agent's or the person's id, and for the two figures of an agent
   * on trial `<agent>:old` and `<agent>:new`. */
  readonly id: string;
  /** Whose figure it is. */
  readonly agent: string;
  /** For an agent on trial (B146.14): which way this figure plays. */
  readonly way: "old" | "new" | null;
  readonly kind: "agent" | "person";
  readonly tile: Tile;
  /** The zone it is in. */
  readonly zone: string;
  /** Inside is in the lab's sealed booth: the figure is not drawn, its name tag is. */
  readonly pose: "sit" | "stand" | "inside";
  /** Up is towards the back wall: seen from behind. */
  readonly facing: "up" | "down";
  /** An agent's state; none for a person. */
  readonly state: AgentNowState | null;
  /** On its way (note 146 §6): its tile is then between two tiles, and it is on its feet. */
  readonly walk?: {
    readonly direction: "up" | "down" | "left" | "right";
    readonly step: number;
    readonly carrying: boolean;
  };
}

export interface MapScene {
  readonly figures: readonly Figure[];
  /** Agents with no place on this floor: no desk of their own, or no room left where they are. */
  readonly unplaced: readonly string[];
}

/** An agent's teal top over six heads, on two bodies: twelve agents that all look different,
 * the number the map draws without scaling. The variants are in `web/art/recolour.json`. */
const AGENT_LOOKS = ["agent-a", "agent-b", "agent-c", "agent-d", "agent-e", "agent-f"] as const;
const PERSON_LOOKS = ["person-a", "person-b", "person-c", "person-d"] as const;

function distinct<T>(items: readonly T[]): T[] {
  return [...new Set(items)];
}

/** Everyone who is drawn as a person: who answers requests, then who works in a department. */
function peopleOf(environment: MapEnvironment): string[] {
  return distinct([
    ...environment.people.map((p) => p.id),
    ...environment.departments.flatMap((d) => d.people),
  ]);
}

/** Who looks how: by their place in the environment's own order, so it never changes in a run. */
export function looksOf(environment: MapEnvironment): ReadonlyMap<string, Look> {
  const looks = new Map<string, Look>();
  const agents = distinct(environment.departments.flatMap((d) => d.agents));
  for (const [i, id] of agents.entries()) {
    looks.set(id, {
      body: i % 2 === 0 ? "staff-b" : "staff",
      look: AGENT_LOOKS[Math.floor(i / 2) % AGENT_LOOKS.length] ?? null,
    });
  }
  for (const [i, id] of peopleOf(environment).entries()) {
    if (looks.has(id)) continue;
    looks.set(id, {
      body: i % 2 === 0 ? "staff" : "staff-b",
      look: PERSON_LOOKS[Math.floor(i / 2) % PERSON_LOOKS.length] ?? null,
    });
  }
  return looks;
}

/** An agent the environment does not list, in a place every agent can be. */
const STRANGER: Look = { body: "staff", look: AGENT_LOOKS[0] };

function zoneById(plan: FloorPlan, id: string): Zone | null {
  return plan.zones.find((zone) => zone.id === id) ?? null;
}

/** The zone a state puts an agent in (note 146 §4); none when this floor has no such place
 * for it: an agent with no desk here. */
export function zoneOfState(
  plan: FloorPlan,
  environment: MapEnvironment,
  agent: string,
  state: AgentNowState,
): Zone | null {
  switch (state) {
    case "studied":
    case "on_trial":
    case "sealed":
      return zoneById(plan, "lab");
    case "set_aside":
      return zoneById(plan, "lounge");
    case "at_your_door": {
      const person = environment.people[0];
      return person ? zoneById(plan, `person:${person.id}`) : null;
    }
    case "working":
    case "free":
      return (
        plan.zones.find((zone) =>
          zone.seats.some((s) => s.occupant?.kind === "agent" && s.occupant.id === agent),
        ) ?? null
      );
  }
}

function onASeat(zone: Zone, tile: Tile): boolean {
  return zone.furniture.some(
    (f) =>
      f.seat &&
      tile.x >= f.tile.x &&
      tile.x < f.tile.x + f.w &&
      tile.y >= f.tile.y &&
      tile.y < f.tile.y + f.h,
  );
}

export function sceneFrom(
  plan: FloorPlan,
  environment: MapEnvironment,
  now: ReadonlyMap<string, AgentNow>,
): MapScene {
  const looks = looksOf(environment);
  const figures: Figure[] = [];
  const unplaced: string[] = [];
  // How many visitors each zone has taken so far, how many of the lab's benches, and whether
  // its booth is taken.
  const visitors = new Map<string, number>();
  let benches = 0;
  let booth = false;
  const nextSpot = (zone: Zone): Tile | null => {
    const taken = visitors.get(zone.id) ?? 0;
    visitors.set(zone.id, taken + 1);
    return zone.spots[taken] ?? null;
  };

  // The log's agents in the order it named them, then the environment's it has not named yet.
  const listed = distinct(environment.departments.flatMap((d) => d.agents));
  const agents: [string, AgentNowState][] = [
    ...[...now.values()].map((n): [string, AgentNowState] => [n.agent, n.state]),
    ...listed.filter((id) => !now.has(id)).map((id): [string, AgentNowState] => [id, "free"]),
  ];
  for (const [id, state] of agents) {
    const zone = zoneOfState(plan, environment, id, state);
    const look = looks.get(id) ?? STRANGER;
    const base = { id, agent: id, way: null, kind: "agent" as const, ...look, state };
    if (!zone) {
      unplaced.push(id);
      continue;
    }
    if (state === "working" || state === "free") {
      const seat = zone.seats.find((s) => s.occupant?.id === id);
      if (seat) {
        figures.push({ ...base, tile: seat.tile, zone: zone.id, pose: "sit", facing: seat.facing });
      } else unplaced.push(id);
      continue;
    }
    // B146.14: the agent on trial sits at both benches, the old way and the new way, each with
    // the same case. The lab has one pair of benches: a second agent on trial stands in the lab.
    const [oldBench, newBench] = zone.seats;
    if (state === "on_trial" && benches === 0 && oldBench && newBench) {
      benches = 2;
      for (const [way, bench] of [
        ["old", oldBench],
        ["new", newBench],
      ] as const) {
        figures.push({
          ...base,
          id: `${id}:${way}`,
          way,
          tile: bench.tile,
          zone: zone.id,
          pose: "sit",
          facing: bench.facing,
        });
      }
      continue;
    }
    // An agent graded under seal is inside the lab's booth, its blind down. The booth holds
    // one: a second agent under seal at the same time stands in the lab.
    if (state === "sealed" && zone.booth && !booth) {
      booth = true;
      figures.push({ ...base, tile: zone.booth, zone: zone.id, pose: "inside", facing: "down" });
      continue;
    }
    const spot = nextSpot(zone);
    if (!spot) {
      unplaced.push(id);
      continue;
    }
    figures.push({
      ...base,
      tile: spot,
      zone: zone.id,
      pose: onASeat(zone, spot) ? "sit" : "stand",
      // Before a person's desk an agent faces the person; elsewhere it faces the floor.
      facing: zone.kind === "person" && spot.y > (zone.seats[0]?.tile.y ?? spot.y) ? "up" : "down",
    });
  }

  for (const id of peopleOf(environment)) {
    const zone =
      plan.zones.find(
        (z) =>
          z.kind === "department" &&
          z.seats.some((s) => s.occupant?.kind === "person" && s.occupant.id === id),
      ) ?? zoneById(plan, `person:${id}`);
    const seat = zone?.seats.find((s) => s.occupant?.kind === "person" && s.occupant.id === id);
    if (!zone || !seat) continue;
    const look = looks.get(id) ?? { body: "staff" as const, look: PERSON_LOOKS[0] };
    figures.push({
      id,
      agent: id,
      way: null,
      kind: "person",
      ...look,
      tile: seat.tile,
      zone: zone.id,
      pose: "sit",
      facing: seat.facing,
      state: null,
    });
  }
  return { figures, unplaced };
}
