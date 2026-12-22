// Design note 147 §2 (B147.6, B147.10, B147.11): Experiment, from control's `ExperimentView`
// (note 150 §6). One sentence that says whether it learned, a chart of steps ending right,
// the learning loops newest first with their marks and verdicts, the baseline condition, and
// what changed for people. Pure.
import type { components } from "../api/schema";
import { VERDICT_WORDS } from "../floor/contract";
import { casesHref, mapHref } from "./address";
import { isFinal } from "./loops";
import { type MarkRow, type Marks, markRow, rangeOf } from "./marks";
import {
  capital,
  counted,
  loopName,
  type Names,
  type Tally,
  tallyWords,
  type What,
  whatWords,
} from "./words";

type Schemas = components["schemas"];
export type ExperimentView = Schemas["ExperimentView"];
export type LoopRow = Schemas["LoopRow"];
export type ProofRow = Schemas["ProofRow"];

export interface ChartPoint {
  /** "Baseline", then each learning loop's number. */
  readonly label: string;
  readonly right: number;
  /** A filled dot: the baseline condition, or a loop whose change was adopted. A hollow dot:
   * a loop that adopted nothing. */
  readonly filled: boolean;
}

export interface Chart {
  readonly points: readonly ChartPoint[];
  /** The scale's top: the most steps any point is counted over. */
  readonly of: number;
  /** The chart in words, for a reader who cannot see it. */
  readonly words: string;
}

export type VerdictKind = "adopted" | "no_better" | "not_settled" | "running" | "none";

export interface Verdict {
  readonly kind: VerdictKind;
  /** The chip: "Adopted by the controller", "No better", "Not settled". */
  readonly chip: string;
  /** The measurement that decided it, in a sentence; none when no screen decided. */
  readonly reason: string | null;
  /** Said when the marks in the row and the verdict disagree. */
  readonly disagrees: string | null;
}

export interface LoopView {
  readonly loop: number;
  /** "Learning loop 3". */
  readonly name: string;
  /** Each adopted change in one sentence; "Nothing adopted." when there is none. */
  readonly changes: readonly string[];
  /** What was changed and for whom: "Changed: Noor's model · Noor, Finance". */
  readonly changed: string;
  /** What else the loop tried and did not adopt, in words; none when it tried nothing else. */
  readonly tried: string | null;
  readonly rows: readonly MarkRow[];
  /** Which cases the rows hold: "the same cases, played again". */
  readonly rowsNote: string | null;
  readonly verdict: Verdict;
  readonly casesHref: string;
  readonly mapHref: string;
}

export interface ProofView {
  readonly name: string;
  readonly changed: string;
  readonly rows: readonly MarkRow[];
  readonly rowsNote: string | null;
  readonly verdict: Verdict;
  readonly casesHref: string;
  readonly mapHref: string;
}

export interface BaselineView {
  readonly name: string;
  readonly sentence: string;
  readonly detail: string;
  readonly row: MarkRow;
  readonly casesHref: string;
  /** Design note 154 §7 (B154.13): the version the loops kept after the workspace changed
   * under the experiment; null while nothing changed. */
  readonly kept: string | null;
}

/** Design note 157 §5 (B157.20): one visit over the two checkpoints' plays. */
export interface CheckpointVisitRow {
  readonly visit: string;
  readonly before: string;
  readonly after: string;
  readonly verdict: string;
  readonly word: Schemas["CheckpointVisit"]["verdict"];
}

export interface ExperimentPageView {
  readonly headline: string;
  /** Design note 154 §1 (B154.2): the final checkpoint against the starting one, on other
   * journeys; null when no checkpoint was played. */
  readonly transfer: string | null;
  /** Design note 156 §1 (B156.1): each visit held out of reach, with its reason. */
  readonly outOfReach: readonly string[];
  /** Design note 157 §5 (B157.20): each visit both checkpoints played; empty without both. */
  readonly checkpointVisits: readonly CheckpointVisitRow[];
  /** B157.21: whether learning shows in outcomes at the checkpoints; null without both. */
  readonly learningShows: string | null;
  readonly sub: string | null;
  readonly chart: Chart | null;
  readonly loops: readonly LoopView[];
  readonly proofs: readonly ProofView[];
  readonly baseline: BaselineView | null;
  /** "What changed for people"; absent without two verification maps (B147.11). */
  readonly people: string | null;
}

