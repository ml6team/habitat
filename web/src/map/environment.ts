// Design note 146 §1 (B146.8): what the map reads of an environment, from what the
// organisation's API serves. Every name, count and order comes from the environment's own
// declaration; nothing here knows an example environment. Pure.
import type { OrganisationView } from "../domain/types";
import {
  DEFAULT_VOCABULARY,
  type DeclaredVocabulary,
  type Vocabulary,
  vocabularyOf,
} from "../floor/contract";

export interface MapDepartment {
  readonly id: string;
  /** What its sign reads: the department's short title, else its name. */
  readonly name: string;
  /** As declared; the map shows a prop only for one of the twelve functions (B146.22). */
  readonly function: string | null;
  /** Whether somebody asks for its work; without one, cases arrive in its tray. */
  readonly requester: boolean;
  /** Its agents, the one at the front first. */
  readonly agents: readonly string[];
  /** People who work in the department itself, beside its agents. */
  readonly people: readonly string[];
}

/** Somebody who answers requests: a reviewer, an owner. An environment declares roles, never
 * a person by name (18 Nov 2026): the map says "the controller". */
export interface MapPerson {
  readonly id: string;
  /** The environment's word for the role ("reviewer", "controller"). */
  readonly role: string;
}

/** One step of a process: an agent's, in its department, or a person's. */
export interface MapStep {
  readonly department: string | null;
  readonly agent: string | null;
  readonly person: string | null;
  /** The task a step's case is recorded under, when the environment names it. */
  readonly task?: string | null;
}

export interface MapProcess {
  readonly id: string;
  readonly title: string;
  readonly steps: readonly MapStep[];
}

export interface MapEnvironment {
  readonly id: string;
  readonly name: string;
  /** In the environment's order: the order they stand along the back wall. */
  readonly departments: readonly MapDepartment[];
  readonly people: readonly MapPerson[];
  /** At least one when the environment has a department. */
  readonly processes: readonly MapProcess[];
}

export interface EnvironmentOptions {
  /** The environment to read; the first declared when absent or unknown. */
  readonly environment?: string | null;
  /** Agents the event log placed, for a department whose organisation names none. */
  readonly agents?: readonly { readonly id: string; readonly department: string }[];
  /** The run's own departments, for a replay that serves no organisation at all. */
  readonly departments?: readonly { readonly id: string; readonly name: string }[];
}

function distinct<T>(items: readonly T[]): T[] {
  return [...new Set(items)];
}

export function environmentOf(
  view: OrganisationView,
  options: EnvironmentOptions = {},
): MapEnvironment {
  const declared =
    view.environments.find((e) => e.id === options.environment) ?? view.environments[0] ?? null;
  // A bare replay serves no organisation: the floor is then the run's own departments.
  const known =
    view.departments.length > 0
      ? view.departments
      : (options.departments ?? []).map((d) => ({
          id: d.id,
          name: d.name,
          title: null,
          function: null,
          requester: true,
        }));
  const units = declared ? declared.units : known.map((d) => d.id);
  const logged = options.agents ?? [];

  const departments: MapDepartment[] = units.flatMap((unit) => {
    const info = known.find((d) => d.id === unit);
    if (!info) return [];
    const team = view.teams?.[unit];
    const front = team?.front ?? declared?.agents?.[unit];
    const named = distinct([
      ...(front ? [front] : []),
      ...(team?.roles.map((role) => role.agent) ?? []),
    ]);
    const placed = logged
      .filter((agent) => agent.department === unit && !named.includes(agent.id))
      .map((agent) => agent.id)
      .sort();
    return [
      {
        id: unit,
        name: info.title ?? info.name,
        function: info.function ?? null,
        requester: info.requester,
        agents: [...named, ...distinct(placed)],
        people: [],
      },
    ];
  });

  const departmentOf = (agent: string): string | null =>
    departments.find((d) => d.agents.includes(agent))?.id ?? null;

  const role = declared?.vocabulary?.person ?? DEFAULT_VOCABULARY.person;
  const asked = view.processes.flatMap((p) => p.steps.flatMap((s) => (s.person ? [s.person] : [])));
  const people: MapPerson[] = distinct([role, ...asked]).map((id) => ({
    id,
    role: id,
  }));

  const declaredProcesses: MapProcess[] = view.processes.map((process) => ({
    id: process.id,
    title: process.title ?? process.id,
    steps: process.steps.map((step) =>
      step.person
        ? { department: null, agent: null, person: step.person }
        : {
            department: step.agent ? departmentOf(step.agent) : null,
            agent: step.agent ?? null,
            person: null,
          },
    ),
  }));
  // An environment whose processes are journeys through its departments: each visit is a step.
  const journeys: MapProcess[] = view.scenarios.map((scenario) => ({
    id: scenario.id,
    title: scenario.title,
    steps: scenario.visits.map((visit) => ({
      department: visit.store,
      agent: departments.find((d) => d.id === visit.store)?.agents[0] ?? null,
      person: null,
    })),
  }));
  // An environment that declares neither: each department's own work is a process of one step.
  const own: MapProcess[] = departments.map((department) => ({
    id: department.id,
    title: department.name,
    steps: [{ department: department.id, agent: department.agents[0] ?? null, person: null }],
  }));
  const processes =
    declaredProcesses.length > 0 ? declaredProcesses : journeys.length > 0 ? journeys : own;

  return {
    id: declared?.id ?? "",
    name: declared?.name ?? "",
    departments,
    people,
    processes,
  };
}

/** The words of the environment the map shows (B145.33): what it declares, over the defaults. */
export function vocabularyFor(
  view: OrganisationView,
  environment: string | null = null,
): Vocabulary {
  const declared =
    view.environments.find((e) => e.id === environment) ?? view.environments[0] ?? null;
  const given = Object.fromEntries(
    Object.entries(declared?.vocabulary ?? {}).filter(([, word]) => typeof word === "string"),
  ) as DeclaredVocabulary;
  return vocabularyOf(given);
}
