// Design note 146 §5 (B146.3): whether the map is live or a replay, and a run's honesty label
// in plain words when what it shows was not played by real agents and graders. No profile's
// name appears (B146.2). Pure.
import type { Envelope, RunInfo } from "../domain/types";

export interface Honesty {
  readonly mode: "Live" | "Replay";
  /** In words, for a sample or a synthetic run; none for a recorded or a live one. */
  readonly label: string | null;
}

export function honestyOf(run: RunInfo, log: readonly Envelope[]): Honesty {
  const profile = run.run?.profile ?? "";
  const executors = new Set(
    log.flatMap((e) => (e.payload.type === "DayStarted" ? [e.payload.executor] : [])),
  );
  const label =
    profile === "sample"
      ? "Sample run. Its verdicts are made up."
      : profile === "synthetic" || executors.has("synthetic")
        ? "Synthetic run. Its verdicts are made up."
        : executors.has("matrix")
          ? "Simulated day. Outcomes come from a table of scores."
          : null;
  return { mode: run.mode === "live" ? "Live" : "Replay", label };
}
