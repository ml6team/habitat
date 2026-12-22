// Design note 146 §2 (B146.10): the process of the case in focus as a strip of stations with
// their marks, and the signs on the floor with the same numbers and marks. Pure.
import type { MapCase } from "./cases";
import type { MapEnvironment, MapProcess, MapStep } from "./environment";
import type { FloorPlan, Tile, ZoneKind } from "./floor-plan";
import { personName, type Station, stations } from "./route";

/** A station is done, now or still to come; new and on trial come with learning changes. */
export type StationState = "done" | "now" | "to_come" | "new" | "trial";

export interface MarkedStation extends Station {
  readonly state: StationState;
}

export interface Strip {
  readonly process: MapProcess | null;
  readonly stations: readonly MarkedStation[];
}

/** A change to a process (B146.18): the process as the change makes it, the steps the change
 * added or moved, and whether it is adopted or still on trial. */
export interface ProcessChange {
  readonly process: MapProcess;
  /** Indexes into the changed process's steps. */
  readonly changed: ReadonlySet<number>;
  readonly status: "adopted" | "trial";
}

function keyOf(step: MapStep): string {
  return step.person ? `person:${step.person}` : `department:${step.department ?? ""}`;
}

/** A process with new steps: which of them are new to it or moved. The steps that keep their
 * order (the longest run the old and the new process share) are as they were; a step that was
 * removed shows by its absence. */
export function changedProcess(
  process: MapProcess,
  steps: readonly MapStep[],
  status: ProcessChange["status"],
): ProcessChange {
  const before = process.steps.map(keyOf);
  const after = steps.map(keyOf);
  // The longest common subsequence, by length of the best match from each pair of positions.
  const best: number[][] = Array.from({ length: before.length + 1 }, () =>
    new Array<number>(after.length + 1).fill(0),
  );
  for (let i = before.length - 1; i >= 0; i--) {
    for (let j = after.length - 1; j >= 0; j--) {
      const row = best[i] as number[];
      row[j] =
        before[i] === after[j]
          ? 1 + ((best[i + 1] as number[])[j + 1] ?? 0)
          : Math.max((best[i + 1] as number[])[j] ?? 0, row[j + 1] ?? 0);
    }
  }
  const kept = new Set<number>();
  let i = 0;
  let j = 0;
  while (i < before.length && j < after.length) {
    if (before[i] === after[j]) {
      kept.add(j);
      i += 1;
      j += 1;
    } else if (((best[i + 1] as number[])[j] ?? 0) >= ((best[i] as number[])[j + 1] ?? 0)) i += 1;
    else j += 1;
  }
  return {
    process: { ...process, steps },
    changed: new Set(after.map((_, index) => index).filter((index) => !kept.has(index))),
    status,
  };
}

/** The strip for the case in focus; with none, for the process asked for, else the first. A
 * step a change added or moved is marked new, or on trial until the change is adopted. */
export function stripOf(
  environment: MapEnvironment,
  focus: MapCase | null,
  process: string | null = null,
  change: ProcessChange | null = null,
): Strip {
  const shown =
    environment.processes.find((p) => p.id === (focus?.process ?? process)) ??
    (focus ? null : (environment.processes[0] ?? null));
  if (!shown) return { process: null, stations: [] };
  const done = new Set<number>();
  let now: number | null = null;
  if (focus) {
    for (const step of focus.steps) {
      if (step.index === null) continue;
      if (step.status === "done") done.add(step.index);
      else now = step.index;
    }
    // Between two steps the case is on its way to the next one; while a person is asked about
    // it, that next step is the person's.
    if (now === null && !focus.finished) {
      const open = shown.steps
        .map((step, index) => ({ step, index }))
        .filter((s) => !done.has(s.index));
      // A case a person is asked about is at that person's step, wherever a change put it.
      const asked = focus.at.person
        ? open.find((s) => s.step.person === focus.at.person)
        : undefined;
      now = (asked ?? open[0])?.index ?? null;
    }
  }
  const marked = change && change.process.id === shown.id ? change : null;
  return {
    process: shown,
    stations: stations(environment, shown).map((station, index) => ({
      ...station,
      state: marked?.changed.has(index)
        ? marked.status === "trial"
          ? "trial"
          : "new"
        : done.has(index)
          ? "done"
          : index === now
            ? "now"
            : "to_come",
    })),
  };
}

/** While an agent is on trial and nothing else is picked (B146.14): the first process it has a
 * step in, that step on trial; none when it has no step in any. */
export function stripOnTrial(environment: MapEnvironment, agent: string): Strip | null {
  const process = environment.processes.find((p) => p.steps.some((s) => s.agent === agent));
  if (!process) return null;
  return {
    process,
    stations: stations(environment, process).map((station) => ({
      ...station,
      state: station.agent === agent ? "trial" : "to_come",
    })),
  };
}

/** Stations as the strip reads them: two steps done in one zone are told apart by who does
 * them: the department's name, then the agent's. */
export function named(
  stations: readonly MarkedStation[],
  nameOfAgent: (agent: string) => string,
): readonly MarkedStation[] {
  return stations.map((station) => {
    const shared = stations.some((other) => other !== station && other.zone === station.zone);
    return shared && station.agent
      ? { ...station, name: `${station.name}, ${nameOfAgent(station.agent)}` }
      : station;
  });
}

export interface Sign {
  readonly zone: string;
  readonly kind: ZoneKind;
  readonly name: string;
  /** The numbers of the process's steps done in this zone; none when it is no step's zone. */
  readonly numbers: readonly number[];
  /** The mark of the zone's step that is not done yet, else done; a zone of no step is a place. */
  readonly state: StationState | "place";
  /** Where the sign starts, on the zone's edge at the aisle. */
  readonly tile: Tile;
}

function possessive(name: string): string {
  return name.endsWith("s") ? `${name}'` : `${name}'s`;
}

export function signsOf(
  plan: FloorPlan,
  environment: MapEnvironment,
  strip: Strip,
  options: { readonly trial?: boolean } = {},
): readonly Sign[] {
  return plan.zones.map((zone) => {
    const here = strip.stations.filter((s) => s.zone === zone.id);
    const open = here.find((s) => s.state !== "done");
    // B146.14: while a trial is on, the lab's sign says so.
    const labOnTrial = zone.kind === "lab" && options.trial === true;
    const name =
      zone.kind === "lab"
        ? "Lab"
        : zone.kind === "lounge"
          ? "Lounge"
          : zone.kind === "person"
            ? `${possessive(personName(environment, zone.person ?? ""))} desk`
            : (environment.departments.find((d) => d.id === zone.department)?.name ?? "");
    return {
      zone: zone.id,
      kind: zone.kind,
      name,
      numbers: here.map((s) => s.number),
      state: labOnTrial ? "trial" : here.length === 0 ? "place" : (open?.state ?? "done"),
      tile: zone.sign,
    };
  });
}
