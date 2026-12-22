// Design note 152: an experiment replayed on the map. Its runs (the baseline condition, each
// learning loop, the final checkpoint) are segments of one timeline, each as wide as its wall
// time; its marks are read from each run's own events: a case fails, a change is written, a
// step's verdict, a change adopted. Play is paced by event: every event takes a beat and a
// mark holds for as long as its sentence takes to read (B146.19's rule); speed divides it all.
// Pure: the clock is passed in, never read.
import type { Envelope, PayloadOf } from "../domain/types";
import { article } from "../floor/agent-now";

/** One run of the experiment, in the order it played. */
export interface RunOfExperiment {
  readonly run: string;
  /** Its learning loop's number; none for the baseline condition. */
  readonly loop: number | null;
  readonly agent: string | null;
  /** The department of the agent it changes, when the experiment says. */
  readonly department?: string | null;
  readonly verdict: "adopted" | "no_better" | "not_settled" | null;
  readonly running: boolean;
  readonly log: readonly Envelope[];
}

/** The department a loop works in: the experiment's word, else its run's own record. */
function homeOf(run: RunOfExperiment): string | null {
  if (run.department) return run.department;
  const finished = run.log.find((e) => e.payload.type === "AgentLoopFinished");
  return finished?.payload.type === "AgentLoopFinished" ? (finished.payload.store ?? null) : null;
}

/** The names a timeline says: agents and departments from the environment, the case word. */
export interface TimelineNames {
  readonly agent: (id: string) => string;
  readonly department: (id: string) => string;
  readonly case: string;
}

export type SegmentKind = "baseline" | "loop" | "checkpoint";
export type SegmentVerdict = "adopted" | "no_better" | "not_settled" | "running";

export interface Segment {
  readonly kind: SegmentKind;
  readonly loop: number | null;
  /** On the bar: "Baseline", "Loop 2", "Final checkpoint". */
  readonly label: string;
  /** The agent the loop changes, by name; none for the baseline condition and the checkpoint. */
  readonly agent: string | null;
  /** In words: "The baseline condition", "Learning loop 2: Noor, Finance". */
  readonly name: string;
  readonly verdict: SegmentVerdict | null;
  /** Changes adopted in it. */
  readonly adoptions: number;
  readonly running: boolean;
  /** Wall minutes from its first event to its last. */
  readonly minutes: number;
}

export type MarkKind = "fails" | "written" | "verdict" | "adopted";

export interface Mark {
  readonly segment: number;
  readonly kind: MarkKind;
  /** The event it is at, as an index into its run's log. */
  readonly event: number;
  /** Wall minutes from its segment's start. */
  readonly minute: number;
  readonly sentence: string;
  /** Where on the floor it happens: where the camera goes on the close-up. */
  readonly zone: string | null;
  /** When it is reached on the 1x clock, in seconds. */
  readonly at: number;
}

export interface Timeline {
  readonly segments: readonly Segment[];
  readonly marks: readonly Mark[];
  /** The 1x clock's second at which each event of each segment is applied. */
  readonly times: readonly (readonly number[])[];
  /** Each event's wall minute from its segment's start. */
  readonly minutes: readonly (readonly number[])[];
  /** The 1x clock's length in seconds. */
  readonly total: number;
}

/** The speeds of the transport (note 152 §1, question 2). */
export const SPEEDS_OF_REPLAY = [1, 2, 4, 8] as const;

/** Every event takes this long on the 1x clock. */
export const BEAT_SECONDS = 0.1;

/** A mark holds for at least 4 seconds and a second per three words (B146.19). */
export function holdOf(sentence: string): number {
  const words = sentence.split(/\s+/).filter(Boolean).length;
  return Math.max(4, words / 3);
}

const STEP_WORDS: Readonly<Record<string, string>> = {
  model: "the models step",
  prompt: "the context step",
  context: "the context step",
  harness: "the harness step",
  environment: "the environment step",
};

const ADOPTED = new Set(["promoted", "promoted_efficiency"]);

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function atMs(envelope: Envelope | undefined): number {
  return envelope ? Date.parse(envelope.at) : 0;
}

