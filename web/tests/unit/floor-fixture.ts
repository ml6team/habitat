// The floor fixture runs, written by tests/fixtures/make_floor_runs.py (design note 035). The
// floor projection comes from the Python function the control API serves, run once through uv
// (as B008.9 does), so these tests cannot drift from `/api/floor`.
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Envelope, FloorView, RunState } from "../../src/domain/types";

const REPO = fileURLToPath(new URL("../../..", import.meta.url));
const FIXTURES = fileURLToPath(new URL("../fixtures/", import.meta.url));

export type FloorRun = "floor-run" | "visit-run";

export function floorEnvelopes(run: FloorRun): Envelope[] {
  return readFileSync(`${FIXTURES}${run}/events.jsonl`, "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

export function floorExpectedState(run: FloorRun): RunState {
  return JSON.parse(readFileSync(`${FIXTURES}${run}/expected-state.json`, "utf8")) as RunState;
}

const DUMP = [
  "import json, sys",
  "from pathlib import Path",
  "from habitat_core.jsonl import load",
  "from habitat_core.floor_view import floor_view",
  "log = load(Path(sys.argv[1]).read_text(encoding='utf-8')).log",
  "at = int(sys.argv[2])",
  "print(json.dumps(floor_view(e for e in log if e.seq <= at).model_dump(mode='json')))",
].join("\n");

const cache = new Map<string, FloorView>();

/** The Python floor projection of `run` up to seq `at`, as `/api/floor?at=` serves it. */
export function pythonFloor(run: FloorRun, at: number): FloorView {
  const key = `${run}@${at}`;
  const found = cache.get(key);
  if (found !== undefined) return found;
  const output = execFileSync(
    "uv",
    [
      "run",
      "-q",
      "--project",
      "packages/habitat-core",
      "python",
      "-c",
      DUMP,
      `${FIXTURES}${run}/events.jsonl`,
      String(at),
    ],
    { cwd: REPO, encoding: "utf8", env: { ...process.env, PYTHON_DOTENV_DISABLED: "1" } },
  );
  const view = JSON.parse(output) as FloorView;
  cache.set(key, view);
  return view;
}
