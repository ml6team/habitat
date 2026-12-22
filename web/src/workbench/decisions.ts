// Design note 147 §6 (B147.19 to B147.21): Decisions, from the requests control serves as the
// map reads them (`/api/requests`) and the experiment's verification change (note 150 §6).
// What waits, as one card per open request; what was decided before; where a person is
// needed. A person is a role, never a name. Pure.
import type { components } from "../api/schema";
import type { RequestRow, RequestsView } from "../domain/types";
import { article } from "../floor/agent-now";
import { RECOMMENDATION_WORDS, type Recommendation } from "../floor/contract";
import { type MapAnswer, mapAnswer } from "../replay/requests";
import { caseHref, casesHref } from "./address";
import { type MarkRow, markRow } from "./marks";
import { capital, type Names, type What, whatWords } from "./words";

type Schemas = components["schemas"];
export type VerificationChange = Schemas["VerificationChange"];
type ExperimentView = Schemas["ExperimentView"];

export type CardKind = "case" | "change" | "listed";

export interface DecisionCard {
  readonly seq: number;
  readonly kind: CardKind;
  /** Whose figure the card shows; none when no agent asks. */
  readonly agent: string | null;
  /** The question in a sentence. */
  readonly question: string;
  /** Who asks and since when. */
  readonly who: string;
  /** The reason in a sentence. */
  readonly reason: string;
  /** A change to adopt: the old way and the new way over the same cases, when the experiment
   * holds them. */
  readonly rows: readonly MarkRow[];
  /** The words on its two actions; none when it cannot be answered here. */
  readonly labels: readonly [string, string] | null;
  readonly link: { readonly words: string; readonly href: string } | null;
}

export interface DecidedRow {
  readonly seq: number;
  readonly when: string;
  readonly what: string;
  /** A role, never a name. */
  readonly who: string;
  readonly decision: string;
}

export interface DecisionsView {
  /** "Two things wait for the controller." */
  readonly headline: string;
  /** Why nothing can be answered here, when that is so. */
  readonly note: string | null;
  readonly cards: readonly DecisionCard[];
  readonly decided: readonly DecidedRow[];
  /** The run answers are posted for; none when this control takes none. */
  readonly run: string | null;
}

const COUNT_WORDS = [
  "Nothing",
  "One thing",
  "Two things",
  "Three things",
  "Four things",
  "Five things",
  "Six things",
  "Seven things",
  "Eight things",
  "Nine things",
  "Ten things",
  "Eleven things",
  "Twelve things",
];

export function headlineOf(count: number, names: Names): string {
  const things = COUNT_WORDS[count] ?? `${count} things`;
  return `${things} ${count <= 1 ? "waits" : "wait"} for ${names.person}.`;
}

const WHAT_OF_LAYER: Readonly<Record<string, What>> = {
  model: "model",
  context: "instructions",
  harness: "tools",
  environment: "process",
};

const CHANGE_REASONS = new Set(["supervised_gate", "guard_hold", "promotion_review"]);
const LISTED_REASONS = new Set(["plugin_approval", "alarm"]);

function kindOf(row: RequestRow): CardKind {
  if (LISTED_REASONS.has(row.reason)) return "listed";
  return CHANGE_REASONS.has(row.reason) ? "change" : "case";
}

/** What is changed, in words; "a change" when the request names no layer the page words. */
function changed(row: RequestRow, names: Names): string {
  const what = row.layer ? WHAT_OF_LAYER[row.layer] : undefined;
  const agent = names.agent(row.agent);
  if (what) return `the change to ${whatWords(what, agent)}`;
  return agent ? `${agent}'s change` : "the change";
}

/** The sentence the log itself writes on a hand-off ("<agent> handed task <task> in
 * <department> to a person"): ids, not a question a person wrote. */
const LOGGED_HANDOFF = /^\S+ handed task \S+(?: in \S+)? to a person$/;