const IT_LEARNED = "It learned.";

/** B154.2: the evaluation layout's two checkpoints in one sentence: the final one against
 * the starting one, or that transfer was not measured when only the final one was played. */
export function transferOf(view: ExperimentView, names: Names): string | null {
  const { checkpoint_start: start, checkpoint_end: end } = view.headline;
  if (!end) return null;
  const { vocabulary } = names;
  const ends = end.right === 1 ? "ends" : "end";
  const count = tallyWords(end, vocabulary);
  // A spec with a checkpoint every fourth loop has no final one: its latest is named so.
  const which = view.loops.some(isFinal) ? "the final checkpoint" : "the latest checkpoint";
  if (!start)
    return `Transfer to other journeys was not measured: no checkpoint was played before the loops (${which}: ${count} ${ends} right).`;
  const before = start.of === end.of ? `${start.right}` : `${start.right} of ${start.of}`;
  // B157.20: with the final checkpoint played more than once, both are read as ranges.
  const endPlays = view.headline.checkpoint_end_plays ?? [];
  if (endPlays.length >= 2) {
    const startPlays = view.headline.checkpoint_start_plays ?? [start.right];
    const overlap = view.headline.checkpoint_within
      ? "; the ranges overlap, so neither is better"
      : "";
    return `On other journeys, ${ofWords(end, vocabulary)}: ${spanOf(endPlays)} ${ends} right over ${which}'s ${endPlays.length} plays, against ${spanOf(startPlays)} over the starting checkpoint's ${counted(startPlays.length, "play", "plays")}${overlap}.`;
  }
  // B155.8: overlapping checkpoint plays are never read as better or worse.
  if (view.headline.checkpoint_within)
    return `On other journeys, ${which}: ${count} ${ends} right, within the range of the starting checkpoint's plays (${rangeOf(view.headline.checkpoint_start_plays ?? []) ?? before}).`;
  const against =
    end.right > start.right
      ? `up from ${before}`
      : end.right < start.right
        ? `down from ${before}`
        : `the same ${before} as`;
  return `On other journeys, ${which}: ${count} ${ends} right, ${against} at the starting checkpoint.`;
}

function spanOf(plays: readonly number[]): string {
  const low = Math.min(...plays);
  const high = Math.max(...plays);
  return low === high ? `${low}` : `${low} to ${high}`;
}

/** A tally's size without its count: "of 7 steps in 3 journeys". */
function ofWords(tally: Tally, vocabulary: Names["vocabulary"]): string {
  if (tally.of === tally.cases) return `of ${counted(tally.of, vocabulary.case, vocabulary.cases)}`;
  return `of ${counted(tally.of, "step", "steps")} in ${counted(
    tally.cases,
    vocabulary.case,
    vocabulary.cases,
  )}`;
}

/** A p value as the record's words say it: two places, three below 0.01. */
function pWords(p: number): string {
  return p < 0.01 ? `p ${p.toFixed(3)}` : `p ${p.toFixed(2)}`;
}

function rateWords(rate: Schemas["VisitRate"]): string {
  const low = Math.round(rate.low * 100);
  const high = Math.round(rate.high * 100);
  return `${rate.passes} of ${rate.plays} (${low} to ${high}%)`;
}

function visitWords(visit: Schemas["CheckpointVisit"], names: Names): string {
  return `the ${visit.scenario.replaceAll("_", " ")}'s visit to the ${names.department(visit.store)}`;
}

/** B157.20: each visit both checkpoints played: its passes of each checkpoint's plays with a
 * Wilson 95% interval, and its word with the p that decided it. */
