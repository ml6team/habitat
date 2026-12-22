// Design note 147 §1: what a view shows is in the URL's query, as the map's view is. The app
// is a static export, so there is no page per case. A run's name may be in an address and is
// never in a page's text (note 150 §6). Pure.
import { LOOP_PARAM, type LoopPick, loopOf } from "./loops";

export const VIEWS = [
  { id: "experiment", word: "Experiment", path: "/" },
  { id: "cases", word: "Cases", path: "/cases" },
  { id: "agent", word: "Agent", path: "/agent" },
  { id: "decisions", word: "Decisions", path: "/decisions" },
  { id: "map", word: "Map", path: "/map" },
] as const;
export type ViewId = (typeof VIEWS)[number]["id"];

export const TRACE_PATH = "/trace";

export const FILTERS = ["all", "wrong", "not_verified", "to_person"] as const;
export type CaseFilter = (typeof FILTERS)[number];

/** What a workbench address names. */
export interface Query {
  readonly experiment: string | null;
  readonly run: string | null;
  readonly case: string | null;
  readonly agent: string | null;
  /** The run whose cases the list of Cases is limited to (`in=`); the picked case's own run
   * is `run`. */
  readonly scope: string | null;
  /** The trace's picked step; none is the whole case. */
  readonly step: number | null;
  readonly filter: CaseFilter;
  /** The learning loop selected (note 153 §1): none is All loops. */
  readonly loop: LoopPick;
}

export function queryOf(search: string): Query {
  const params = new URLSearchParams(search);
  const step = params.get("step");
  const filter = params.get("filter") as CaseFilter | null;
  return {
    experiment: params.get("experiment"),
    run: params.get("run"),
    case: params.get("case"),
    agent: params.get("agent"),
    scope: params.get("in"),
    step: step !== null && /^\d+$/.test(step) ? Number(step) : null,
    filter: filter !== null && FILTERS.includes(filter) ? filter : "all",
    loop: loopOf(search),
  };
}

export type Params = Readonly<Record<string, string | number | null | undefined>>;

/** A path with its query: empty values are left out, the rest keep the order given. */
export function href(path: string, params: Params = {}): string {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") query.set(name, String(value));
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

export interface NavLink {
  readonly id: ViewId;
  readonly word: string;
  readonly href: string;
  readonly current: boolean;
}

/** The top bar's five words (B147.9). A named experiment stays named from view to view, and so
 * does a selected learning loop (B153.7). */
export function navOf(
  current: ViewId,
  experiment: string | null = null,
  loop: LoopPick = null,
): readonly NavLink[] {
  return VIEWS.map((view) => ({
    id: view.id,
    word: view.word,
    href: href(view.path, { experiment, loop: loop === null ? null : String(loop) }),
    current: view.id === current,
  }));
}

/** The same view with another experiment picked (note 151 §2, B151.8): the path and every
 * other part of the query stay; `experiment` is set, in place when it was there. The loop
 * selected is dropped (B153.3): another experiment has other loops. */
export function pickedHref(pathname: string, search: string, experiment: string): string {
  const query = new URLSearchParams(search);
  query.set("experiment", experiment);
  query.delete(LOOP_PARAM);
  return `${pathname}?${query.toString()}`;
}

/** A case's key (note 150 §1): its run and its id. */
export interface CaseKey {
  readonly run: string | null;
  readonly case: string;
}

/** Which cases the list of Cases holds: one run's, one agent's, one outcome's. */
export interface ListScope {
  readonly scope?: string | null;
  readonly agent?: string | null;
  readonly filter?: CaseFilter;
}

function scopeParams(list: ListScope): Params {
  return {
    in: list.scope,
    agent: list.agent,
    filter: list.filter && list.filter !== "all" ? list.filter : null,
  };
}

/** A case in Cases; `list` keeps the list it was picked from. */
export function caseHref(
  key: CaseKey,
  experiment: string | null = null,
  list: ListScope = {},
): string {
  return href("/cases", { experiment, ...scopeParams(list), run: key.run, case: key.case });
}

/** The list of Cases with nothing picked. */
export function casesHref(list: ListScope, experiment: string | null = null): string {
  return href("/cases", { experiment, ...scopeParams(list) });
}

export function agentHref(agent: string, experiment: string | null = null): string {
  return href("/agent", { experiment, agent });
}

export function traceHref(
  key: CaseKey,
  step: number | null = null,
  experiment: string | null = null,
): string {
  return href(TRACE_PATH, { experiment, run: key.run, case: key.case, step });
}

/** "Show on the map": the map with a case or an agent picked (note 146, as changed by 147). */
export function mapHref(pick: { readonly case?: string; readonly agent?: string } = {}): string {
  return href("/map", { case: pick.case, agent: pick.agent });
}

export const DECISIONS_HREF = "/decisions";

// --- What the pages read (note 150 §6) -----------------------------------------------------

const part = encodeURIComponent;

export const EXPERIMENTS_PATH = "/api/experiments";
export function experimentPath(experiment: string): string {
  return `${EXPERIMENTS_PATH}/${part(experiment)}`;
}
export function verificationPath(experiment: string): string {
  return `${experimentPath(experiment)}/verification`;
}
export function casesPath(where: {
  readonly experiment: string | null;
  readonly scope: string | null;
  readonly agent: string | null;
  readonly filter: CaseFilter;
  readonly after?: string | null;
}): string {
  return href("/api/cases", {
    experiment: where.experiment,
    run: where.scope,
    agent: where.agent,
    filter: where.filter,
    after: where.after,
  });
}
export function casePath(key: CaseKey): string {
  return href(`/api/cases/${part(key.case)}`, { run: key.run });
}
export function caseTracePath(key: CaseKey): string {
  return href(`/api/cases/${part(key.case)}/trace`, { run: key.run });
}
export function sessionTracePath(
  run: string | null,
  episode: string,
  after: string | null = null,
): string {
  return href(`/api/episodes/${part(episode)}/trace`, { run, payload: 1, after });
}
export function agentPath(agent: string, experiment: string | null): string {
  return href(`/api/agents/${part(agent)}`, { experiment });
}
/** Every agent of the experiment, for the landing page (note 153 §3). */
export function agentsPath(experiment: string | null): string {
  return href("/api/agents", { experiment });
}
/** A run's requests to a person (note 153 §5). */
export function requestsPath(run: string | null): string {
  return href("/api/requests", { run });
}