function questionOf(row: RequestRow, names: Names): string {
  const written = row.note.trim();
  // The log's own sentence is said in the page's words; it names ids (B147.2).
  const note = row.reason === "handoff" && LOGGED_HANDOFF.test(written) ? "" : written;
  if (note !== "") return note;
  const agent = names.agent(row.agent);
  const noun = names.vocabulary.case;
  switch (row.reason) {
    case "handoff":
      return agent
        ? `${agent} hands ${article(noun)} to ${names.person}`
        : `${capital(article(noun))} handed to ${names.person}`;
    case "autonomy_sample":
      return agent ? `Check ${article(noun)} ${agent} handled` : `Check ${article(noun)}`;
    case "promotion_review":
      return `Keep ${changed(row, names)}?`;
    case "plugin_approval":
      return "A plugin waits for approval";
    case "alarm":
      return "An alarm was raised";
    default:
      return `Adopt ${changed(row, names)}?`;
  }
}

function reasonOf(row: RequestRow, names: Names): string {
  const agent = names.agent(row.agent) || "An agent";
  const noun = names.vocabulary.case;
  switch (row.reason) {
    case "handoff":
      return `${agent} handed this ${noun} to ${names.person}.`;
    case "autonomy_sample":
      return `A sample of ${agent}'s work for ${names.person} to check.`;
    case "guard_hold":
      return `The change is held until ${names.person} decides.`;
    case "supervised_gate":
      return `${capital(names.person)} decides whether the change is adopted.`;
    case "promotion_review":
      return `The change is adopted already; ${names.person} reviews it.`;
    case "plugin_approval":
      return "A plugin's approval is answered on the command line, not here.";
    default:
      return "An alarm is acknowledged on the command line, not here.";
  }
}

/** When, as a person reads it: the day and the time. `zone` fixes the time zone for a test;
 * without it the viewer's own. */
export function whenWords(at: string | null | undefined, zone?: string): string {
  if (!at) return "";
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    ...(zone ? { timeZone: zone } : {}),
  }).format(date);
}

/** The words on a card's two actions (note 147 §6): a change is adopted or refused, a case
 * approved or refused. The answer sent is the map's (`mapAnswer`). */
function labelsOf(row: RequestRow): readonly [string, string] | null {
  if (mapAnswer(row.reason, true) === null) return null;
  return kindOf(row) === "change" ? ["Adopt", "Refuse"] : ["Approve", "Refuse"];
}

/** The answer a card's action sends: the map's, by the request's reason. */
export function answerOf(row: Pick<RequestRow, "reason">, approve: boolean): MapAnswer | null {
  return mapAnswer(row.reason, approve);
}

function changeRows(row: RequestRow, experiment: ExperimentView | null): readonly MarkRow[] {
  // The loop whose change waits: the newest one, when it is this agent's and holds both ways.
  const newest = [...(experiment?.loops ?? [])].sort((a, b) => b.loop - a.loop)[0];
  if (!newest || newest.agent !== row.agent || !newest.old_way || !newest.new_way) return [];
  return [markRow("The old way", newest.old_way), markRow("The new way", newest.new_way)];
}

function decisionWords(row: RequestRow): string {
  if (row.state === "withdrawn") return "Withdrawn, not answered";
  const change = kindOf(row) === "change";
  switch (row.answer) {
    case "approve":
      return change ? "Adopted" : "Approved";
    case "decline":
      return "Refused";
    case "review":
      return row.verdict === "ok"
        ? "Approved"
        : row.verdict === "rework"
          ? "Refused: sent back"
          : row.verdict === "grade_wrong"
            ? "The grade was called wrong"
            : "Reviewed";
    case "keep":
      return "Kept";
    case "roll_back":
      return "Rolled back";
    case "acknowledge":
      return "Acknowledged";
    case "approve_plugin":
      return "Approved";
    default:
      return row.answer ? capital(row.answer.replaceAll("_", " ")) : "Answered";
  }
}

