import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Envelope, RunState } from "../../src/domain/types";

const SAMPLE = fileURLToPath(new URL("../../../fixtures/sample-run/", import.meta.url));

export function sampleEnvelopes(): Envelope[] {
  return readFileSync(`${SAMPLE}events.jsonl`, "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function expectedState(): RunState {
  return JSON.parse(readFileSync(`${SAMPLE}expected-state.json`, "utf8")) as RunState;
}

/** The floor engine's events, which only it writes (notes 031 and 035). */
const FLOOR_ONLY = new Set([
  "ClockAdvanced",
  "AgentPlaced",
  "AgentMoved",
  "DayStarted",
  "DayEnded",
]);

/** The sample run as a dev, experiment or baseline run logs it: no clock tick, no agent placed
 * or moved. `fold` checks neither seq nor hash, so dropping events keeps a foldable log. */
export function clocklessEnvelopes(): Envelope[] {
  return sampleEnvelopes().filter((e) => !FLOOR_ONLY.has(e.payload.type));
}
