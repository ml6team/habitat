// Design note 147 §2 and §7: a row of outcome marks. One mark per step, grouped by case (note
// 150 §1: a case is a journey played once and has a step per department). A row with a tally
// and no cases is a measurement shown as counts only: it lists no case and links to none
// (B147.4). Pure.
import type { components } from "../api/schema";
import type { CaseKey } from "./address";
import { type Marked, marked } from "./words";

type Schemas = components["schemas"];
export type Marks = Schemas["Marks"];

export interface MarkGroup {
  readonly key: CaseKey;
  readonly outcome: Marked;
  readonly steps: readonly Marked[];
}

export interface MarkRow {
  readonly label: string;
  readonly groups: readonly MarkGroup[];
  /** Steps that ended right. A step not verified is never among them (B147.7). */
  readonly right: number;
  readonly of: number;
  /** "12 right", as the map's board says it. */
  readonly counts: string;
  /** Counts only: no case is listed and none is linked. */
  readonly countsOnly: boolean;
  /** Design note 154 §2 (B154.3): the steps right of each play when the run was played more
   * than once ("3 to 5 over 3 plays"), and their median; null and the count for one play. */
  readonly range: string | null;
  readonly median: number;
}

/** B154.3: the median of a run's plays (the middle one; the lower middle of an even count). */
export function medianOf(plays: readonly number[]): number {
  const sorted = [...plays].sort((a, b) => a - b);
  return sorted[Math.floor((sorted.length - 1) / 2)] ?? 0;
}

/** B154.3: "3 to 5 over 3 plays"; null for one play. */
export function rangeOf(plays: readonly number[]): string | null {
  if (plays.length < 2) return null;
  const low = Math.min(...plays);
  const high = Math.max(...plays);
  const span = low === high ? `${low}` : `${low} to ${high}`;
  return `${span} over ${plays.length} plays`;
}

export function markRow(label: string, marks: Marks): MarkRow {
  const groups = marks.cases.map((c) => ({
    key: { run: c.run, case: c.case },
    outcome: marked(c.outcome),
    // A case recorded with no step of its own is one mark: its outcome.
    steps: (c.steps.length > 0 ? c.steps : [c.outcome]).map(marked),
  }));
  const steps = groups.flatMap((g) => g.steps);
  const countsOnly = groups.length === 0;
  const right = countsOnly ? marks.tally.right : steps.filter((s) => s.outcome === "right").length;
  const of = countsOnly ? marks.tally.of : steps.length;
  const plays = marks.plays ?? [];
  const range = rangeOf(plays);
  const counts = countsOnly ? `${right} of ${of} right` : `${right} right`;
  return {
    label,
    groups,
    right,
    of,
    counts: range ? `${counts} · ${range}` : counts,
    countsOnly,
    range,
    median: plays.length > 1 ? medianOf(plays) : right,
  };
}