function whoAnswered(row: RequestRow, names: Names): string {
  if (row.state === "withdrawn") return "Nobody";
  // The record may hold who answered by name; the page says the role (18 Nov 2026).
  const role = names.person.replace(/^the /, "");
  return row.answered_by === "simulated_person" ? `A simulated ${role}` : capital(names.person);
}

export interface DecisionsContext {
  /** Whether control is live; a replay offers no action (B147.1). */
  readonly live: boolean;
  readonly experiment: ExperimentView | null;
  readonly experimentId: string | null;
  readonly zone?: string;
}

export function decisionsOf(
  view: RequestsView | null,
  context: DecisionsContext,
  names: Names,
): DecisionsView {
  const requests = view?.requests ?? [];
  const canAnswer = context.live && view?.enabled === true && view.run !== null;
  const run = view?.run ?? null;
  const open = requests.filter((row) => row.state === "open").sort((a, b) => a.seq - b.seq);
  const cards = open.map((row): DecisionCard => {
    const kind = kindOf(row);
    const agent = names.agent(row.agent);
    const since = whenWords(row.at, context.zone);
    const asker = [agent, names.department(row.department)]
      .filter((part) => part !== "")
      .join(", ");
    return {
      seq: row.seq,
      kind,
      agent: row.agent,
      question: questionOf(row, names),
      who: [asker, since ? `waiting since ${since}` : ""].filter((part) => part !== "").join(" · "),
      reason: reasonOf(row, names),
      rows: kind === "change" ? changeRows(row, context.experiment) : [],
      labels: canAnswer ? labelsOf(row) : null,
      link:
        kind === "listed"
          ? null
          : row.subject.kind === "case"
            ? {
                words: `Open the ${names.vocabulary.case}`,
                href: caseHref({ run, case: row.subject.id }, context.experimentId),
              }
            : row.agent
              ? {
                  words: `See the ${names.vocabulary.cases}`,
                  href: casesHref({ agent: row.agent }, context.experimentId),
                }
              : null,
    };
  });
  const decided = requests
    .filter((row) => row.state !== "open")
    .sort((a, b) => (b.closed_seq ?? b.seq) - (a.closed_seq ?? a.seq))
    .map((row) => ({
      seq: row.seq,
      when: whenWords(row.closed_at ?? row.at, context.zone),
      what: questionOf(row, names),
      who: whoAnswered(row, names),
      decision: decisionWords(row),
    }));
  const answerable = cards.some((card) => card.kind !== "listed");
  return {
    headline: headlineOf(cards.length, names),
    note: !answerable
      ? null
      : !context.live
        ? "This is a replay: nothing can be answered here."
        : canAnswer
          ? null
          : "This control takes no answers: it runs without a decisions token.",
    cards,
    decided,
    run: canAnswer ? run : null,
  };
}

// --- Where a person is needed (note 145 §3, as a table) -----------------------------------

export interface NeededRow {
  /** The kind of step: its title, and its department. */
  readonly kind: string;
  readonly department: string;
  readonly baseline: string;
  readonly now: string;
  readonly changed: boolean;
}

export const NOT_MEASURED = "not measured";

function checkWords(check: string | null | undefined): string {
  if (check == null || check === "") return NOT_MEASURED;
  return RECOMMENDATION_WORDS[check as Recommendation] ?? check.replaceAll("_", " ");
}

/** One row per kind of step: who checked it at the baseline condition and who checks it now;
 * a row whose check changed is marked. None without a verification map. */
export function neededOf(change: VerificationChange | null, names: Names): readonly NeededRow[] {
  return (change?.rows ?? []).map((row) => ({
    kind: row.title || row.kind.replaceAll("_", " "),
    department: names.department(row.department),
    baseline: checkWords(row.check_baseline),
    now: checkWords(row.check_now),
    changed: row.changed,
  }));
}