export function checkpointVisitsOf(
  view: ExperimentView,
  names: Names,
): readonly CheckpointVisitRow[] {
  return (view.checkpoint_visits ?? []).map((visit) => ({
    visit: visitWords(visit, names),
    before: rateWords(visit.before),
    after: rateWords(visit.after),
    verdict:
      visit.verdict === "fixed"
        ? `fixed, ${pWords(visit.p_higher)}`
        : visit.verdict === "broken"
          ? `broken, ${pWords(visit.p_lower)}`
          : visit.verdict,
    word: visit.verdict,
  }));
}

/** B157.21: learning shows in outcomes only at a visit fixed with none broken; a broken visit
 * is named instead. Null without both checkpoints. */
export function learningShowsOf(view: ExperimentView, names: Names): string | null {
  const visits = view.checkpoint_visits ?? [];
  if (visits.length === 0) return null;
  const broken = visits.filter((visit) => visit.verdict === "broken");
  if (broken.length > 0)
    return `Learning does not show in outcomes: broken at the final checkpoint, ${broken
      .map((visit) => visitWords(visit, names))
      .join("; ")}.`;
  const shows = visits.filter((visit) => visit.shows);
  if (shows.length === 0)
    return "Learning does not show in outcomes: no visit is fixed at the final checkpoint.";
  return `Learning shows in outcomes at ${shows
    .map((visit) => `${visitWords(visit, names)} (${pWords(visit.p_higher)})`)
    .join("; ")}, with no visit broken.`;
}

/** B156.1: each visit the experiment holds out of reach, named with its reason, so a reader
 * knows why no loop works on it and that the tally still counts it. */
export function outOfReachOf(view: ExperimentView, names: Names): readonly string[] {
  return (view.out_of_reach ?? []).map((held) => {
    const process = held.scenario.replaceAll("_", " ");
    return `Held out of reach: the ${process}'s visit to the ${names.department(held.store)}, because ${held.reason}. Its failures still count; no loop works on it.`;
  });
}

/** B154.13: what the baseline condition says when the workspace changed under a running
 * experiment and its loops kept the version they started with. */
export function keptOf(baseline: Schemas["BaselineRow"]): string | null {
  const version = baseline.kept_version;
  if (version === null || version === undefined) return null;
  const changed = baseline.changed ?? [];
  const what = changed.some((field) => field.includes("episode_code"))
    ? "The rollout"
    : "The workspace";
  return `${what} changed during the experiment; its learning loops keep the baseline condition they started with, version ${version}.`;
}

/** B154.9: the adopted changes by the rule that adopted them, in one sentence: "1 made an
 * agent more right, 2 made agents as right and faster."; B155.9: those that won only at
 * canaries apart. Null when every change made an agent more right. */
export function rulesOf(view: ExperimentView): string | null {
  const faster = view.headline.faster ?? 0;
  const right = view.headline.more_right ?? 0;
  // B155.9: a quality adoption with no win at a failure point is counted apart.
  const canary = view.headline.at_canaries ?? 0;
  if (faster === 0 && canary === 0) return null;
  const parts = [
    right > 0 ? `${right} made ${right === 1 ? "an agent" : "agents"} more right` : "",
    canary > 0
      ? `${canary} made ${canary === 1 ? "an agent" : "agents"} better at a canary, at no failure point`
      : "",
    faster > 0 ? `${faster} made ${faster === 1 ? "an agent" : "agents"} as right and faster` : "",
  ].filter((part) => part !== "");
  return `${parts.join(", ")}.`;
}

/** The headline (note 147 §2): whether anything was adopted, and the count ending right now
 * against the baseline condition. "It learned" is said only when a change was adopted and
 * more steps end right (B147.6). */
