// A person adopts a baseline version from the page (note 119 and 055 amendments of 21 Oct
// 2026): a live control with a decisions token takes it, as the Gate takes an approval (note
// 054). The token travels in the same header and is kept for the session the same way.
import { PERSON_HEADER } from "./decisions";
import type { Fetched } from "./http";

export type AdoptionReason = "new_scan" | "incorporate";

export interface AdoptionRequest {
  readonly reason: AdoptionReason;
  readonly cites: readonly string[];
  readonly note: string;
}

export function adoptPath(baseline: string): string {
  return `/api/baselines/${encodeURIComponent(baseline)}/adopt`;
}

/** The request from the form's fields: an incorporation cites the run it takes in. */
export function adoptionRequest(
  reason: AdoptionReason,
  run: string,
  note: string,
): AdoptionRequest {
  const cited = run.trim();
  return {
    reason,
    cites: reason === "incorporate" && cited !== "" ? [cited] : [],
    note: note.trim(),
  };
}

export async function postAdoption<T>(
  baseline: string,
  request: AdoptionRequest,
  token: string,
): Promise<Fetched<T>> {
  try {
    const response = await fetch(adoptPath(baseline), {
      method: "POST",
      headers: { "Content-Type": "application/json", [PERSON_HEADER]: token },
      body: JSON.stringify(request),
    });
    if (!response.ok) {
      const found = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      const detail = typeof found?.detail === "string" ? found.detail : response.statusText;
      return { ok: false, message: `${response.status}: ${detail}` };
    }
    return { ok: true, value: (await response.json()) as T };
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
}
