// The replay transport as a pure reducer over the loaded log (design note 035). It decides how
// many events are applied (`cursor`); folding them is `reduce`'s job. Playing advances a
// playhead in simulated minutes, `speed` minutes per real second, as the server's pacing did
// (note 005); an event is applied once the playhead reaches the clock tick before it. A log
// with no clock tick (a dev, experiment or baseline run) is paced by event instead: each event
// is its own simulated minute (note 035, amendment of 21 Oct 2026).
import type { Envelope } from "./types";

export const SPEEDS = [1, 2, 4, 8] as const;
export const DEFAULT_SPEED = 8;

export type Mode = "replay" | "live";

export interface Timeline {
  readonly envelopes: readonly Envelope[];
  /** The simulated minute of each envelope: the last clock tick at or before it, or, while
   * the log has not ticked, its index. */
  readonly minutes: readonly number[];
  /** Whether any loaded envelope is a clock tick. */
  readonly ticked: boolean;
  /** How many envelopes are applied: the state shown is the fold of the first `cursor`. */
  readonly cursor: number;
  readonly playing: boolean;
  readonly speed: number;
  /** The simulated minute playback has reached. */
  readonly playhead: number;
  /** Live: whether the cursor follows the head as new events arrive. */
  readonly following: boolean;
  /** Replay: every page of the log has been loaded. */
  readonly complete: boolean;
  readonly mode: Mode;
  /** Increments on every seek, so the floor jumps instead of walking. */
  readonly epoch: number;
}

export type TimelineCommand =
  | { readonly type: "loaded"; readonly envelopes: readonly Envelope[]; readonly complete: boolean }
  | { readonly type: "play" }
  | { readonly type: "pause" }
  | { readonly type: "toggle" }
  | { readonly type: "step" }
  | { readonly type: "seek"; readonly cursor: number }
  | { readonly type: "speed"; readonly speed: number }
  | { readonly type: "advance"; readonly seconds: number }
  | { readonly type: "live" };

export function initialTimeline({ speed, mode }: { speed: number; mode: Mode }): Timeline {
  return {
    envelopes: [],
    minutes: [],
    ticked: false,
    cursor: 0,
    playing: mode === "replay",
    speed,
    playhead: Number.NEGATIVE_INFINITY,
    following: mode === "live",
    complete: false,
    mode,
    epoch: 0,
  };
}

/** Each envelope's simulated minute. Envelopes before the first tick take `before` (the minute
 * of the page before), or for the log's first page the first tick's minute. */
export function minutesOf(envelopes: readonly Envelope[], before: number | null = null): number[] {
  const first = envelopes.find((e) => e.payload.type === "ClockAdvanced");
  let minute = before ?? (first?.payload.type === "ClockAdvanced" ? first.payload.minute : 0);
  return envelopes.map((envelope) => {
    if (envelope.payload.type === "ClockAdvanced") minute = envelope.payload.minute;
    return minute;
  });
}

const minuteAt = (state: Timeline, index: number): number =>
  state.minutes[Math.min(Math.max(index, 0), state.minutes.length - 1)] ?? 0;

/** The playhead after `cursor` events: the minute of the last applied one. */
const playheadAt = (state: Timeline, cursor: number): number =>
  cursor === 0 ? minuteAt(state, 0) : minuteAt(state, cursor - 1);

const isTick = (envelope: Envelope): boolean => envelope.payload.type === "ClockAdvanced";

/** The minutes after a page: by the clock once the log has ticked (all of them again when the
 * first tick arrives on this page), by index while it has not. */
function minutesAfter(state: Timeline, envelopes: readonly Envelope[], all: readonly Envelope[]) {
  if (state.ticked) {
    const last = state.minutes[state.minutes.length - 1];
    return [...state.minutes, ...minutesOf(envelopes, last ?? null)];
  }
  if (envelopes.some(isTick)) return minutesOf(all);
  return [...state.minutes, ...envelopes.map((_, index) => state.envelopes.length + index)];
}

function appended(state: Timeline, envelopes: readonly Envelope[], complete: boolean): Timeline {
  const all = [...state.envelopes, ...envelopes];
  const next: Timeline = {
    ...state,
    envelopes: all,
    minutes: minutesAfter(state, envelopes, all),
    ticked: state.ticked || envelopes.some(isTick),
    complete,
  };
  if (state.mode === "live" && state.following) return { ...next, cursor: all.length };
  return next;
}

function advanced(state: Timeline, seconds: number): Timeline {
  if (!state.playing || seconds <= 0) return state;
  if (state.mode === "live" && state.following) {
    return { ...state, cursor: state.envelopes.length };
  }
  const start = Number.isFinite(state.playhead) ? state.playhead : playheadAt(state, state.cursor);
  const playhead = start + seconds * state.speed;
  let cursor = state.cursor;
  while (cursor < state.envelopes.length && minuteAt(state, cursor) <= playhead) cursor += 1;
  const ended = state.mode === "replay" && state.complete && cursor >= state.envelopes.length;
  return { ...state, cursor, playhead, playing: !ended };
}

export function timeline(state: Timeline, command: TimelineCommand): Timeline {
  switch (command.type) {
    case "loaded":
      return appended(state, command.envelopes, command.complete);
    case "play":
      if (state.cursor >= state.envelopes.length && state.mode === "replay" && state.complete) {
        // Playing again at the end starts over, as the study's transport does.
        return {
          ...state,
          cursor: 0,
          playhead: playheadAt(state, 0),
          playing: true,
          epoch: state.epoch + 1,
        };
      }
      return { ...state, playing: true, playhead: playheadAt(state, state.cursor) };
    case "pause":
      return { ...state, playing: false };
    case "toggle":
      return timeline(state, { type: state.playing ? "pause" : "play" });
    case "step": {
      const cursor = Math.min(state.cursor + 1, state.envelopes.length);
      return {
        ...state,
        cursor,
        playing: false,
        following: false,
        playhead: playheadAt(state, cursor),
      };
    }
    case "seek": {
      const cursor = Math.min(Math.max(Math.round(command.cursor), 0), state.envelopes.length);
      return {
        ...state,
        cursor,
        playing: false,
        following: false,
        playhead: playheadAt(state, cursor),
        epoch: state.epoch + 1,
      };
    }
    case "speed":
      return { ...state, speed: command.speed > 0 ? command.speed : state.speed };
    case "advance":
      return advanced(state, command.seconds);
    case "live":
      return {
        ...state,
        following: true,
        playing: true,
        cursor: state.envelopes.length,
        epoch: state.epoch + 1,
      };
  }
}

/** A log that never ticked has no floor clock: the recorded time (UTC, "HH:MM") of the last
 * applied event, for the HUD (B035.17); none for a log with a clock or before any event. */
export function recordedClock(state: Timeline): string | null {
  if (state.ticked || state.cursor === 0) return null;
  return state.envelopes[state.cursor - 1]?.at.slice(11, 16) ?? null;
}

/** The next speed in the transport's cycle: 1×, 2×, 4×, 8×, then 1× again. */
export function nextSpeed(speed: number): number {
  const index = SPEEDS.findIndex((s) => s === speed);
  return SPEEDS[(index + 1) % SPEEDS.length] ?? DEFAULT_SPEED;
}

/** The speed asked for in the page's query (`?speed=`), or the default. */
export function speedFrom(search: string): number {
  const value = Number(new URLSearchParams(search).get("speed"));
  return Number.isFinite(value) && value > 0 ? Math.min(value, 1000) : DEFAULT_SPEED;
}