export function headlineOf(view: ExperimentView, names: Names): string {
  const { now, baseline, changes_adopted: adopted, learned } = view.headline;
  const { vocabulary } = names;
  const count = tallyWords(now, vocabulary);
  const ends = now.right === 1 ? "ends" : "end";
  const before =
    now.of === baseline.of ? `${baseline.right}` : `${baseline.right} of ${baseline.of}`;
  if (view.loops.length === 0 && view.proofs.length === 0) {
    return now.of === 0
      ? `No ${vocabulary.case} has been played yet.`
      : `No learning loop has run yet. ${count} ${ends} right at the baseline condition.`;
  }
  const basePlays = view.baseline?.marks.plays ?? [];
  const against = view.headline.within_range
    ? // B154.4: overlapping plays are never read as better or worse.
      `within the range of the baseline condition's plays (${rangeOf(basePlays) ?? before})`
    : now.right > baseline.right
      ? `up from ${before}`
      : now.right < baseline.right
        ? `down from ${before}`
        : "the same as at the baseline condition";
  if (adopted === 0) return `Nothing was adopted. ${count} ${ends} right, ${against}.`;
  const kinds = rulesOf(view);
  if (learned && now.right > baseline.right && !view.headline.within_range)
    return `${IT_LEARNED} ${count} now ${ends} right, up from ${before}.${kinds ? ` ${kinds}` : ""}`;
  return `It adopted ${counted(adopted, "change", "changes")}${
    kinds ? `: ${kinds.charAt(0).toLowerCase()}${kinds.slice(1, -1)}` : ""
  }. ${count} ${ends} right, ${against}.`;
}

function subOf(view: ExperimentView): string | null {
  // B154.18: the final checkpoint is not a learning loop.
  const learning = view.loops.filter((l) => !isFinal(l));
  const loops = learning.length;
  if (loops === 0) return null;
  const running = learning.filter((l) => l.running).length;
  const adopted = learning.filter((l) => l.verdict === "adopted").length;
  const not = loops - adopted - running;
  const parts = [
    `${counted(loops, "learning loop", "learning loops")} since the baseline condition.`,
    `${adopted} adopted a change, ${not} did not.`,
    running > 0 ? `${running} still ${running === 1 ? "runs" : "run"}.` : "",
    "A learning loop plays the same cases again; only a proof run plays fresh ones.",
  ];
  return parts.filter((part) => part !== "").join(" ");
}

const TRIED_WORDS: Readonly<Record<What, string>> = {
  model: "another model",
  instructions: "other instructions",
  playbook: "another playbook",
  tools: "other tools",
  process: "a change to the process",
};

function direction(after: number, before: number): string {
  return after > before
    ? `up from ${before}`
    : after < before
      ? `down from ${before}`
      : `the same ${before} as before`;
}

/** Who adopted (note 150 §9): the person's role when a person answered, the rule when the
 * loop's own rule did; nobody on a loop recorded before that. */
function adopter(row: LoopRow): string {
  const by = row.adopted_by;
  if (!by) return "";
  const words = by.name.replaceAll("_", " ").trim();
  if (by.by === "person") return ` by the ${words}`;
  return /\s/.test(words) || words === "" ? " by the loop's rule" : ` by the ${words}'s rule`;
}

const VERDICT_CHIP: Readonly<Record<Exclude<VerdictKind, "running" | "none">, string>> = {
  adopted: "Adopted",
  no_better: VERDICT_WORDS.futility,
  not_settled: VERDICT_WORDS.cap,
};

export const DISAGREES =
  "The marks in this row do not show it: the screen decided, not these cases.";

function verdictOf(row: LoopRow, rows: readonly MarkRow[]): Verdict {
  const kind: VerdictKind = row.verdict ?? (row.running ? "running" : "none");
  if (kind === "running") return { kind, chip: "Running", reason: null, disagrees: null };
  if (kind === "none") return { kind, chip: "No verdict", reason: null, disagrees: null };
  const word = VERDICT_CHIP[kind];
  const r = row.reason;
  const [old, fresh] = rows;
  const noMore = old !== undefined && fresh !== undefined && fresh.right <= old.right;
  const decision = row.decision ?? null;
  if (decision) {
    // Design note 169, part 9 (B169.31): a harness loop's chip reads its decision, "Refused by
    // the lab agent", and its reason is the decision's line; never the screen's count.
    return {
      kind,
      chip: decision.split(":")[0] ?? decision,
      reason: `${decision}.`,
      disagrees: kind === "adopted" && (row.disagrees || noMore) ? DISAGREES : null,
    };
  }
  return {
    kind,
    chip: kind === "adopted" ? `${word}${adopter(row)}` : word,
    // The screen's measurement (note 143 §4), not the cases in the row.
    reason: r
      ? `${word}: right at ${r.right_after} of ${r.asks} asks where it failed, ${direction(
          r.right_after,
          r.right_before,
        )}.`
      : null,
    disagrees: kind === "adopted" && (row.disagrees || noMore) ? DISAGREES : null,
  };
}

