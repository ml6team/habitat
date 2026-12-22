// Read-only HTTP reads from the control API. Every request is a GET (B018.2); the paths are
// relative, so the static export and the dev server's /api rewrite both reach control.
export type Fetched<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly message: string };

export const EPISODES_PATH = "/api/episodes";
export const MODELS_PATH = "/api/models";

/** An episode's turns after `after`, as it plays (design note 128 §3). */
export function episodeTurnsPath(episode: string, after: number): string {
  return `${EPISODES_PATH}/${encodeURIComponent(episode)}/turns?after=${after}`;
}

export function trajectoryPath(digest: string): string {
  return `/api/trajectories/${encodeURIComponent(digest)}`;
}

export const REGISTRY_PATH = "/api/registry";
export const ENVIRONMENTS_PATH = "/api/environments";
export const PLUGINS_PATH = "/api/plugins";
export const RECURSION_PATH = "/api/recursion";

/** An artefact's content; the API serves only artefacts the replayed run registered (B024.2),
 * or, with `run`, those that run registered (B136.1). */
export function artefactPath(id: string, run: string | null = null): string {
  const query = run === null ? "" : `?run=${encodeURIComponent(run)}`;
  return `/api/artefacts/${encodeURIComponent(id)}${query}`;
}

export async function getJson<T>(path: string, signal: AbortSignal): Promise<Fetched<T>> {
  try {
    const response = await fetch(path, { method: "GET", signal });
    if (!response.ok) {
      const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      const detail = typeof body?.detail === "string" ? `: ${body.detail}` : "";
      return { ok: false, message: `${response.status} ${response.statusText}${detail}` };
    }
    return { ok: true, value: (await response.json()) as T };
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
}

export const RUN_PATH = "/api/run";
export const EVENTS_PAGE = 5000;

export function eventsPath(after: number, limit = EVENTS_PAGE): string {
  return `/api/events?after=${after}&limit=${limit}`;
}

/** The floor projection up to seq `at` (note 035). */
export function floorPath(at: number): string {
  return `/api/floor?at=${at}`;
}

// Phase 9 projections (notes 039, 055, 056 and 058), all read-only.
export const TRAJECTORIES_PATH = "/api/trajectories";
export const TELEMETRY_PATH = "/api/telemetry";
export const TIMELINE_PATH = "/api/timeline";
export const FRONTIER_PATH = "/api/frontier";
export const LAYERS_PATH = "/api/layers";
export const CALIBRATION_PATH = "/api/calibration";
// Design note 098: the served run's layer experiment scorecard.
export const LAB_PATH = "/api/lab";
// Design note 055, amendment of 21 Oct 2026: the Overview's lab cards, not at the cursor.
export const RUNS_PATH = "/api/runs";
export const BASELINES_PATH = "/api/baselines";
// Design note 126 §4: the workspace's environments, which group the lab and name the floor.
export const ORGANISATION_PATH = "/api/organisation";
