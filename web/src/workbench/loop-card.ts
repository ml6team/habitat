// Design note 168: a learning loop's card as control wrote it, laid out for the Cases and
// Decisions pages, and a case's path in words that say what a tile is (§5). The words are the
// CLI's (`card_lines`): a page writes no sentence of its own for a loop. Pure.
import type { components } from "../api/schema";
import { href } from "./address";
import type { PathStep } from "./cases";
import { LOOP_PARAM } from "./loops";

type Schemas = components["schemas"];
export type LoopCardView = Schemas["LoopCardView"];
type CardArm = Schemas["CardArm"];

/** A path of more steps than this is a list, one row a step (B168.20). */
export const PATH_TILES_AT_MOST = 6;

export interface CardComparisonRow {
  readonly label: string;
  readonly cases: number;
  readonly before: CardArm;
  readonly after: CardArm;
}

export interface CardTop {
  readonly headline: string;
  /** "Against learning loop 1: Unchanged: nothing adopted." */
  readonly performance: string;
  readonly comparisons: readonly CardComparisonRow[];
  readonly gain: string | null;
  readonly cost: string;
}

export interface CardLine {
  readonly text: string;
  /** "chosen", "rank 2", "left out": a candidate's mark. */
  readonly mark?: string;
  /** A change set's line, shown as written. */
  readonly code?: boolean;
  /** Indented under the line before it. */
  readonly under?: boolean;
}

export type CardSectionId =
  | "candidates"
  | "diagnosis"
  | "plan"
  | "change_set"
  | "screen"
  | "held_out"
  | "decision"
  | "moves"
  | "protocol";

export interface CardSection {
  readonly id: CardSectionId;
  readonly heading: string;
  readonly lines: readonly CardLine[];
}

export interface CardLayout {
  readonly top: CardTop;
  readonly sections: readonly CardSection[];
}

/** "9.84M", "206,645": the CLI's token figures. */
export function tokenWords(tokens: number): string {
  return tokens >= 1_000_000
    ? `${(tokens / 1_000_000).toFixed(2)}M`
    : tokens.toLocaleString("en-US");
}

function number(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(3)));
}

function performanceLine(card: LoopCardView): string {
  const p = card.performance;
  return `Against ${p.against}: ${p.words}`;
}

function costLine(card: LoopCardView): string {
  const p = card.performance;
  const took = p.minutes != null ? `${number(p.minutes)} min` : "minutes not recorded";
  const against =
    p.previous_minutes != null
      ? `, against ${number(p.previous_minutes)} min and ${tokenWords(p.previous_tokens ?? 0)}`
      : "";
  return (
    `Took ${took} and ${tokenWords(p.tokens ?? 0)} tokens (choosing ${tokenWords(p.choosing ?? 0)})` +
    `${against}; ${number(p.total_minutes ?? 0)} min and ${tokenWords(p.total_tokens ?? 0)} since the baseline condition`
  );
}

/** The card's first lines, for Decisions (B168.21): its headline and its performance. */
export function cardFirstLines(card: LoopCardView): readonly string[] {
  return [card.headline, performanceLine(card)];
}

/** The Cases page with the loop picked, where its card is open first (B168.21). */
export function cardHref(experiment: string | null, loop: number): string {
  return href("/cases", { experiment, [LOOP_PARAM]: loop });
}

function candidates(card: LoopCardView): CardSection {
  const lines: CardLine[] = card.candidates.map((c) => ({
    mark: c.chosen ? "chosen" : c.rank ? `rank ${c.rank}` : c.left_out ? "left out" : "candidate",
    text: `${c.agent_name}: ${c.statement}${c.left_out ? `: ${c.left_out}` : ""}`,
  }));
  if (card.candidates_note) lines.push({ text: card.candidates_note });
  return { id: "candidates", heading: "Candidates", lines };
}

