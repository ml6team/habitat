// Design note 145 §2e (B145.23): a stage replay timed to a target length, pure. A beat holds on
// the event it starts at, long enough to read its card (at least 4 seconds, a second per 3
// words); everything after it up to the next beat's start (a block's episodes, a learner's
// minibatch) plays fast. The time left over the holds is shared between those stretches by how
// many events each holds. A target too short for the holds is refused with the shortest that
// fits.
import type { Envelope } from "../domain/types";
import { type Beat, type BeatTiming, STAGE, type TimeBeats } from "../floor/contract";
import { wordCount } from "./beats";

/** How long a beat holds at the least: its card's reading time, never under 4 seconds. */
export function minimumHold(beat: Beat): number {
  return Math.max(STAGE.minHoldSeconds, wordCount(beat.words) / STAGE.wordsPerSecond);
}

/** The events after the beat before starts (or from the log's start) and before this one. */
function stretchEvents(beats: readonly Beat[], index: number): number {
  const beat = beats[index];
  if (beat === undefined) return 0;
  const before = index === 0 ? -1 : (beats[index - 1]?.start ?? -1);
  return Math.max(0, beat.start - before - 1);
}

/** B145.23. Pure: the same beats and target give the same slots. */
export const timeBeats: TimeBeats = (beats, targetSeconds) => {
  const holds = beats.map(minimumHold);
  const held = holds.reduce((sum, h) => sum + h, 0);
  const shortest = Math.max(STAGE.minSeconds, Math.ceil(held));
  if (targetSeconds < shortest) return { ok: false, shortest };
  const spare = targetSeconds - held;
  const events = beats.map((_, index) => stretchEvents(beats, index));
  const all = events.reduce((sum, n) => sum + n, 0);
  // The lead-in before the first beat is at most the seconds that label the places; the rest
  // is shared by the stretches after it by their events, and, with no event between beats,
  // lengthens the holds.
  const lead = all === 0 ? 0 : Math.min(STAGE.labelSeconds, (spare * (events[0] ?? 0)) / all);
  const after = all - (events[0] ?? 0);
  const rest = spare - lead;
  const fasts = events.map((n, index) =>
    index === 0 ? lead : after === 0 ? 0 : (rest * n) / after,
  );
  const extra = after === 0 && beats.length > 0 ? rest / beats.length : 0;
  let at = 0;
  const slots = beats.map((_, index) => {
    const fast = fasts[index] ?? 0;
    const hold = (holds[index] ?? 0) + extra;
    at += fast;
    const slot = { beat: index, fast, at, hold };
    at += hold;
    return slot;
  });
  return { ok: true, total: at, slots };
};

/** Where a timed replay stands at second `t`: the beat lit (the last one held), whether it is
 * holding now, and how many events of the log are applied. */
export interface StagePosition {
  readonly beat: number;
  readonly holding: boolean;
  readonly applied: number;
}

/** How many events have a sequence number up to `seq` (the log is in order). */
export function eventsThrough(log: readonly Envelope[], seq: number): number {
  let low = 0;
  let high = log.length;
  while (low < high) {
    const mid = (low + high) >> 1;
    if ((log[mid]?.seq ?? Number.POSITIVE_INFINITY) <= seq) low = mid + 1;
    else high = mid;
  }
  return low;
}

/** Pure: the position of a timed replay at second `t` (the clock is passed in, never read).
 * A hold shows the log through its beat's first event; the last beat's hold shows it all. */
export function positionAt(
  log: readonly Envelope[],
  beats: readonly Beat[],
  timing: Extract<BeatTiming, { ok: true }>,
  t: number,
): StagePosition {
  if (beats.length === 0) return { beat: -1, holding: false, applied: log.length };
  // The floor stands from the first frame: the run's start (its layout) is always applied, so
  // the places can be labelled in the first seconds.
  const opening = log.findIndex((e) => e.payload.type === "RunStarted") + 1;
  let previous = Math.min(opening, eventsThrough(log, beats[0]?.start ?? 0));
  for (const slot of timing.slots) {
    const beat = beats[slot.beat];
    if (beat === undefined) continue;
    const last = slot.beat === beats.length - 1;
    const held = last ? log.length : eventsThrough(log, beat.start);
    if (t < slot.at) {
      const share = slot.fast <= 0 ? 1 : Math.max(0, t - (slot.at - slot.fast)) / slot.fast;
      const applied = previous + Math.floor(share * Math.max(0, held - previous));
      return { beat: slot.beat - 1, holding: false, applied: Math.min(applied, held) };
    }
    if (t < slot.at + slot.hold || last) {
      return { beat: slot.beat, holding: t < slot.at + slot.hold, applied: held };
    }
    previous = held;
  }
  return { beat: beats.length - 1, holding: false, applied: log.length };
}
