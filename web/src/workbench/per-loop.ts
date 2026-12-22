// Design note 153 §2 and §5: what Cases and Decisions show for the loop selected, from the
// experiment's projection (note 150 §6). No loop: each run of the processes as a row of marks,
// and each loop's decision. A loop: before and after, the cases it fixed and broke paired by
// journey, the screen's evidence, and each step's gate. Pure.
import type { components } from "../api/schema";
import { type LoopView, loopOf } from "./experiment";
import { cardFirstLines, cardHref } from "./loop-card";
import { isFinal, type LoopPick, loopLabel } from "./loops";
import { type MarkRow, markRow } from "./marks";
import { capital, type Names, tallyWords } from "./words";

type Schemas = components["schemas"];
type ExperimentView = Schemas["ExperimentView"];
type LoopRow = Schemas["LoopRow"];
type Marks = Schemas["Marks"];

/** The loop row a selection names; none for All loops and the baseline condition. */
export function rowOf(view: ExperimentView | null, pick: LoopPick): LoopRow | null {
  if (view === null || typeof pick !== "number") return null;
  return view.loops.find((row) => row.loop === pick) ?? null;
}

/** The run whose cases a selection's list holds; none for All loops. */
export function runOf(view: ExperimentView | null, pick: LoopPick): string | null {
  if (view === null || pick === null) return null;
  if (pick === "baseline") return view.baseline?.run ?? null;
  return rowOf(view, pick)?.run ?? null;
}

export interface PointCounts {
  readonly right: number;
  readonly wrong: number;
  readonly notVerified: number;
  readonly toPerson: number;
}

export interface Point {
  readonly label: string;
  readonly row: MarkRow;
  readonly counts: PointCounts;
}

function countsOf(marks: Marks): PointCounts {
  const steps = marks.cases.flatMap((c) => (c.steps.length > 0 ? c.steps : [c.outcome]));
  return {
    right: steps.filter((s) => s === "right").length,
    wrong: steps.filter((s) => s === "wrong").length,
    notVerified: steps.filter((s) => s === "not_verified").length,
    toPerson: steps.filter((s) => s === "to_person").length,
  };
}

/** Each run of the processes, in order (B153.9): the baseline condition, after each loop that
 * adopted a change (the processes played again), and the final checkpoint. */
export function pointsOf(view: ExperimentView, names: Names): readonly Point[] {
  const points: Point[] = [];
  if (view.baseline) {
    const label = "The baseline condition";
    points.push({
      label,
      row: markRow(label, view.baseline.marks),
      counts: countsOf(view.baseline.marks),
    });
  }
  for (const row of [...view.loops].sort((a, b) => a.loop - b.loop)) {
    const final = isFinal(row);
    const marks = final ? (row.as_found ?? row.new_way) : row.new_way;
    if (!marks) continue;
    const label = final
      ? "The final checkpoint, other cases"
      : `After ${loopLabel(row, names).replace("Learning loop", "learning loop")}`;
    points.push({ label, row: markRow(label, marks), counts: countsOf(marks) });
  }
  return points;
}

/** A case's journey: its key without the number its run gave it, so a loop's two ways pair. */
export function journeyOf(caseKey: string): string {
  const at = caseKey.lastIndexOf("#");
  return at < 0 ? caseKey : caseKey.slice(0, at);
}

/** A journey in words: "The refund request" from "refund_request~j1a2b3c4". */
function journeyWords(caseKey: string): string {
  const process = journeyOf(caseKey).split("~")[0] ?? caseKey;
  return capital(`the ${process.replaceAll("_", " ")}`);
}

export interface Paired {
  readonly fixed: readonly string[];
  readonly broke: readonly string[];
}

/** The cases a loop fixed (wrong before, right after) and broke (the other way round), paired
 * by journey (B153.10); a journey on one side only is left out. */
