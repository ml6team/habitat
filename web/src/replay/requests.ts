// A person's answers to requests (design note 061): the desk's review control, on a live
// control with a decisions token. The token travels in a header, as for decisions (note 054).
import { PERSON_HEADER } from "./decisions";
import type { Fetched } from "./http";

export const REQUESTS_PATH = "/api/requests";
export const REVIEWS_PATH = "/api/reviews";

export type Verdict = "ok" | "rework" | "grade_wrong";

async function post<T>(path: string, body: unknown, token: string): Promise<Fetched<T>> {
  try {
    const response = await fetch(path, {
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

/** A review answering the request at `seq`, or an unasked review when `seq` is null. */
export function postReview<T>(
  run: string,
  episode: string,
  seq: number | null,
  verdict: Verdict,
  note: string,
  token: string,
): Promise<Fetched<T>> {
  return seq === null
    ? post<T>(REVIEWS_PATH, { run, episode, verdict, note }, token)
    : post<T>(
        `${REQUESTS_PATH}/${seq}/answer`,
        { run, answer: { kind: "review", verdict, note } },
        token,
      );
}

/** What a person answers a request with from the map (design note 146 §5): approve or refuse a
 * decision, or pass or send back a case handed to them. */
export type MapAnswer =
  | { readonly kind: "approve" | "decline"; readonly reason: string }
  | { readonly kind: "review"; readonly verdict: Verdict; readonly note: string };

/** The answer a request of this reason takes; none for a request the map does not answer. */
export function mapAnswer(reason: string, approve: boolean): MapAnswer | null {
  switch (reason) {
    case "supervised_gate":
    case "guard_hold":
    case "promotion_review":
      return { kind: approve ? "approve" : "decline", reason: "" };
    case "handoff":
    case "autonomy_sample":
      return { kind: "review", verdict: approve ? "ok" : "rework", note: "" };
    default:
      return null;
  }
}

export function postMapAnswer<T>(
  run: string,
  seq: number,
  answer: MapAnswer,
  token: string,
): Promise<Fetched<T>> {
  return post<T>(`${REQUESTS_PATH}/${seq}/answer`, { run, answer }, token);
}
