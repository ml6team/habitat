// Design note 147 §7: the words and marks every workbench page shares. The four outcomes and
// their marks are the map's (`OUTCOME`); a person is the environment's word for the role; names
// of agents and departments come from the environment and the projections. Pure.
import type { components } from "../api/schema";
import { type CaseOutcome, OUTCOME, type OutcomeMark, type Vocabulary } from "../floor/contract";
import type { MapEnvironment } from "../map/environment";

type Schemas = components["schemas"];
export type Outcome = Schemas["CaseListRow"]["outcome"];
export type Tally = Schemas["Tally"];
export type What = Schemas["LoopChange"]["what"];

/** A projection's outcome as the map's (note 150 §6: "the map's four"). */
export const MAP_OUTCOME: Readonly<Record<Outcome, CaseOutcome>> = {
  right: "verified_right",
  wrong: "verified_wrong",
  not_verified: "not_verified",
  to_person: "handed_to_person",
};

export interface Marked {
  readonly outcome: Outcome;
  /** Shape and word, never colour alone. */
  readonly mark: OutcomeMark;
  readonly word: string;
  /** The word a list or a header says beside the mark. */
  readonly short: string;
}

const SHORT: Readonly<Record<Outcome, string>> = {
  right: "right",
  wrong: "wrong",
  not_verified: "not verified",
  to_person: "to a person",
};

export function marked(outcome: Outcome): Marked {
  const found = OUTCOME[MAP_OUTCOME[outcome]];
  return { outcome, mark: found.mark, word: found.word, short: SHORT[outcome] };
}

export function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function lower(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1);
}

/** "1 case", "3 cases": the noun as given for one, its plural otherwise. */
export function counted(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** The names a page says: agents by id, departments by id, and the person as a role. */
export interface Names {
  readonly agent: (id: string | null | undefined) => string;
  readonly department: (id: string | null | undefined) => string;
  /** "the controller": the environment's word for the role, inside a sentence. */
  readonly person: string;
  readonly vocabulary: Vocabulary;
}

/** Names from the environment and from what the projections name. An agent nobody names reads
 * as its id with a capital, as on the map. */
export function namesFor(
  environment: MapEnvironment,
  vocabulary: Vocabulary,
  agents: ReadonlyMap<string, string> = new Map(),
): Names {
  return {
    agent: (id) => (id ? (agents.get(id) ?? capital(id)) : ""),
    department: (id) =>
      id ? (environment.departments.find((d) => d.id === id)?.name ?? capital(id)) : "",
    person: `the ${environment.people[0]?.role ?? vocabulary.person}`,
    vocabulary,
  };
}

/** What a change changes, in words: a layer never reads as its id (B147.2). */
export function whatWords(what: What, agent: string): string {
  switch (what) {
    case "model":
      return `${agent}'s model`;
    case "instructions":
      return `${agent}'s instructions`;
    case "playbook":
      return `${agent}'s playbook`;
    case "tools":
      return `${agent}'s tools`;
    case "process":
      return "the process";
  }
}

/** "Learning loop 3" (note 147 §7): a row of Experiment is a learning loop. */
export function loopName(loop: number): string {
  return `Learning loop ${loop}`;
}

/** How a case was played, in the map's words for the two arms. */
export function playedWords(
  loop: number | null | undefined,
  playedAs: "baseline" | "old" | "new" | "fresh" | null | undefined,
): string | null {
  if (playedAs === "baseline") return "Baseline condition";
  if (playedAs === "fresh") return "Proof run, fresh";
  const way = playedAs === "old" ? "the old way" : playedAs === "new" ? "the new way" : null;
  if (loop == null) return way ? capital(way) : null;
  return way ? `${loopName(loop)}, ${way}` : loopName(loop);
}

/** A tally in words: steps, with the cases beside them when a case has more than one step
 * (note 150 §1: a case is a journey played once and has a step per department). */
export function tallyWords(tally: Tally, vocabulary: Vocabulary): string {
  if (tally.of === tally.cases)
    return `${tally.right} of ${counted(tally.of, vocabulary.case, vocabulary.cases)}`;
  return `${tally.right} of ${counted(tally.of, "step", "steps")} in ${counted(
    tally.cases,
    vocabulary.case,
    vocabulary.cases,
  )}`;
}

/** Seconds as a person reads them: "42 s", "3 min 20 s", "1 h 4 min". */
export function durationWords(seconds: number | null | undefined): string | null {
  if (seconds == null || !Number.isFinite(seconds)) return null;
  if (seconds < 10) return `${seconds.toFixed(1)} s`;
  const whole = Math.round(seconds);
  if (whole < 60) return `${whole} s`;
  const minutes = Math.floor(whole / 60);
  if (minutes < 60) return `${minutes} min ${whole % 60} s`;
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

/** A count with thin grouping: "85,382". */
export function grouped(count: number): string {
  return count.toLocaleString("en-GB");
}