function segmentOf(run: RunOfExperiment, names: TimelineNames): Segment {
  const first = atMs(run.log[0]);
  const last = atMs(run.log.at(-1));
  const minutes = run.log.length > 0 ? (last - first) / 60000 : 0;
  const adoptions = run.log.filter(
    (e) => e.payload.type === "LabStepped" && ADOPTED.has(e.payload.outcome),
  ).length;
  // Design note 159 (B159.47): a stop the run was resumed after is a record; the run is a
  // learning loop again.
  const types = run.log.map((e) => e.payload.type);
  const stopped = types.lastIndexOf("ChainStopped") > types.lastIndexOf("ChainResumed");
  if (run.loop === null)
    return {
      kind: "baseline",
      loop: null,
      label: "Baseline",
      agent: null,
      name: "The baseline condition",
      verdict: null,
      adoptions: 0,
      running: run.running,
      minutes,
    };
  if (stopped)
    return {
      kind: "checkpoint",
      loop: run.loop,
      label: "Final checkpoint",
      agent: null,
      name: "The final checkpoint",
      verdict: run.running ? "running" : null,
      adoptions: 0,
      running: run.running,
      minutes,
    };
  const agent = run.agent ? names.agent(run.agent) : null;
  const department = homeOf(run);
  const at = department ? `, the ${names.department(department)}` : "";
  return {
    kind: "loop",
    loop: run.loop,
    label: `Loop ${run.loop}`,
    agent,
    name: agent ? `Learning loop ${run.loop}: ${agent}${at}` : `Learning loop ${run.loop}`,
    verdict: run.running ? "running" : run.verdict,
    adoptions,
    running: run.running,
    minutes,
  };
}

function changed(layer: string, agent: string, department: string | null): string {
  switch (layer) {
    case "model":
      return `${agent}'s model`;
    case "harness":
      return `${agent}'s tools`;
    case "environment":
      return department ? `the process at the ${department}` : "the process";
    default:
      return `${agent}'s instructions`;
  }
}

type Said = { readonly kind: MarkKind; readonly sentence: string; readonly zone: string | null };

/** A mark's kind and sentence for an event, or none for an event that is no mark. */
function said(envelope: Envelope, names: TimelineNames, home: string | null): Said | null {
  const payload = envelope.payload;
  switch (payload.type) {
    case "EpisodeGraded": {
      if (payload.outcome !== "fail") return null;
      const who = payload.agent ? names.agent(payload.agent) : "An agent";
      const where = payload.department ? ` at the ${names.department(payload.department)}` : "";
      return {
        kind: "fails",
        sentence: `${who} got ${article(names.case)} wrong${where}.`,
        zone: payload.department ? `department:${payload.department}` : null,
      };
    }
    case "CandidateProposed": {
      const who = names.agent(payload.agent);
      const what = changed(payload.layer, who, home ? names.department(home) : null);
      return { kind: "written", sentence: `A change to ${what} is written.`, zone: "lab" };
    }
    case "LabStepped":
      return stepSaid(payload, names);
    default:
      return null;
  }
}

function stepSaid(payload: PayloadOf<"LabStepped">, names: TimelineNames): Said | null {
  const step = STEP_WORDS[payload.layer];
  if (!step) return null;
  const who = payload.agent ? names.agent(payload.agent) : null;
  const label = payload.label ? payload.label : "the change";
  const zone = "lab";
  switch (payload.outcome) {
    case "promoted":
      return { kind: "adopted", sentence: `Adopted: ${label}${who ? ` for ${who}` : ""}.`, zone };
    case "promoted_efficiency":
      return {
        kind: "adopted",
        sentence: `Adopted: ${label}${who ? ` for ${who}` : ""}, as right and faster.`,
        zone,
      };
    case "settled":
      return { kind: "verdict", sentence: `${capital(step)}: ${label}.`, zone };
    case "no_gain":
    case "not_confirmed":
      return { kind: "verdict", sentence: `${capital(step)}: ${label}, no better.`, zone };
    case "regressed":
      return { kind: "verdict", sentence: `${capital(step)}: ${label}, worse.`, zone };
    case "positive":
      return {
        kind: "verdict",
        sentence: `${capital(step)}: ${label}, better; the loop's end decides.`,
        zone,
      };
    case "nothing_proposed":
      return { kind: "verdict", sentence: `${capital(step)}: nothing to try.`, zone };
    case "failed":
      return { kind: "verdict", sentence: `${capital(step)} failed.`, zone };
    default:
      return null;
  }
}

