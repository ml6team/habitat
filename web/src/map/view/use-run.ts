"use client";

// What the map reads of a run (design note 146): the organisation, the run's own facts, its
// event log and the atlas's metadata. Every read is a GET; a live run is read again each second.
import { useCallback, useEffect, useRef, useState } from "react";
import type { Envelope, OrganisationView, RequestsView, RunInfo } from "../../domain/types";
import { eventsPath, getJson, ORGANISATION_PATH, RUN_PATH } from "../../replay/http";
import { REQUESTS_PATH } from "../../replay/requests";
import { ATLAS_META, type AtlasMeta } from "../atlas";

export interface RunData {
  readonly organisation: OrganisationView;
  readonly run: RunInfo;
  readonly log: readonly Envelope[];
  readonly atlas: AtlasMeta;
  /** A live run's requests to people, and whether this server takes answers. */
  readonly requests: RequestsView | null;
}

export type Loaded =
  | { readonly status: "loading" }
  | { readonly status: "failed"; readonly message: string }
  | { readonly status: "ready"; readonly data: RunData; readonly reload: () => void };

async function pagesAfter(after: number, signal: AbortSignal): Promise<Envelope[]> {
  const log: Envelope[] = [];
  let cursor = after;
  for (;;) {
    const page = await getJson<{ events: Envelope[]; next_after: number }>(
      eventsPath(cursor),
      signal,
    );
    if (!page.ok) throw new Error(page.message);
    log.push(...page.value.events);
    if (page.value.events.length === 0 || page.value.next_after === cursor) return log;
    cursor = page.value.next_after;
  }
}

async function need<T>(path: string, signal: AbortSignal): Promise<T> {
  const found = await getJson<T>(path, signal);
  if (!found.ok) throw new Error(`${path}: ${found.message}`);
  return found.value;
}

const LIVE_POLL_MS = 1000;

export function useRun(): Loaded {
  const [data, setData] = useState<RunData | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const latest = useRef<RunData | null>(null);
  latest.current = data;

  const refresh = useCallback(async (signal: AbortSignal) => {
    const known = latest.current;
    if (!known) return;
    const last = known.log.at(-1)?.seq ?? -1;
    const [more, requests] = await Promise.all([
      pagesAfter(last, signal),
      getJson<RequestsView>(REQUESTS_PATH, signal),
    ]);
    if (signal.aborted) return;
    setData({
      ...known,
      log: more.length > 0 ? [...known.log, ...more] : known.log,
      requests: requests.ok ? requests.value : known.requests,
    });
  }, []);

  useEffect(() => {
    const abort = new AbortController();
    Promise.all([
      need<OrganisationView>(ORGANISATION_PATH, abort.signal),
      need<RunInfo>(RUN_PATH, abort.signal),
      pagesAfter(-1, abort.signal),
      need<AtlasMeta>(ATLAS_META, abort.signal),
    ])
      .then(async ([organisation, run, log, atlas]) => {
        const requests =
          run.mode === "live" ? await getJson<RequestsView>(REQUESTS_PATH, abort.signal) : null;
        setData({ organisation, run, log, atlas, requests: requests?.ok ? requests.value : null });
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return;
        setFailure(error instanceof Error ? error.message : String(error));
      });
    return () => abort.abort();
  }, []);

  const live = data?.run.mode === "live";
  useEffect(() => {
    if (!live) return;
    const abort = new AbortController();
    const timer = setInterval(() => {
      refresh(abort.signal).catch(() => undefined);
    }, LIVE_POLL_MS);
    return () => {
      clearInterval(timer);
      abort.abort();
    };
  }, [live, refresh]);

  const reload = useCallback(() => {
    refresh(new AbortController().signal).catch(() => undefined);
  }, [refresh]);

  if (failure !== null) return { status: "failed", message: failure };
  if (data === null) return { status: "loading" };
  return { status: "ready", data, reload };
}
