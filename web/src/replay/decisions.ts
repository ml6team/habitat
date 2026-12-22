// A person's answer to a waiting gate decision (design note 054): the Gate view's only write,
// on a live control with a decisions token. The token travels in a header, never in a cookie
// or the URL, as the visit API's does (note 034).
import type { Fetched } from "./http";

export const PERSON_HEADER = "X-Habitat-Person";
export const DECISIONS_PATH = "/api/decisions";
export const TOKEN_KEY = "habitat.decisions.token";

export function answerPath(seq: number, approve: boolean): string {
  return `${DECISIONS_PATH}/${seq}/${approve ? "approve" : "decline"}`;
}

export async function postAnswer<T>(
  seq: number,
  approve: boolean,
  body: { readonly run: string; readonly reason: string },
  token: string,
): Promise<Fetched<T>> {
  try {
    const response = await fetch(answerPath(seq, approve), {
      method: "POST",
      headers: { "Content-Type": "application/json", [PERSON_HEADER]: token },
      body: JSON.stringify(body),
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
