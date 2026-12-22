// Design note 146 §2 (B146.9): a process as a strip of stations and as a line on the floor. The
// line runs along the aisle's trunk with one spur per step to that step's zone; a step done by
// a person leads to that person's desk. Pure.
import type { MapEnvironment, MapProcess, MapStep } from "./environment";
import type { FloorPlan, Tile, Zone } from "./floor-plan";

export type StepKind = "agent" | "person";

export interface Station {
  /** From one, in the process's order. */
  readonly number: number;
  readonly kind: StepKind;
  readonly department: string | null;
  readonly agent: string | null;
  readonly person: string | null;
  /** The zone the step is done in; none when the environment has no such department or person. */
  readonly zone: string | null;
  /** The department's name, or the person's role in the environment's word. */
  readonly name: string;
}

export interface Leg {
  /** The step's index in its process. */
  readonly step: number;
  readonly kind: StepKind;
  readonly zone: string;
  /** From the trunk under the stop the case comes from (the entrance, for the first), along
   * the trunk, then the spur to this step's stop. */
  readonly points: readonly Tile[];
}

function kindOf(step: MapStep): StepKind {
  return step.person ? "person" : "agent";
}

function zoneIdOf(step: MapStep): string {
  return step.person ? `person:${step.person}` : `department:${step.department ?? ""}`;
}

/** How a person is named on the map: by the environment's word for their role. */
export function personName(environment: MapEnvironment, id: string): string {
  const person = environment.people.find((p) => p.id === id);
  return `The ${person?.role ?? id}`;
}

export function stations(environment: MapEnvironment, process: MapProcess): readonly Station[] {
  return process.steps.map((step, index) => {
    const department = environment.departments.find((d) => d.id === step.department) ?? null;
    const known = step.person
      ? environment.people.some((p) => p.id === step.person)
      : department !== null;
    return {
      number: index + 1,
      kind: kindOf(step),
      department: step.department,
      agent: step.agent,
      person: step.person,
      zone: known ? zoneIdOf(step) : null,
      name: step.person
        ? personName(environment, step.person)
        : (department?.name ?? step.department ?? ""),
    };
  });
}

function without<T extends Tile>(points: readonly T[]): T[] {
  return points.filter((p, i) => {
    const before = points[i - 1];
    return !before || before.x !== p.x || before.y !== p.y;
  });
}

export function route(plan: FloorPlan, process: MapProcess): readonly Leg[] {
  const trunk = plan.aisle.trunk;
  const legs: Leg[] = [];
  let from: Tile = plan.entrance.door;
  for (const [index, step] of process.steps.entries()) {
    const zone: Zone | undefined = plan.zones.find((z) => z.id === zoneIdOf(step));
    if (!zone) continue;
    legs.push({
      step: index,
      kind: kindOf(step),
      zone: zone.id,
      points: without([{ x: from.x, y: trunk }, { x: zone.stop.x, y: trunk }, zone.stop]),
    });
    from = zone.stop;
  }
  return legs;
}
