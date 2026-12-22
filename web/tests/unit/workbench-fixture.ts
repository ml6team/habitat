// What the workbench's unit tests read (design note 147): the recorded responses of note 150
// §6 (tests/fixtures/workbench/responses), the organisation a page would load, and names made
// from it as a page makes them.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { components } from "../../src/api/schema";
import type { Envelope, OrganisationView } from "../../src/domain/types";
import { environmentOf, type MapEnvironment, vocabularyFor } from "../../src/map/environment";
import { type Names, namesFor } from "../../src/workbench/words";

export type Schemas = components["schemas"];

const FIXTURES = fileURLToPath(new URL("../fixtures/", import.meta.url));

export function recorded<T>(name: string): T {
  return JSON.parse(readFileSync(`${FIXTURES}workbench/responses/${name}.json`, "utf8")) as T;
}

export function loadLog(run: string): Envelope[] {
  return readFileSync(`${FIXTURES}${run}/events.jsonl`, "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function organisationOf(name: string): OrganisationView {
  return JSON.parse(
    readFileSync(`${FIXTURES}map/${name}.organisation.json`, "utf8"),
  ) as OrganisationView;
}

export interface Setting {
  readonly environment: MapEnvironment;
  readonly names: Names;
}

/** The environment and names of one of the map's organisations, with the agents the
 * experiment's loops name. */
export function setting(
  organisation = "commerce-demo",
  experiment: Schemas["ExperimentView"] | null = null,
): Setting {
  const view = organisationOf(organisation);
  const environment = environmentOf(view);
  const agents = new Map((experiment?.loops ?? []).map((l) => [l.agent, l.agent_name]));
  return { environment, names: namesFor(environment, vocabularyFor(view, environment.id), agents) };
}

export function copy<T>(value: T): T {
  return structuredClone(value);
}