function sectionsOf(card: LoopCardView): CardSection[] {
  const found: CardSection[] = [candidates(card)];
  const d = card.diagnosis;
  if (d)
    found.push({
      id: "diagnosis",
      heading: "Diagnosis",
      lines: [
        { text: d.statement },
        { text: `Cause: ${d.cause}`, under: true },
        { text: `Refuted by: ${d.refuted_by}`, under: true },
        {
          text: `On the survey: ${d.learning_failed} of ${d.learning} learning tasks failed; ${d.held_out} held-out cases`,
          under: true,
        },
      ],
    });
  if (card.plan)
    found.push({
      id: "plan",
      heading: "Plan",
      lines: [
        { text: `Predicts: ${card.plan.predicts}` },
        { text: `Puts at risk: ${card.plan.at_risk}`, under: true },
        ...(card.plan.changes ?? []).map((c) => ({ text: `Change at ${c}`, under: true })),
      ],
    });
  else if (card.no_plan)
    found.push({ id: "plan", heading: "Plan", lines: [{ text: `No plan: ${card.no_plan}` }] });
  const set = card.change_set;
  if (set)
    found.push({
      id: "change_set",
      heading: "Change set",
      lines: [
        { text: set.summary },
        ...(set.surfaces ?? []).flatMap((s) => [
          { text: `${s.surface}:`, under: true },
          ...(s.lines ?? []).map((line) => ({ text: line, code: true, under: true })),
        ]),
      ],
    });
  const screen = card.screen;
  if (screen)
    found.push({
      id: "screen",
      heading: "Screen",
      lines: [
        { text: screen.words },
        ...(screen.points ?? []).map((pt) => ({
          text: `${pt.guard ? "guard" : "failure"} point, ${pt.kind}${pt.tool ? ` at ${pt.tool}` : ""}: ${pt.state}, ${pt.before} before, ${pt.after} with the change`,
          under: true,
        })),
        ...(screen.risk
          ? [{ text: `The plan's risk, not checked by name: ${screen.risk}`, under: true }]
          : []),
      ],
    });
  const held = card.held_out;
  if (held)
    found.push({
      id: "held_out",
      heading: "Held out",
      lines: [
        { text: held.words },
        ...(held.predicts ? [{ text: `Predicted: ${held.predicts}`, under: true }] : []),
      ],
    });
  if (card.decision)
    found.push({
      id: "decision",
      heading: "Decision",
      lines: [
        { text: card.decision.words },
        ...(card.decision.rule
          ? [{ text: `The rule's line: ${card.decision.rule}`, under: true }]
          : []),
      ],
    });
  found.push({
    id: "moves",
    heading: "Moves",
    lines: card.moves.map((m) => ({
      text: `${m.number}. ${m.tool} (${number(m.seconds)} s, ${tokenWords(m.tokens)}): ${m.refused ? `refused: ${m.refused}` : m.reason}`,
    })),
  });
  if (card.protocol)
    found.push({
      id: "protocol",
      heading: "Under the protocol",
      lines: [{ text: card.protocol.words }],
    });
  return found;
}

/** The card laid out for the Cases page (B168.21): the headline and performance first, then
 * each part in the card's order. */
export function cardLayoutOf(card: LoopCardView): CardLayout {
  const p = card.performance;
  return {
    top: {
      headline: card.headline,
      performance: performanceLine(card),
      comparisons: (p.comparisons ?? []).map((c) => ({
        label: c.label,
        cases: c.cases,
        before: c.before,
        after: c.after,
      })),
      gain: p.gain_words ? `Gain ${number(p.gain_points ?? 0)} points, ${p.gain_words}` : null,
      cost: costLine(card),
    },
    sections: sectionsOf(card),
  };
}

export interface PathTile extends PathStep {
  /** "Step 1": what a tile is (B168.20). */
  readonly label: string;
}

export interface PathLayout {
  /** "Its path: 3 steps, each a visit to a department, in order." */
  readonly heading: string;
  /** More than `PATH_TILES_AT_MOST` steps: one row a step. */
  readonly list: boolean;
  readonly steps: readonly PathTile[];
}

/** A case's path laid out (B168.20): each step labelled, tiles that wrap at a readable width,
 * and a list past six steps. */
export function pathLayoutOf(path: readonly PathStep[]): PathLayout {
  const n = path.length;
  return {
    heading:
      n === 0
        ? "Its path: no step is recorded yet."
        : `Its path: ${n} ${n === 1 ? "step" : "steps"}, each a visit to a department, in order.`,
    list: n > PATH_TILES_AT_MOST,
    steps: path.map((step, index) => ({ ...step, label: `Step ${index + 1}` })),
  };
}
