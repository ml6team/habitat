"use client";

// What every workbench page reads (design note 147 §1): the address's query, the environment's
// declaration, whether control is live, and the experiment shown. Every read is a GET.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { components } from "../../api/schema";
import type { OrganisationView, RunInfo } from "../../domain/types";
import { ATLAS_META, type AtlasMeta } from "../../map/atlas";
import { environmentOf, type MapEnvironment, vocabularyFor } from "../../map/environment";
import { getJson, ORGANISATION_PATH, RUN_PATH } from "../../replay/http";
import { EXPERIMENTS_PATH, experimentPath, type Query, queryOf } from "../address";
import { type LoopOption, loopOptions } from "../loops";
import { type Names, namesFor } from "../words";

type Schemas = components["schemas"];
export type ExperimentView = Schemas["ExperimentView"];
export type ExperimentsView = Schemas["ExperimentsView"];

export type Read<T> =
  | { readonly status: "loading" }
  | { readonly status: "failed"; readonly message: string; readonly missing: boolean }
  | { readonly status: "ready"; readonly value: T };

export interface Reading<T> {
  readonly read: Read<T>;
  readonly reload: () => void;
}

const LOADING = { status: "loading" } as const;

/** One projection, read with a GET; read again every `every` ms on a live control. A path of
 * none reads nothing. What was read stays on the page while it is read again. */
export function useJson<T>(path: string | null, every: number | null = null): Reading<T> {
  const [state, setState] = useState<{ path: string | null; read: Read<T> }>({
    path,
    read: LOADING,
  });
  const [turn, setTurn] = useState(0);
  // biome-ignore lint/correctness/useExhaustiveDependencies: `turn` asks for the same path again
  useEffect(() => {
    if (path === null) return;
    const abort = new AbortController();
    const load = () =>
      getJson<T>(path, abort.signal).then((found) => {
        if (abort.signal.aborted) return;
        setState({
          path,
          read: found.ok
            ? { status: "ready", value: found.value }
            : { status: "failed", message: found.message, missing: /^404\b/.test(found.message) },
        });
      });
    load();
    const timer = every === null ? null : setInterval(load, every);
    return () => {
      if (timer !== null) clearInterval(timer);
      abort.abort();
    };
  }, [path, every, turn]);
  const reload = useCallback(() => setTurn((n) => n + 1), []);
  return { read: state.path === path ? state.read : LOADING, reload };
}

/** The address's query, read once the page is in a browser (the export is static). */
export function useQuery(): Query | null {
  const [query, setQuery] = useState<Query | null>(null);
  useEffect(() => {
    const read = () => setQuery(queryOf(window.location.search));
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);
  return query;
}

/** Goes to another address of the same page without loading it again: the query changes and
 * the page reads it. */
export function go(href: string): void {
  window.history.pushState(null, "", href);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** A link inside one page: its address is real, a plain click only changes the query. */
export function within(href: string) {
  return {
    href,
    onClick: (event: {
      preventDefault: () => void;
      metaKey: boolean;
      ctrlKey: boolean;
      shiftKey: boolean;
      button: number;
    }) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
      event.preventDefault();
      go(href);
    },
  };
}

export interface FrameData {
  readonly query: Query;
  /** The experiment shown: the query's, else control's default; none when it has none. */
  readonly experimentId: string | null;
  readonly experiment: ExperimentView | null;
  /** Every experiment control serves, for the top bar's list; none while it cannot be read. */
  readonly experiments: ExperimentsView | null;
  readonly environment: MapEnvironment;
  readonly names: Names;
  readonly atlas: AtlasMeta | null;
  /** Whether control is live; a replay only reads and offers no action (B147.1). */
  readonly live: boolean;
  readonly run: RunInfo;
  /** The top bar's loop dropdown, in the ring's order (note 153 §1). */
  readonly loops: readonly LoopOption[];
}

export type Framed =
  | { readonly status: "loading" }
  | { readonly status: "failed"; readonly message: string }
  | { readonly status: "ready"; readonly data: FrameData };

/** How often a live page reads its projection again. */
export const LIVE_MS = 2000;

export function useFrame(): Framed {
  const query = useQuery();
  const ready = query !== null;
  const organisation = useJson<OrganisationView>(ready ? ORGANISATION_PATH : null).read;
  const run = useJson<RunInfo>(ready ? RUN_PATH : null).read;
  const atlas = useJson<AtlasMeta>(ready ? ATLAS_META : null).read;
  const named = query?.experiment ?? null;
  // Read whether or not one is named: the top bar lists them (note 151 §2).
  const list = useJson<ExperimentsView>(ready ? EXPERIMENTS_PATH : null).read;
  const experimentId = named ?? (list.status === "ready" ? (list.value.default ?? null) : null);
  const live = run.status === "ready" && run.value.mode === "live";
  const experiment = useJson<ExperimentView>(
    experimentId === null ? null : experimentPath(experimentId),
    live ? LIVE_MS : null,
  ).read;
  // The last experiment read stays while a live page reads it again.
  const known = useRef<ExperimentView | null>(null);
  if (experiment.status === "ready") known.current = experiment.value;

  const organisationValue = organisation.status === "ready" ? organisation.value : null;
  const shown = experiment.status === "ready" ? experiment.value : known.current;
  const base = useMemo(() => {
    if (organisationValue === null) return null;
    const environment = environmentOf(organisationValue);
    const vocabulary = vocabularyFor(organisationValue, environment.id);
    return { environment, vocabulary };
  }, [organisationValue]);
  const names = useMemo(() => {
    if (base === null) return null;
    const agents = new Map<string, string>();
    for (const loop of shown?.loops ?? []) agents.set(loop.agent, loop.agent_name);
    return namesFor(base.environment, base.vocabulary, agents);
  }, [base, shown]);
  const loops = useMemo(() => (names === null ? [] : loopOptions(shown, names)), [shown, names]);

  if (query === null || organisation.status === "loading" || run.status === "loading")
    return LOADING;
  if (organisation.status === "failed") return { status: "failed", message: organisation.message };
  if (run.status === "failed") return { status: "failed", message: run.message };
  const waiting =
    (named === null && list.status === "loading") ||
    (experimentId !== null && experiment.status === "loading" && known.current === null);
  if (waiting || base === null || names === null) return LOADING;
  return {
    status: "ready",
    data: {
      query,
      experimentId,
      experiment: shown,
      experiments: list.status === "ready" ? list.value : null,
      environment: base.environment,
      names,
      atlas: atlas.status === "ready" ? atlas.value : null,
      live,
      run: run.value,
      loops,
    },
  };
}