export const PLAYED_AGAIN = "the same cases, played again";
export const AS_FOUND = "the cases as the loop found them";
export const FRESH = "fresh cases";

export const CHECKPOINT_NOTE = "other journeys, the evaluation layout, played once";

/** B154.18: the final checkpoint's row: named so, the starting and final checkpoints' marks,
 * no verdict. */
function finalOf(
  row: LoopRow,
  starting: Marks | null | undefined,
  experiment: string | null,
): LoopView {
  const rows = [
    ...(starting ? [markRow("At the start", starting)] : []),
    ...(row.checkpoint ? [markRow("At the end", row.checkpoint)] : []),
  ];
  return {
    loop: row.loop,
    name: "The final checkpoint",
    changes: [
      row.checkpoint
        ? "The configuration in effect played the evaluation layout once; no decision reads it."
        : row.running
          ? "Still running."
          : "Not played: it would have ended after the deadline.",
    ],
    changed: "Other journeys",
    tried: null,
    rows,
    rowsNote: rows.length > 0 ? CHECKPOINT_NOTE : null,
    verdict: {
      kind: row.running ? "running" : "none",
      chip: row.running ? "Running" : "Checkpoint",
      reason: null,
      disagrees: null,
    },
    casesHref: casesHref({ scope: row.run }, experiment),
    mapHref: mapHref(),
  };
}

export function loopOf(
  row: LoopRow,
  names: Names,
  experiment: string | null,
  starting: Marks | null = null,
): LoopView {
  if (isFinal(row)) return finalOf(row, starting, experiment);
  const agent = row.agent_name || names.agent(row.agent);
  const adopted = row.changes.filter((c) => c.outcome === "adopted");
  const others = row.changes.filter((c) => c.outcome !== "adopted");
  const both = row.old_way && row.new_way;
  const rows = both
    ? [markRow("The old way", row.old_way as Marks), markRow("The new way", row.new_way as Marks)]
    : row.as_found
      ? [markRow("As found", row.as_found)]
      : [];
  const whom = `${agent}, ${names.department(row.department)}`;
  const tried = [...new Set(others.map((c) => TRIED_WORDS[c.what]))].join(", ");
  return {
    loop: row.loop,
    name: loopName(row.loop),
    changes:
      adopted.length > 0
        ? adopted.map((c) => c.sentence)
        : [row.running ? "Still running." : "Nothing adopted."],
    changed:
      adopted.length > 0
        ? `Changed: ${[...new Set(adopted.map((c) => whatWords(c.what, agent)))].join(", ")} · ${whom}`
        : `For ${whom}`,
    tried:
      tried === ""
        ? null
        : `${adopted.length > 0 ? "Also tried" : "Tried"}, not adopted: ${tried}.`,
    rows,
    rowsNote: both ? PLAYED_AGAIN : row.as_found ? AS_FOUND : null,
    verdict: verdictOf(row, rows),
    casesHref: casesHref({ scope: row.run }, experiment),
    mapHref: mapHref({ agent: row.agent }),
  };
}

const PROOF_CHIP: Readonly<Record<NonNullable<ProofRow["verdict"]>, string>> = {
  graduated: VERDICT_WORDS.graduated,
  no_better: VERDICT_WORDS.futility,
  not_settled: VERDICT_WORDS.cap,
};