/** The experiment's timeline: its segments, its marks and the 1x schedule. */
export function timelineOf(runs: readonly RunOfExperiment[], names: TimelineNames): Timeline {
  const segments = runs.map((run) => segmentOf(run, names));
  const marks: Mark[] = [];
  const times: number[][] = [];
  const minutes: number[][] = [];
  let t = 0;
  runs.forEach((run, segment) => {
    const first = atMs(run.log[0]);
    const home = homeOf(run);
    const own: number[] = [];
    const wall: number[] = [];
    run.log.forEach((envelope, event) => {
      t += BEAT_SECONDS;
      own.push(t);
      const minute = (atMs(envelope) - first) / 60000;
      wall.push(minute);
      const found = said(envelope, names, home);
      if (found) {
        marks.push({ segment, event, minute, at: t, ...found });
        t += holdOf(found.sentence);
      }
    });
    times.push(own);
    minutes.push(wall);
  });
  return { segments, marks, times, minutes, total: t };
}

/** The clock `dt` real seconds on at `speed`, never past the end. */
export function advance(timeline: Timeline, t: number, dt: number, speed: number): number {
  return Math.min(timeline.total, t + dt * speed);
}

export interface Place {
  readonly segment: number;
  /** How many of the segment's events are applied. */
  readonly applied: number;
  /** The last mark reached, as an index into the marks; -1 before the first. */
  readonly mark: number;
  /** The clock's second. */
  readonly t: number;
}

/** Where the timeline stands at second `t` of the 1x clock: the last event applied by then. */
export function placeAt(timeline: Timeline, t: number): Place {
  let segment = 0;
  let applied = 0;
  timeline.times.forEach((times, index) => {
    const first = times[0];
    if (first === undefined || first > t) return;
    segment = index;
    let low = 0;
    let high = times.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if ((times[mid] ?? Number.POSITIVE_INFINITY) <= t) low = mid + 1;
      else high = mid;
    }
    applied = low;
  });
  let mark = -1;
  timeline.marks.forEach((m, index) => {
    if (m.at <= t) mark = index;
  });
  return { segment, applied, mark, t };
}

/** The second at which a segment's first event is applied. */
export function startOf(timeline: Timeline, segment: number): number {
  return timeline.times[segment]?.[0] ?? 0;
}

/** The next mark's second after `t`; none at the last. */
export function markAfter(timeline: Timeline, t: number): number | null {
  return timeline.marks.find((m) => m.at > t + 1e-9)?.at ?? null;
}

/** At or in a mark's hold, the mark before it; the start before the first. */
export function markBefore(timeline: Timeline, t: number): number {
  const before = timeline.marks.filter((m) => m.at < t - 1e-9);
  const current = before.at(-1);
  // Within half a second of reaching a mark, previous means the mark before it.
  const from = current && t - current.at < 0.5 ? before.at(-2) : current;
  return from?.at ?? 0;
}

/** The wall minute of the last event applied at a place; 0 before any. */
export function minuteAt(timeline: Timeline, place: Place): number {
  return place.applied > 0 ? (timeline.minutes[place.segment]?.[place.applied - 1] ?? 0) : 0;
}

/** The step a place is in: the last one started in its run by then. */
export function stepAt(log: readonly Envelope[], applied: number): string | null {
  for (let i = Math.min(applied, log.length) - 1; i >= 0; i--) {
    const payload = log[i]?.payload;
    // The planner's own start (layer "baseline") is no step of the four.
    if (payload?.type === "LabStepStarted" && payload.layer !== "baseline")
      return STEP_WORDS[payload.layer] ?? null;
  }
  return null;
}

/** Where a place is, in words: "Learning loop 3: Noor, Finance · the context step · 14 of 52
 * minutes", or "… · 14 minutes in" in a segment still running (B152.8). */
export function whereWords(
  timeline: Timeline,
  runs: readonly RunOfExperiment[],
  place: Place,
): string {
  const segment = timeline.segments[place.segment];
  if (!segment) return "";
  const step = stepAt(runs[place.segment]?.log ?? [], place.applied);
  const minute = Math.round(minuteAt(timeline, place));
  const time = segment.running
    ? `${minute} ${minute === 1 ? "minute" : "minutes"} in`
    : `${minute} of ${Math.round(segment.minutes)} minutes`;
  return [segment.name, step, time].filter((part) => part !== null).join(" · ");
}

