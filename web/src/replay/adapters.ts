// A person's decision on an adapter version (note 163 §8): the decisions token in the same
// header as the Gate's (note 054), on a live control whose record is the environment's database.
import type { components } from "../api/schema";
import { PERSON_HEADER } from "./decisions";
import type { Fetched } from "./http";

export type AdaptersView = components["schemas"]["AdaptersView"];
export type AdapterVersion = components["schemas"]["AdapterVersion"];
export type AdapterAnswered = components["schemas"]["AdapterAnswered"];
export type AdapterDecision = "approve" | "refuse" | "retire";

export const ADAPTERS_PATH = "/api/adapters";

export function adapterPath(digest: string, decision: AdapterDecision): string {
  return `${ADAPTERS_PATH}/${encodeURIComponent(digest)}/${decision}`;
}

export async function postAdapterDecision(
  digest: string,
  decision: AdapterDecision,
  reason: string,
  token: string,
): Promise<Fetched<AdapterAnswered>> {
  try {
    const response = await fetch(adapterPath(digest, decision), {
      method: "POST",
      headers: { "Content-Type": "application/json", [PERSON_HEADER]: token },
      body: JSON.stringify({ reason: reason.trim() }),
    });
    if (!response.ok) {
      const found = (await response.json().catch(() => null)) as { detail?: unknown } | null;
      const detail = typeof found?.detail === "string" ? found.detail : response.statusText;
      return { ok: false, message: `${response.status}: ${detail}` };
    }
    return { ok: true, value: (await response.json()) as AdapterAnswered };
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
}
