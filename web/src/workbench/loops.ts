// Design note 153 §1: one learning loop selection, in the address (`?loop=`): none is All
// loops, each page's overview; `baseline` is the baseline condition; a number is that loop, the
// final checkpoint by its own number. The dropdown lists them; Previous, Next and the arrow
// keys go round them as a ring. Pure.
import type { components } from "../api/schema";
import type { Names } from "./words";

type Schemas = components["schemas"];
type ExperimentView = Schemas["ExperimentView"];
type LoopRow = Schemas["LoopRow"];

/** A loop selection: none (All loops), the baseline condition, or a loop's number. */
export type LoopPick = null | "baseline" | number;

export const LOOP_PARAM = "loop";

/** The selection an address names; anything else is All loops. */
export function loopOf(search: string): LoopPick {
  const value = new URLSearchParams(search).get(LOOP_PARAM);
  if (value === "baseline") return "baseline";
  return value !== null && /^[1-9]\d*$/.test(value) ? Number(value) : null;
}

/** The selection as the address writes it; empty for All loops. */
export function loopValue(pick: LoopPick): string {
  return pick === null ? "" : String(pick);
}

export interface LoopOption {
  readonly pick: LoopPick;
  readonly value: string;
  /** In the dropdown: "Learning loop 3: Noor, Finance". */
  readonly label: string;
  /** Inside a sentence: "learning loop 3", "the baseline condition", "all loops". */
  readonly short: string;
  /** The loop's row; none for All loops and the baseline condition. */
  readonly row: LoopRow | null;
}

/** Whether a loop row is the final checkpoint (note 153 §1): the run that recorded the
 * chain's stop. */
export function isFinal(row: LoopRow): boolean {
  return row.final === true;
}

/** "Learning loop 3: Noor, Finance"; "The final checkpoint". */
export function loopLabel(row: LoopRow, names: Names): string {
  if (isFinal(row)) return "The final checkpoint";
  const agent = row.agent ? names.agent(row.agent) || row.agent_name : "";
  const department = row.department ? names.department(row.department) : "";
  if (!agent) return `Learning loop ${row.loop}`;
  return `Learning loop ${row.loop}: ${agent}${department ? `, the ${department}` : ""}`;
}

/** The dropdown's options in the ring's order: All loops, the baseline condition, each loop
 * by number, the final checkpoint last. */
export function loopOptions(view: ExperimentView | null, names: Names): readonly LoopOption[] {
  const all: LoopOption = {
    pick: null,
    value: "",
    label: "All loops",
    short: "all loops",
    row: null,
  };
  if (view === null) return [all];
  const baseline: LoopOption[] = view.baseline
    ? [
        {
          pick: "baseline",
          value: "baseline",
          label: "The baseline condition",
          short: "the baseline condition",
          row: null,
        },
      ]
    : [];
  const loops = [...view.loops]
    .sort((a, b) => a.loop - b.loop)
    .map(
      (row): LoopOption => ({
        pick: row.loop,
        value: String(row.loop),
        label: loopLabel(row, names),
        short: isFinal(row) ? "the final checkpoint" : `learning loop ${row.loop}`,
        row,
      }),
    );
  return [all, ...baseline, ...loops];
}

/** The option a selection names; All loops when it names none of them. */
export function optionOf(options: readonly LoopOption[], pick: LoopPick): LoopOption {
  return options.find((o) => o.pick === pick) ?? (options[0] as LoopOption);
}

/** The selection `delta` places round the ring from `pick` (B153.6). */
export function ringStep(options: readonly LoopOption[], pick: LoopPick, delta: 1 | -1): LoopPick {
  if (options.length === 0) return null;
  const at = Math.max(
    0,
    options.findIndex((o) => o.pick === pick),
  );
  const next = (at + delta + options.length) % options.length;
  return options[next]?.pick ?? null;
}

/** The same address with another selection: the path and the rest of the query stay. */
export function loopHref(pathname: string, search: string, pick: LoopPick): string {
  const query = new URLSearchParams(search);
  if (pick === null) query.delete(LOOP_PARAM);
  else query.set(LOOP_PARAM, String(pick));
  const text = query.toString();
  return text ? `${pathname}?${text}` : pathname;
}

/** Whether an arrow key may change the loop (B153.2): no modifier held, and focus in no field,
 * list or text box. */
export function arrowMayStep(event: {
  readonly key: string;
  readonly altKey: boolean;
  readonly ctrlKey: boolean;
  readonly metaKey: boolean;
  readonly shiftKey: boolean;
  readonly target: EventTarget | null;
}): -1 | 1 | null {
  if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return null;
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return null;
  const target = event.target as { closest?: (selector: string) => unknown } | null;
  if (target?.closest?.("input, select, textarea, [contenteditable], [role='slider']")) return null;
  return event.key === "ArrowLeft" ? -1 : 1;
}
