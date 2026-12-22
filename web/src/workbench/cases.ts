// Design note 147 §3 (B147.7, B147.12 to B147.14): Cases, from control's `CasesPage` and
// `CaseDetail` (note 150 §6). The list with its four filters; the picked case's header, its
// path, what the agent did at the step that decided the outcome, why, and the other way.
// Pure.
import type { components } from "../api/schema";
import { type ActionWords, actionWords } from "./action";
import {
  type CaseFilter,
  type CaseKey,
  caseHref,
  casesHref,
  FILTERS,
  type ListScope,
  mapHref,
  traceHref,
} from "./address";
import { capital, type Marked, marked, type Names, playedWords } from "./words";

type Schemas = components["schemas"];
export type CasesPage = Schemas["CasesPage"];
export type CaseListRow = Schemas["CaseListRow"];
export type CaseDetail = Schemas["CaseDetail"];
export type ActionLine = Schemas["ActionLine"];

export interface FilterChip {
  readonly filter: CaseFilter;
  /** "Wrong 14". */
  readonly word: string;
  readonly count: number;
  readonly href: string;
  readonly current: boolean;
}

export interface CaseItem {
  readonly key: CaseKey;
  /** "Case 31". */
  readonly number: string;
  readonly title: string;
  readonly outcome: Marked;
  /** One line of why, or how it ended when nothing is to explain. */
  readonly why: string;
  readonly href: string;
  readonly picked: boolean;
}

export interface CaseList {
  readonly filters: readonly FilterChip[];
  readonly items: readonly CaseItem[];
  /** The case shown: the address's, else the newest wrong one, else the newest. */
  readonly picked: CaseKey | null;
  readonly empty: string | null;
}

const FILTER_WORDS: Readonly<Record<CaseFilter, string>> = {
  all: "All",
  wrong: "Wrong",
  not_verified: "Not verified",
  to_person: "To a person",
};

function sameCase(a: CaseKey, b: CaseKey): boolean {
  return a.case === b.case && (a.run === null || b.run === null || a.run === b.run);
}

/** With no case picked, the newest wrong case; with none wrong, the newest. The rows are
 * newest first as control serves them. */
export function defaultCase(rows: readonly CaseListRow[]): CaseKey | null {
  const found = rows.find((row) => row.outcome === "wrong") ?? rows[0];
  return found ? { run: found.run, case: found.case } : null;
}

export function caseNumber(row: Pick<CaseListRow, "number">, names: Names): string {
  return `${capital(names.vocabulary.case)} ${row.number}`;
}

export function caseListOf(
  page: Pick<CasesPage, "counts">,
  rows: readonly CaseListRow[],
  where: {
    readonly experiment: string | null;
    readonly list: ListScope;
    readonly picked: CaseKey | null;
  },
  names: Names,
): CaseList {
  const current = where.list.filter ?? "all";
  const picked = where.picked ?? defaultCase(rows);
  const filters = FILTERS.map((filter) => ({
    filter,
    word: `${FILTER_WORDS[filter]} ${page.counts[filter]}`,
    count: page.counts[filter],
    href: casesHref({ ...where.list, filter }, where.experiment),
    current: filter === current,
  }));
  const items = rows.map((row) => {
    const key = { run: row.run, case: row.case };
    const outcome = marked(row.outcome);
    return {
      key,
      number: caseNumber(row, names),
      title: row.title,
      outcome,
      why: row.why.trim() === "" ? `ended ${outcome.short}` : row.why,
      href: caseHref(key, where.experiment, where.list),
      picked: picked !== null && sameCase(key, picked),
    };
  });
  return {
    filters,
    items,
    picked,
    empty:
      rows.length > 0
        ? null
        : current === "all"
          ? `No ${names.vocabulary.case} has finished yet.`
          : `No ${names.vocabulary.case} here ended ${marked(current).short}.`,
  };
}

// --- The picked case ---------------------------------------------------------------------

export interface PathStep {
  readonly step: number;
  /** The agent's id, for its figure; none for a person. */
  readonly agent: string | null;
  readonly person: boolean;
  readonly who: string;
  readonly department: string;
  readonly did: string;
  /** None for a step that has not ended. */
  readonly outcome: Marked | null;
  /** The step that decided a wrong outcome: marked in rust. */
  readonly decided: boolean;
  /** Its part of the trace; none for a person's step, which has none. */
  readonly traceHref: string | null;
}

