// Design note 146 §2 (B146.18): a process as the log's changes make it. The environment
// declares each process; a `ProcessChanged` event says its steps as a change makes them, on
// trial, adopted or withdrawn. The map shows the latest: a change on trial over the process in
// force, else the last change adopted. Pure.
import type { Envelope } from "../domain/types";
import type { MapEnvironment, MapStep } from "./environment";
import { changedProcess, type ProcessChange } from "./strip";

export interface ChangedEnvironment {
  /** The environment with each changed process as its change makes it. */
  readonly environment: MapEnvironment;
  /** By process id: the change the map marks. */
  readonly changes: ReadonlyMap<string, ProcessChange>;
}

export function processChangesOf(
  log: readonly Envelope[],
  environment: MapEnvironment,
): ChangedEnvironment {
  const departmentOf = (agent: string): string | null =>
    environment.departments.find((d) => d.agents.includes(agent))?.id ?? null;
  // The steps in force, the steps before the last adoption, and the steps on trial.
  const inForce = new Map(environment.processes.map((p) => [p.id, p.steps]));
  const before = new Map<string, readonly MapStep[]>();
  const onTrial = new Map<string, readonly MapStep[]>();
  for (const { payload } of log) {
    if (payload.type !== "ProcessChanged") continue;
    const current = inForce.get(payload.process);
    // A change to a process the environment does not declare has nothing to change.
    if (current === undefined) continue;
    const steps: MapStep[] = payload.steps.map((step) =>
      step.person
        ? { department: null, agent: null, person: step.person }
        : {
            department: step.agent ? departmentOf(step.agent) : null,
            agent: step.agent ?? null,
            person: null,
          },
    );
    if (payload.status === "trial") onTrial.set(payload.process, steps);
    else if (payload.status === "withdrawn") onTrial.delete(payload.process);
    else {
      before.set(payload.process, current);
      inForce.set(payload.process, steps);
      onTrial.delete(payload.process);
    }
  }
  const changes = new Map<string, ProcessChange>();
  for (const process of environment.processes) {
    const now = inForce.get(process.id) ?? process.steps;
    const trial = onTrial.get(process.id);
    const was = before.get(process.id);
    if (trial) changes.set(process.id, changedProcess({ ...process, steps: now }, trial, "trial"));
    else if (was)
      changes.set(process.id, changedProcess({ ...process, steps: was }, now, "adopted"));
  }
  if (changes.size === 0) return { environment, changes };
  return {
    environment: {
      ...environment,
      processes: environment.processes.map((p) => changes.get(p.id)?.process ?? p),
    },
    changes,
  };
}
