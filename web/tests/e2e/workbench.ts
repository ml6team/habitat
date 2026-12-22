// Design note 147: the workbench's scenarios read the projections of note 150 §6 from
// `habitat replay` of the fixture export (tests/fixtures/workbench/experiment), served with the
// commerce demo's workspace (playwright.config.ts). The recorded responses
// (tests/fixtures/workbench/responses) are those same projections' answers, written by
// control's own writer: a scenario reads what it expects from them. A scenario answers a route
// itself only for a case the fixture lacks (sealed counts, a case not verified, no trace
// record, a tool the policy does not name, a session still playing, live requests and their
// answers, two verification maps), from a response built from the typed shapes.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Page, Request, Route } from "@playwright/test";
import type { components } from "../../src/api/schema";

type Schemas = components["schemas"];
export type ExperimentView = Schemas["ExperimentView"];
export type ExperimentsView = Schemas["ExperimentsView"];
export type CasesPage = Schemas["CasesPage"];
export type CaseListRow = Schemas["CaseListRow"];
export type CaseDetail = Schemas["CaseDetail"];
export type CaseTrace = Schemas["CaseTrace"];
export type SessionTrace = Schemas["SessionTrace"];
export type Call = Schemas["Call"];
export type AgentDetail = Schemas["AgentDetail"];
export type ToolsView = Schemas["ToolsView"];
export type VerificationChange = Schemas["VerificationChange"];
export type RequestsView = Schemas["RequestsView"];
export type RequestRow = Schemas["RequestRow"];
export type RunInfo = Schemas["RunInfo"];
export type Marks = Schemas["Marks"];
export type LoopRow = Schemas["LoopRow"];

const RESPONSES = fileURLToPath(new URL("../fixtures/workbench/responses/", import.meta.url));

export function recorded<T>(name: string): T {
  return JSON.parse(readFileSync(`${RESPONSES}${name}.json`, "utf8")) as T;
}

/** A copy a test may change. */
export function copy<T>(value: T): T {
  return structuredClone(value);
}

/** An answer, or what makes one from the request's address; `null` answers 404. */
type Answer<T> = T | null | ((url: URL) => T | null);

/** The routes a scenario may answer itself; every route it does not name is the replay's. */
export interface Answers {
  readonly experiments?: Answer<ExperimentsView>;
  readonly experiment?: Answer<ExperimentView>;
  readonly cases?: Answer<CasesPage>;
  readonly caseDetail?: Answer<CaseDetail>;
  readonly caseTrace?: Answer<CaseTrace>;
  readonly sessionTrace?: Answer<SessionTrace>;
  readonly call?: Answer<Call>;
  readonly agent?: Answer<AgentDetail>;
  readonly tools?: Answer<ToolsView>;
  readonly verification?: Answer<VerificationChange>;
  readonly run?: Answer<RunInfo>;
  readonly requests?: Answer<RequestsView>;
}

/** A changed list of cases as control would page it: filtered by outcome, run and agent. */
export function casesAnswer(all: CasesPage): (url: URL) => CasesPage {
  return (url) => {
    const filter = url.searchParams.get("filter") ?? "all";
    const run = url.searchParams.get("run");
    const agent = url.searchParams.get("agent");
    const cases = all.cases.filter(
      (row) =>
        (filter === "all" || row.outcome === filter) &&
        (run === null || row.run === run) &&
        (agent === null || row.steps.some((step) => step.agent === agent)),
    );
    return { ...all, cases };
  };
}

/** The address of a case on Cases or on the trace: its run and its key, encoded (a key holds
 * `#`). */
export function caseAddress(page: "/cases" | "/trace", row: { run: string; case: string }): string {
  return `${page}?run=${encodeURIComponent(row.run)}&case=${encodeURIComponent(row.case)}`;
}

function pick(answers: Answers, path: string): Answer<unknown> | undefined {
  if (path === "/api/experiments") return answers.experiments;
  if (/^\/api\/experiments\/[^/]+\/verification$/.test(path)) return answers.verification;
  if (/^\/api\/experiments\/[^/]+$/.test(path)) return answers.experiment;
  if (path === "/api/cases") return answers.cases;
  if (/^\/api\/cases\/[^/]+\/trace$/.test(path)) return answers.caseTrace;
  if (/^\/api\/cases\/[^/]+$/.test(path)) return answers.caseDetail;
  if (/^\/api\/episodes\/[^/]+\/trace\/[^/]+$/.test(path)) return answers.call;
  if (/^\/api\/episodes\/[^/]+\/trace$/.test(path)) return answers.sessionTrace;
  if (/^\/api\/agents\/[^/]+$/.test(path)) return answers.agent;
  if (path === "/api/tools") return answers.tools;
  if (path === "/api/run") return answers.run;
  if (path === "/api/requests") return answers.requests;
  return undefined;
}

export interface Served {
  /** Every request the page sent, in order. */
  readonly requests: Request[];
  /** The addresses asked of `/api`, path and query. */
  readonly asked: () => string[];
}

/** Keeps what `page` asks of the replay, and answers the routes `answers` names in its place. */
export async function serve(page: Page, answers: Answers = {}): Promise<Served> {
  const requests: Request[] = [];
  page.on("request", (request) => requests.push(request));
  await page.route("**/api/**", async (route: Route) => {
    const url = new URL(route.request().url());
    const found = pick(answers, url.pathname);
    if (found === undefined || route.request().method() !== "GET") return route.fallback();
    const body = typeof found === "function" ? found(url) : found;
    if (body === null) return route.fulfill({ status: 404, json: { detail: "there is none" } });
    return route.fulfill({ status: 200, json: body });
  });
  return {
    requests,
    asked: () =>
      requests
        .map((request) => new URL(request.url()))
        .filter((url) => url.pathname.startsWith("/api/"))
        .map((url) => `${url.pathname}${url.search}`),
  };
}

export const WORDS = ["Experiment", "Cases", "Agent", "Decisions", "Map"] as const;
export const PAGES = ["/", "/cases", "/agent", "/decisions", "/trace"] as const;

/** A workbench page once its frame and its own projection are on the page. */
export async function opened(page: Page, path: string): Promise<void> {
  await page.goto(path);
  await page.getByTestId("workbench").waitFor();
  await page.locator(".wb-sheet [data-ready]").first().waitFor();
  await page.evaluate(() => document.fonts.ready);
}

/** A request to a person as control serves it, built from the typed shape: the recorded
 * responses hold none. */
export function requestRow(change: Partial<RequestRow> & Pick<RequestRow, "seq">): RequestRow {
  return {
    agent: "dev",
    department: "airline",
    answerers: ["human"],
    at: "2026-11-19T14:02:00Z",
    layer: null,
    loop: "in",
    note: "",
    purpose: "decision",
    reason: "handoff",
    route: "review_desk",
    state: "open",
    subject: { id: "case-1", kind: "case" },
    ...change,
  };
}