export type SaidLine =
  | { readonly kind: "received" | "sent"; readonly label: string; readonly text: string }
  | { readonly kind: "action"; readonly words: ActionWords };

export interface CaseView {
  readonly key: CaseKey;
  /** The page's one sentence: what happened in this case. */
  readonly headline: string;
  /** "Case 31" and its title. */
  readonly number: string;
  readonly title: string;
  /** "Learning loop 3, the new way", when it was played in one. */
  readonly played: string | null;
  readonly outcome: Marked;
  readonly traceHref: string;
  readonly mapHref: string;
  readonly path: readonly PathStep[];
  /** "What Noor did", at the step that decided the outcome. */
  readonly did: {
    readonly heading: string;
    readonly lines: readonly SaidLine[];
    readonly traceWords: string;
    readonly traceHref: string;
  } | null;
  readonly why: { readonly heading: string; readonly text: string } | null;
  /** The same case played the other way: its actions at the same step, and its outcome. */
  readonly otherWay: {
    readonly heading: string;
    readonly lines: readonly SaidLine[];
    readonly outcome: Marked;
    readonly href: string;
  } | null;
}

export function saidLines(lines: readonly ActionLine[], names: Names): readonly SaidLine[] {
  const source = names.vocabulary.source;
  return lines.map((line) =>
    line.kind === "action"
      ? { kind: "action", words: actionWords(line) }
      : {
          kind: line.kind,
          label: line.kind === "received" ? `From the ${source}` : `To the ${source}`,
          text: line.text,
        },
  );
}

const WHY_HEADING: Readonly<Record<Marked["outcome"], string>> = {
  right: "Why it is right",
  wrong: "Why it is wrong",
  not_verified: "Why it is not verified",
  to_person: "Why it went to a person",
};

const OTHER_WAY: Readonly<Record<Schemas["OtherWay"]["played_as"], string>> = {
  old: "The old way, same case",
  new: "The new way, same case",
  baseline: "At the baseline condition, same case",
  fresh: "The other way, same case",
};

function sentence(text: string): string {
  const trimmed = text.trim();
  if (trimmed === "") return "";
  const ended = /[.!?]$/.test(trimmed) ? trimmed : `${trimmed}.`;
  return capital(ended);
}

export function caseDetailOf(
  detail: CaseDetail,
  names: Names,
  experiment: string | null = null,
): CaseView {
  const { row } = detail;
  const key = { run: row.run, case: row.case };
  const path = [...detail.steps]
    .sort((a, b) => a.step - b.step)
    .map((step): PathStep => {
      const who = step.person ? capital(names.person) : names.agent(step.agent);
      return {
        step: step.step,
        agent: step.person ? null : (step.agent ?? null),
        person: step.person,
        who,
        department: names.department(step.department),
        did: step.did,
        outcome: step.outcome ? marked(step.outcome) : null,
        decided: step.decided,
        traceHref: step.person ? null : traceHref(key, step.step, experiment),
      };
    });
  const decided = detail.decided ?? null;
  const at = decided ? path.find((step) => step.step === decided.step) : undefined;
  const why = decided ? sentence(decided.why) : "";
  const other = detail.other_way ?? null;
  const number = caseNumber(row, names);
  const failed = path.find((step) => step.decided);
  const headline =
    row.outcome === "right"
      ? `${number} ended right.`
      : row.outcome === "not_verified"
        ? `${number} was not verified.`
        : row.outcome === "to_person"
          ? `${number} was handed to ${names.person}.`
          : failed
            ? `${number} went wrong at ${failed.person ? names.person : failed.who}'s step.`
            : `${number} ended wrong.`;
  return {
    key,
    headline,
    number,
    title: row.title,
    played: playedWords(row.loop, row.played_as),
    outcome: marked(row.outcome),
    traceHref: traceHref(key, null, experiment),
    mapHref: mapHref({ case: row.case }),
    path,
    did:
      decided && at
        ? {
            heading: `What ${at.who} did`,
            lines: saidLines(decided.lines, names),
            traceWords: `${at.who}'s part of the trace`,
            traceHref: at.traceHref ?? traceHref(key, null, experiment),
          }
        : null,
    why: why === "" ? null : { heading: WHY_HEADING[row.outcome], text: why },
    otherWay: other
      ? {
          heading: OTHER_WAY[other.played_as],
          lines: saidLines(other.lines, names),
          outcome: marked(other.outcome),
          href: caseHref({ run: other.run, case: other.case }, experiment),
        }
      : null,
  };
}