/** How many wall minutes a place is behind the experiment's head (B152.7). */
export function behindMinutes(
  timeline: Timeline,
  runs: readonly RunOfExperiment[],
  place: Place,
): number {
  const head = atMs(runs.at(-1)?.log.at(-1));
  const log = runs[place.segment]?.log ?? [];
  const here = atMs(log[Math.max(place.applied - 1, 0)]);
  return place.segment === timeline.segments.length - 1 &&
    place.applied >= log.length &&
    log.length > 0
    ? 0
    : Math.max(0, Math.round((head - here) / 60000));
}

// --- The bar ----------------------------------------------------------------------------------

export const BAR_MIN = 48;
export const BAR_GAP = 4;
/** Marks of a kind closer than this are drawn as one. */
const MERGE_PX = 3;

export interface BarSegment {
  readonly index: number;
  readonly x: number;
  readonly w: number;
  /** How much of it is played, in px from its left edge. */
  readonly played: number;
}

export interface BarMark {
  readonly x: number;
  readonly kind: MarkKind;
  readonly sentence: string;
  /** The mark's second, for a seek. */
  readonly at: number;
}

export interface Bar {
  readonly width: number;
  readonly segments: readonly BarSegment[];
  readonly marks: readonly BarMark[];
  readonly playhead: number;
}

function widths(timeline: Timeline, width: number): number[] {
  const n = timeline.segments.length;
  if (n === 0) return [];
  const free = width - BAR_GAP * (n - 1);
  const total = timeline.segments.reduce((sum, s) => sum + s.minutes, 0);
  const share = (s: Segment) => (total > 0 ? (s.minutes / total) * free : free / n);
  let px = timeline.segments.map((s) => Math.max(BAR_MIN, share(s)));
  const over = px.reduce((a, b) => a + b, 0) - free;
  if (over > 0) {
    const big = px.filter((p) => p > BAR_MIN).reduce((a, b) => a + b, 0);
    px = px.map((p) => (p > BAR_MIN ? p - (over * p) / big : p));
  } else if (over < 0) {
    // Rounding in the shares: the last segment takes what is left.
    px[px.length - 1] = (px.at(-1) ?? 0) - over;
  }
  return px;
}

function xOf(segment: BarSegment, minutes: number, minute: number): number {
  return segment.x + (minutes > 0 ? (segment.w * Math.min(minute, minutes)) / minutes : 0);
}

/** The bar's geometry at a width, with the playhead at a place. */
export function barOf(timeline: Timeline, width: number, place: Place): Bar {
  const px = widths(timeline, width);
  let x = 0;
  const placed = px.map((w, index): BarSegment => {
    const at = x;
    x += w + BAR_GAP;
    return { index, x: at, w, played: 0 };
  });
  const here = placed[place.segment];
  const minutes = timeline.segments[place.segment]?.minutes ?? 0;
  const playhead = here ? xOf(here, minutes, minuteAt(timeline, place)) : 0;
  const segments = placed.map((s) => ({
    ...s,
    played: s.index < place.segment ? s.w : s.index === place.segment ? playhead - s.x : 0,
  }));
  const seen = new Set<string>();
  const marks: BarMark[] = [];
  for (const mark of timeline.marks) {
    const segment = segments[mark.segment];
    if (!segment) continue;
    const at = xOf(segment, timeline.segments[mark.segment]?.minutes ?? 0, mark.minute);
    const key = `${mark.kind}:${Math.round(at / MERGE_PX)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    marks.push({ x: at, kind: mark.kind, sentence: mark.sentence, at: mark.at });
  }
  return { width, segments, marks, playhead };
}

/** The second a click at `x` on the bar seeks to: the last event at or before that minute of
 * the segment under it (B152.6). */
export function timeAtX(timeline: Timeline, bar: Bar, x: number): number {
  const segment =
    bar.segments.find((s) => x < s.x + s.w + BAR_GAP / 2) ?? bar.segments.at(-1) ?? null;
  if (!segment) return 0;
  const minutes = timeline.segments[segment.index]?.minutes ?? 0;
  const minute = segment.w > 0 ? (Math.max(0, x - segment.x) / segment.w) * minutes : 0;
  const walls = timeline.minutes[segment.index] ?? [];
  const times = timeline.times[segment.index] ?? [];
  let found = 0;
  walls.forEach((wall, index) => {
    if (wall <= minute + 1e-9) found = index;
  });
  return times[found] ?? 0;
}