function proofOf(row: ProofRow, names: Names, experiment: string | null): ProofView {
  const agent = names.agent(row.agent);
  const rows = [markRow("The old way", row.old_way), markRow("The new way", row.new_way)];
  const kind: VerdictKind = row.verdict === "graduated" ? "adopted" : (row.verdict ?? "running");
  return {
    name: "Proof run",
    changed: `Tried: ${whatWords(row.what, agent)}`,
    rows,
    // A proof run plays held-out cases; a row says "fresh" only when its marks are.
    rowsNote: row.old_way.fresh && row.new_way.fresh ? FRESH : null,
    verdict: {
      kind,
      chip: row.verdict ? PROOF_CHIP[row.verdict] : "Running",
      reason: null,
      disagrees: null,
    },
    casesHref: casesHref({ scope: row.run }, experiment),
    mapHref: mapHref({ agent: row.agent }),
  };
}

function shownTally(row: LoopRow): Tally | null {
  return (row.new_way ?? row.as_found)?.tally ?? null;
}

/** The chart: steps ending right at the baseline condition and then after each learning
 * loop, oldest first. A point is its row's own count, so the chart and the rows agree. */
export function chartOf(view: ExperimentView, loops: readonly LoopView[]): Chart | null {
  const served = new Map(view.chart.map((point) => [point.label, point]));
  const firstRow = view.baseline?.marks ? markRow("", view.baseline.marks) : null;
  const first = firstRow ?? served.get("baseline")?.tally ?? null;
  // B154.3: a run played more than once is plotted at its median.
  const points: ChartPoint[] = first
    ? [{ label: "Baseline", right: firstRow ? firstRow.median : first.right, filled: true }]
    : [];
  let of = first?.of ?? 0;
  for (const row of [...view.loops].sort((a, b) => a.loop - b.loop)) {
    const shown = loops.find((l) => l.loop === row.loop)?.rows.at(-1);
    const tally = shown ?? shownTally(row) ?? served.get(String(row.loop))?.tally ?? null;
    if (!tally) continue;
    of = Math.max(of, tally.of);
    points.push({
      label: String(row.loop),
      right: shown ? shown.median : tally.right,
      filled: row.verdict === "adopted",
    });
  }
  if (points.length === 0) return null;
  const said = points
    .map(
      (p) =>
        `${p.label === "Baseline" ? "baseline condition" : `learning loop ${p.label}`} ${p.right}`,
    )
    .join(", ");
  return { points, of, words: `Steps ending right out of ${of}: ${said}.` };
}

export function experimentOf(
  view: ExperimentView,
  names: Names,
  experiment: string | null = null,
): ExperimentPageView {
  const loops = [...view.loops]
    .sort((a, b) => b.loop - a.loop)
    .map((row) => loopOf(row, names, experiment, view.starting_checkpoint ?? null));
  const baseline = view.baseline ?? null;
  const people = view.people ?? null;
  const cases = baseline?.marks.tally.cases ?? 0;
  return {
    headline: headlineOf(view, names),
    transfer: transferOf(view, names),
    outOfReach: outOfReachOf(view, names),
    checkpointVisits: checkpointVisitsOf(view, names),
    learningShows: learningShowsOf(view, names),
    sub: subOf(view),
    chart: chartOf(view, loops),
    loops,
    proofs: view.proofs.map((row) => proofOf(row, names, experiment)),
    baseline: baseline
      ? {
          name: "Baseline condition",
          sentence: "The process as declared.",
          detail: [
            counted(cases, names.vocabulary.case, names.vocabulary.cases),
            baseline.processes.join(", "),
          ]
            .filter((part) => part !== "")
            .join(" · "),
          row: markRow("As played", baseline.marks),
          casesHref: casesHref({ scope: baseline.run }, experiment),
          kept: keptOf(baseline),
        }
      : null,
    people: people
      ? [
          `${capital(names.person)} is asked at ${counted(
            people.asked_now,
            "kind of step",
            "kinds of step",
          )} now, against ${people.asked_baseline} at the baseline condition.`,
          people.changed.length > 0 ? `Changed: ${people.changed.join("; ")}.` : "",
        ]
          .filter((part) => part !== "")
          .join(" ")
      : null,
  };
}