export function pairedOf(before: Marks, after: Marks): Paired {
  const was = new Map(before.cases.map((c) => [journeyOf(c.case), c.outcome]));
  const fixed: string[] = [];
  const broke: string[] = [];
  for (const c of after.cases) {
    const old = was.get(journeyOf(c.case));
    if (old === undefined) continue;
    if (old !== "right" && c.outcome === "right") fixed.push(journeyWords(c.case));
    if (old === "right" && c.outcome !== "right") broke.push(journeyWords(c.case));
  }
  return { fixed, broke };
}

export interface CasesHome {
  readonly headline: string;
  /** The screen's measurement that decided, in a sentence; none when none decided. */
  readonly evidence: string | null;
  readonly rows: readonly MarkRow[];
  readonly rowsNote: string | null;
  readonly paired: Paired | null;
}

function direction(after: number, before: number): string {
  return after > before
    ? `up from ${before}`
    : after < before
      ? `down from ${before}`
      : `the same as before`;
}

/** Cases' home for a selected loop (note 153 §2); none for All loops. */
export function casesHomeOf(view: ExperimentView, pick: LoopPick, names: Names): CasesHome | null {
  const { vocabulary } = names;
  if (pick === null) return null;
  if (pick === "baseline") {
    const marks = view.baseline?.marks;
    if (!marks) return null;
    return {
      headline: `The baseline condition: ${tallyWords(marks.tally, vocabulary)} right.`,
      evidence: null,
      rows: [markRow("The baseline condition", marks)],
      rowsNote: null,
      paired: null,
    };
  }
  const row = rowOf(view, pick);
  if (row === null) return null;
  const label = loopLabel(row, names);
  if (isFinal(row)) {
    const marks = row.as_found ?? row.new_way;
    return {
      headline: marks
        ? `${label}: ${tallyWords(marks.tally, vocabulary)} right, on other ${vocabulary.cases}.`
        : `${label}.`,
      evidence: null,
      rows: marks ? [markRow(label, marks)] : [],
      rowsNote: null,
      paired: null,
    };
  }
  const loop: LoopView = loopOf(row, names, view.experiment);
  const adopted = row.verdict === "adopted";
  const count =
    row.old_way && row.new_way
      ? ` ${tallyWords(row.new_way.tally, vocabulary)} right after it, ${direction(
          row.new_way.tally.right,
          row.old_way.tally.right,
        )}.`
      : "";
  return {
    headline: `${label}. ${
      adopted ? `Adopted: ${loop.changes.join("; ")}` : (loop.changes[0] ?? "")
    }${adopted && !loop.changes.at(-1)?.endsWith(".") ? "." : ""}${count}`,
    evidence: loop.verdict.reason,
    rows: loop.rows,
    rowsNote: loop.rowsNote,
    paired: row.old_way && row.new_way ? pairedOf(row.old_way, row.new_way) : null,
  };
}

export interface GateRow {
  readonly sentence: string;
  readonly adopted: boolean;
}

export interface LoopDecision {
  readonly loop: number;
  readonly label: string;
  readonly chip: string;
  readonly adopted: boolean;
  readonly changes: readonly string[];
  readonly reason: string | null;
  readonly gates: readonly GateRow[];
  /** The loop card's first lines and where it is open (note 168, B168.21); none for a loop
   * with no card. */
  readonly card: { readonly lines: readonly string[]; readonly href: string } | null;
}

/** Each learning loop's decision, newest first (B153.15); the final checkpoint decides
 * nothing and is left out. */
export function loopDecisionsOf(view: ExperimentView, names: Names): readonly LoopDecision[] {
  return [...view.loops]
    .filter((row) => !isFinal(row))
    .sort((a, b) => b.loop - a.loop)
    .map((row) => {
      const loop = loopOf(row, names, view.experiment);
      return {
        loop: row.loop,
        label: loopLabel(row, names),
        chip: loop.verdict.chip,
        adopted: row.verdict === "adopted",
        changes: loop.changes,
        reason: loop.verdict.reason,
        gates: row.changes.map((c) => ({ sentence: c.sentence, adopted: c.outcome === "adopted" })),
        card: row.card
          ? { lines: cardFirstLines(row.card), href: cardHref(view.experiment, row.loop) }
          : null,
      };
    });
}
