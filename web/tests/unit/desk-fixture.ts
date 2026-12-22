// The desk fixture run, written by tests/fixtures/make_desk_run.py from the Python packages.
import { readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Envelope, EpisodeArchive, Outcome, RunState } from "../../src/domain/types";

const RUN = fileURLToPath(new URL("../fixtures/desk-run/", import.meta.url));

export function deskEnvelopes(): Envelope[] {
  return readFileSync(`${RUN}events.jsonl`, "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function deskExpectedState(): RunState {
  return JSON.parse(readFileSync(`${RUN}expected-state.json`, "utf8")) as RunState;
}

export function deskArchives(): EpisodeArchive[] {
  const folder = `${RUN}trajectories/`;
  return readdirSync(folder)
    .filter((name) => name.endsWith(".json"))
    .sort()
    .map((name) => JSON.parse(readFileSync(folder + name, "utf8")) as EpisodeArchive);
}

export function archiveWith(outcome: Outcome): EpisodeArchive {
  const found = deskArchives().find((archive) => archive.grade.outcome === outcome);
  if (found === undefined) throw new Error(`the desk fixture has no ${outcome} archive`);
  return found;
}
