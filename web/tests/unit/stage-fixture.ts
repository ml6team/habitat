// The stage's fixture runs, written by tests/fixtures/make_stage_run.py (design note 145 §2e).
import { readFileSync } from "node:fs";
import type { Envelope } from "../../src/domain/types";
import type { VerificationMap } from "../../src/floor/contract";

export const STAGE_RUNS = ["graduated", "comparison-only", "futility", "cap"] as const;
export type StageRun = (typeof STAGE_RUNS)[number];

/** The proof spec's own synthetic dry run (`habitat experiment proof-telco-context --simulate
 * --workspace examples/commerce-demo --profile workstation_fast`), copied as it came. */
export type ProofRun = "proof-dry-run";

export function stageLog(run: StageRun | ProofRun): Envelope[] {
  return readFileSync(new URL(`../fixtures/stage-run/${run}/events.jsonl`, import.meta.url), "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function stageMap(name: "before" | "after"): VerificationMap {
  return JSON.parse(
    readFileSync(
      new URL(`../fixtures/stage-run/verification-${name}.json`, import.meta.url),
      "utf8",
    ),
  ) as VerificationMap;
}

/** A small seeded generator (mulberry32), so property tests draw the same cases every run. */
export function seeded(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
