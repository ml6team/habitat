import { describe, expect, it } from "vitest";
import { fold } from "../../src/domain/reduce";
import {
  initialTimeline,
  minutesOf,
  recordedClock,
  type Timeline,
  type TimelineCommand,
  timeline,
} from "../../src/domain/timeline";
import type { Envelope } from "../../src/domain/types";
import { clocklessEnvelopes, sampleEnvelopes } from "./sample";

const run = (state: Timeline, ...commands: TimelineCommand[]) => commands.reduce(timeline, state);

function loaded(speed = 8): Timeline {
  return run(initialTimeline({ speed, mode: "replay" }), {
    type: "loaded",
    envelopes: sampleEnvelopes(),
    complete: true,
  });
}

const clockAt = (state: Timeline) => fold(state.envelopes.slice(0, state.cursor)).state.clock;

describe("B035.3 the timeline plays, pauses, steps and seeks over the log", () => {
  it.each([1, 2, 4, 8])("advances about ten times %d simulated minutes in ten seconds", (speed) => {
    let state = run(loaded(speed), { type: "advance", seconds: 1 });
    const start = clockAt(state);
    for (let i = 0; i < 100; i += 1) state = timeline(state, { type: "advance", seconds: 0.1 });
    const advanced = clockAt(state) - start;
    expect(advanced).toBeGreaterThanOrEqual(8.75 * speed);
    expect(advanced).toBeLessThanOrEqual(11.25 * speed);
  });

  it("plays from the start without being asked, as the replay did", () => {
    const state = run(loaded(), { type: "advance", seconds: 0.01 });
    expect(state.playing).toBe(true);
    expect(state.cursor).toBeGreaterThan(0);
  });

  it("stops advancing when paused", () => {
    const paused = run(loaded(), { type: "advance", seconds: 2 }, { type: "pause" });
    const later = run(paused, { type: "advance", seconds: 5 });
    expect(later.cursor).toBe(paused.cursor);
    expect(later.playing).toBe(false);
  });

  it("applies exactly one event per step, and pauses", () => {
    const before = run(loaded(), { type: "advance", seconds: 1 });
    const stepped = run(before, { type: "step" });
    expect(stepped.cursor).toBe(before.cursor + 1);
    expect(stepped.playing).toBe(false);
    expect(run(stepped, { type: "step" }).cursor).toBe(before.cursor + 2);
  });

  it("shows the fold of events 0 to n after seeking to seq n, forwards and back", () => {
    const envelopes = sampleEnvelopes();
    let state = run(loaded(), { type: "advance", seconds: 3 });
    for (const seq of [400, 12, 900, 0, envelopes.length - 1]) {
      state = run(state, { type: "seek", cursor: seq + 1 });
      expect(state.cursor).toBe(seq + 1);
      expect(state.playing).toBe(false);
      expect(fold(state.envelopes.slice(0, state.cursor)).state).toEqual(
        fold(envelopes.slice(0, seq + 1)).state,
      );
    }
  });

  it("counts a seek, so the floor can jump instead of walking", () => {
    const state = loaded();
    expect(run(state, { type: "seek", cursor: 50 }).epoch).toBe(state.epoch + 1);
    expect(run(state, { type: "advance", seconds: 1 }).epoch).toBe(state.epoch);
  });

  it("stops at the end of a complete replay", () => {
    const state = run(loaded(8), { type: "advance", seconds: 3600 });
    expect(state.cursor).toBe(state.envelopes.length);
    expect(state.playing).toBe(false);
  });

  it("dates each event at the last clock tick before it", () => {
    const envelopes = sampleEnvelopes();
    const minutes = minutesOf(envelopes);
    expect(minutes).toHaveLength(envelopes.length);
    envelopes.forEach((envelope, index) => {
      if (envelope.payload.type === "ClockAdvanced") {
        expect(minutes[index]).toBe(envelope.payload.minute);
      }
      if (index > 0) expect(minutes[index]).toBeGreaterThanOrEqual(minutes[index - 1] ?? 0);
    });
  });

  it("follows the head live, stops following on a seek, and goes live again", () => {
    const envelopes = sampleEnvelopes();
    let state = run(initialTimeline({ speed: 8, mode: "live" }), {
      type: "loaded",
      envelopes: envelopes.slice(0, 100),
      complete: false,
    });
    expect(state.cursor).toBe(100);
    state = run(state, { type: "loaded", envelopes: envelopes.slice(100, 140), complete: false });
    expect(state.cursor).toBe(140);
    state = run(state, { type: "seek", cursor: 20 });
    expect(state.following).toBe(false);
    state = run(state, { type: "loaded", envelopes: envelopes.slice(140, 150), complete: false });
    expect(state.cursor).toBe(20);
    state = run(state, { type: "live" });
    expect(state.following).toBe(true);
    expect(state.cursor).toBe(150);
  });
});

