"use client";

// What the map reads of an experiment (design note 152 §3): the experiment in the address,
// else control's default; its baseline condition's run and its loops' runs in order, each run's
// log page by page. Every read is a GET. While a loop runs on a live control, the running runs'
// logs are read again every second and the experiment every five, for a new loop.
import { useEffect, useRef, useState } from "react";
import type { components } from "../../api/schema";
import type { Envelope } from "../../domain/types";
import { EVENTS_PAGE, getJson } from "../../replay/http";
import { EXPERIMENTS_PATH, experimentPath } from "../../workbench/address";
import type { RunOfExperiment } from "../timeline";

type Schemas = components["schemas"];
type ExperimentView = Schemas["ExperimentView"];
type ExperimentsView = Schemas["ExperimentsView"];

export type ExperimentRead =
  | { readonly status: "loading" }
  /** No experiment to replay: a replay of one run, or a record without one. */
  | { readonly status: "none" }
  | {
      readonly status: "ready";
      readonly experiment: string;
      readonly runs: readonly RunOfExperiment[];
      /** Each loop's agent by name, as the experiment names them. */
      readonly agents: ReadonlyMap<string, string>;
    };

function runEventsPath(run: string, after: number): string {
  return `/api/events?run=${encodeURIComponent(run)}&after=${after}&limit=${EVENTS_PAGE}`;
}

async function eventsOf(run: string, after: number, signal: AbortSignal): Promise<Envelope[]> {
  const log: Envelope[] = [];
  let cursor = after;
  for (;;) {
    const page = await getJson<{ events: Envelope[]; next_after: number }>(
      runEventsPath(run, cursor),
      signal,
    );
    if (!page.ok) throw new Error(page.message);
    log.push(...page.value.events);
    if (page.value.events.length === 0 || page.value.next_after === cursor) return log;
    cursor = page.value.next_after;
  }
}

interface Row {
  readonly run: string;
  readonly loop: number | null;
  readonly agent: string | null;
  readonly department: string | null;
  readonly verdict: RunOfExperiment["verdict"];
  readonly running: boolean;
}

function rowsOf(view: ExperimentView): Row[] {
  const loops = [...view.loops]
    .sort((a, b) => a.loop - b.loop)
    .map(
      (loop): Row => ({
        run: loop.run,
        loop: loop.loop,
        agent: loop.agent || null,
        department: loop.department || null,
        verdict:
          loop.verdict === "adopted" ||
          loop.verdict === "no_better" ||
          loop.verdict === "not_settled"
            ? loop.verdict
            : null,
        running: loop.running,
      }),
    );
  const baseline: Row[] = view.baseline
    ? [
        {
          run: view.baseline.run,
          loop: null,
          agent: null,
          department: null,
          verdict: null,
          running: false,
        },
      ]
    : [];
  return [...baseline, ...loops];
}

function agentsOf(view: ExperimentView): Map<string, string> {
  const agents = new Map<string, string>();
  for (const loop of view.loops) if (loop.agent) agents.set(loop.agent, loop.agent_name);
  return agents;
}

const LOG_MS = 1000;
const EXPERIMENT_MS = 5000;

/** The experiment's runs and their logs; `enabled` false reads nothing. `live` is whether
 * control serves a live record. */
export function useExperiment(enabled: boolean, live: boolean): ExperimentRead {
  const [read, setRead] = useState<ExperimentRead>({ status: enabled ? "loading" : "none" });
  const known = useRef<ExperimentRead>(read);
  known.current = read;

  useEffect(() => {
    if (!enabled) {
      setRead({ status: "none" });
      return;
    }
    const abort = new AbortController();
    const signal = abort.signal;
    const named = new URLSearchParams(window.location.search).get("experiment");
    let experiment: string | null = named;

    const load = async (): Promise<void> => {
      if (experiment === null) {
        const list = await getJson<ExperimentsView>(EXPERIMENTS_PATH, signal);
        experiment = list.ok ? (list.value.default ?? null) : null;
      }
      if (experiment === null) {
        setRead({ status: "none" });
        return;
      }
      const view = await getJson<ExperimentView>(experimentPath(experiment), signal);
      if (!view.ok) {
        setRead({ status: "none" });
        return;
      }
      const rows = rowsOf(view.value);
      const logs = await Promise.all(rows.map((row) => eventsOf(row.run, -1, signal)));
      if (signal.aborted) return;
      const runs = rows
        .map((row, index): RunOfExperiment => ({ ...row, log: logs[index] ?? [] }))
        .filter((run) => run.log.length > 0);
      setRead(
        runs.length > 0
          ? { status: "ready", experiment, runs, agents: agentsOf(view.value) }
          : { status: "none" },
      );
    };

    // A live loop: its log grows, and a new loop may start.
    const more = async (): Promise<void> => {
      const now = known.current;
      if (now.status !== "ready" || !now.runs.some((r) => r.running)) return;
      const runs = await Promise.all(
        now.runs.map(async (run) => {
          if (!run.running) return run;
          const after = run.log.at(-1)?.seq ?? -1;
          const added = await eventsOf(run.run, after, signal);
          return added.length > 0 ? { ...run, log: [...run.log, ...added] } : run;
        }),
      );
      if (signal.aborted || known.current !== now) return;
      if (runs.some((run, index) => run !== now.runs[index])) setRead({ ...now, runs });
    };

    load().catch(() => {
      if (!signal.aborted) setRead({ status: "none" });
    });
    if (!live) return () => abort.abort();
    const logs = setInterval(() => {
      more().catch(() => undefined);
    }, LOG_MS);
    const views = setInterval(() => {
      const now = known.current;
      if (now.status === "ready" && now.runs.some((r) => r.running)) load().catch(() => undefined);
    }, EXPERIMENT_MS);
    return () => {
      clearInterval(logs);
      clearInterval(views);
      abort.abort();
    };
  }, [enabled, live]);

  return read;
}
