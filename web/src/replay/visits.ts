// The live floor's visit API (design note 034): the page's only writes. Every write is JSON;
// a visit's own routes carry its token in a header, never in a cookie or the URL.
import type { Fetched } from "./http";

export const VISIT_HEADER = "X-Habitat-Visit";
export const VISITS_PATH = "/api/visits";

export function cardsPath(department: string): string {
  return `${VISITS_PATH}/cards?department=${encodeURIComponent(department)}`;
}

export function visitPath(visit: string): string {
  return `${VISITS_PATH}/${encodeURIComponent(visit)}`;
}

export function turnsPath(visit: string, after: number): string {
  return `${visitPath(visit)}/turns?after=${after}`;
}

async function answered<T>(response: Response): Promise<Fetched<T>> {
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    const detail = typeof body?.detail === "string" ? body.detail : response.statusText;
    return { ok: false, message: `${response.status}: ${detail}` };
  }
  return { ok: true, value: (await response.json()) as T };
}

function headers(token: string | null, json: boolean): Record<string, string> {
  return {
    ...(json ? { "Content-Type": "application/json" } : {}),
    ...(token === null ? {} : { [VISIT_HEADER]: token }),
  };
}

export async function readVisit<T>(
  path: string,
  token: string | null,
  signal?: AbortSignal,
): Promise<Fetched<T>> {
  try {
    const init: RequestInit = { method: "GET", headers: headers(token, false) };
    if (signal !== undefined) init.signal = signal;
    return answered<T>(await fetch(path, init));
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
}

export async function postVisit<T>(
  path: string,
  body: unknown,
  token: string | null,
): Promise<Fetched<T>> {
  try {
    const response = await fetch(path, {
      method: "POST",
      headers: headers(token, true),
      body: JSON.stringify(body ?? {}),
    });
    return answered<T>(response);
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) };
  }
}

/** A visit's token, kept for this tab only so a reload can carry on the conversation. */
export function rememberToken(visit: string, token: string): void {
  try {
    window.sessionStorage.setItem(`habitat-visit-${visit}`, token);
  } catch {
    // Storage may be unavailable; the visit then lasts as long as the page.
  }
}

export function tokenOf(visit: string, held: ReadonlyMap<string, string>): string | null {
  const found = held.get(visit);
  if (found !== undefined) return found;
  try {
    return window.sessionStorage.getItem(`habitat-visit-${visit}`);
  } catch {
    return null;
  }
}