/** A log loaded as the page loads it: in pages of `size`, the last one marked complete. */
function paged(envelopes: readonly Envelope[], speed = 8, size = 500): Timeline {
  let state = initialTimeline({ speed, mode: "replay" });
  for (let start = 0; start < envelopes.length; start += size) {
    state = timeline(state, {
      type: "loaded",
      envelopes: envelopes.slice(start, start + size),
      complete: start + size >= envelopes.length,
    });
  }
  return state;
}

describe("B035.12 a log with clock ticks is paced by its clock", () => {
  it("keeps the clock's minutes when the ticks arrive on the first page", () => {
    const envelopes = sampleEnvelopes();
    const state = paged(envelopes);
    expect(state.ticked).toBe(true);
    expect(state.minutes).toEqual(minutesOf(envelopes));
  });

  it("recomputes every minute from the clock when the first tick arrives on a later page", () => {
    const sample = sampleEnvelopes();
    const first = sample.findIndex((e) => e.payload.type === "ClockAdvanced");
    const envelopes = [...sample.slice(0, first), ...sample.slice(first + 1)];
    const later = envelopes.findIndex((e) => e.payload.type === "ClockAdvanced");
    expect(later).toBeGreaterThan(10);
    let state = timeline(initialTimeline({ speed: 8, mode: "replay" }), {
      type: "loaded",
      envelopes: envelopes.slice(0, 10),
      complete: false,
    });
    expect(state.ticked).toBe(false);
    state = timeline(state, { type: "loaded", envelopes: envelopes.slice(10), complete: true });
    expect(state.ticked).toBe(true);
    expect(state.minutes).toEqual(minutesOf(envelopes));
  });
});

describe("B035.14 a log with no clock tick is paced by event", () => {
  it.each([1, 2, 4, 8])("applies about ten times %d events in ten seconds", (speed) => {
    let state = run(paged(clocklessEnvelopes(), speed), { type: "advance", seconds: 1 });
    const start = state.cursor;
    for (let i = 0; i < 100; i += 1) state = timeline(state, { type: "advance", seconds: 0.1 });
    const applied = state.cursor - start;
    expect(applied).toBeGreaterThanOrEqual(8.75 * speed);
    expect(applied).toBeLessThanOrEqual(11.25 * speed);
  });

  it("counts on across pages: each event has its own minute, its index", () => {
    const envelopes = clocklessEnvelopes();
    const state = paged(envelopes, 8, 300);
    expect(state.ticked).toBe(false);
    expect(state.minutes).toEqual(envelopes.map((_, index) => index));
  });

  it("applies exactly one event per step", () => {
    const before = run(paged(clocklessEnvelopes()), { type: "advance", seconds: 1 });
    expect(run(before, { type: "step" }).cursor).toBe(before.cursor + 1);
  });

  it("plays again from the start at the end, over time and not in one frame", () => {
    const ended = run(paged(clocklessEnvelopes()), { type: "advance", seconds: 3600 });
    expect(ended.cursor).toBe(ended.envelopes.length);
    expect(ended.playing).toBe(false);
    const again = run(ended, { type: "play" }, { type: "advance", seconds: 1 });
    expect(again.playing).toBe(true);
    expect(again.cursor).toBeGreaterThan(0);
    expect(again.cursor).toBeLessThanOrEqual(10);
  });
});

describe("B035.17 a log with no clock tick shows its recorded time", () => {
  it("is the recorded time of the last applied event, in UTC", () => {
    const state = run(paged(clocklessEnvelopes()), { type: "seek", cursor: 40 });
    expect(recordedClock(state)).toBe(state.envelopes[39]?.at.slice(11, 16));
  });

  it("is none for a log with a clock, and before any event is applied", () => {
    expect(recordedClock(run(paged(sampleEnvelopes()), { type: "seek", cursor: 40 }))).toBeNull();
    expect(recordedClock(run(paged(clocklessEnvelopes()), { type: "seek", cursor: 0 }))).toBeNull();
  });
});
