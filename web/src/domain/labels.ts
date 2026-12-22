// What a screen says about the run it shows (design note 035, visual brief §10). Every view
// carries one of these in the status line: replay, sample, simulated or live.
import type { LiveInfo, RunMeta } from "./types";

export type ComputeProfile = "local" | "workstation" | "fast" | "cloud";

export const PROFILES: readonly { readonly id: ComputeProfile; readonly label: string }[] = [
  { id: "local", label: "Local / owned models" },
  { id: "workstation", label: "Workstation / owned GPU" },
  { id: "fast", label: "Fast / mixed providers" },
  { id: "cloud", label: "Cloud / distributed" },
];

/** The compute profile a run's `models.yaml` profile belongs to, or null (sample, fixture). */
export function profileOf(profile: string): ComputeProfile | null {
  if (profile === "local" || profile.startsWith("local_")) return "local";
  if (profile === "workstation" || profile.startsWith("workstation_")) return "workstation";
  if (profile === "fast" || profile.startsWith("fast_")) return "fast";
  if (profile === "cloud" || profile.startsWith("cloud_")) return "cloud";
  return null;
}

/** The honesty label for the status line, from the run, its days' executors and live info;
 * `running`, the run's writer is alive (design note 128 §2). */
export function honestyLabel(
  run: RunMeta | null,
  executors: readonly string[],
  live: LiveInfo | null,
  running = false,
): string {
  if (live !== null) {
    const parts = ["LIVE", live.profile.toUpperCase(), live.transport.toUpperCase()];
    if (!live.guardrails) parts.push("NO GUARDRAILS");
    return parts.join(" · ");
  }
  if (running) return ["LIVE EXPERIMENT", ...(run ? [run.profile.toUpperCase()] : [])].join(" · ");
  if (run?.profile === "sample") return "SAMPLE RUN · VERDICTS SYNTHETIC";
  if (executors.includes("matrix")) return "SIMULATED DAY · OUTCOMES FROM SCORE MATRIX";
  if (executors.includes("synthetic")) return "SYNTHETIC DAY · VERDICTS SYNTHETIC";
  return "RECORDED RUN";
}
