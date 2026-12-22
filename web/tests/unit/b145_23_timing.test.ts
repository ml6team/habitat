import { describe, expect, it } from "vitest";
import { type Beat, DEFAULT_VOCABULARY, STAGE } from "../../src/floor/contract";
import { beatsFrom, wordCount } from "../../src/stage/beats";
import { positionAt, timeBeats } from "../../src/stage/timing";
import { STAGE_RUNS, seeded, stageLog } from "./stage-fixture";

// Design note 145 §2e (B145.23): a timed replay meets its target within 2 seconds, every beat
// holds at least 4 seconds and a second per 3 words, and a target too short is refused with
// the shortest that fits. Property-style: seeded draws of targets and of beat lists.

function drawnBeats(random: () => number): Beat[] {
  const count = 1 + Math.floor(random() * 30);
  let seq = 0;
  return Array.from({ length: count }, () => {
    const start = seq + Math.floor(random() * 50);
    const end = start + Math.floor(random() * 20);
    seq = end + 1;
    const words = Array.from({ length: Math.floor(random() * 40) }, () => "word").join(" ");
    return {
      kind: "tally",
      start,
      end,
      loop: 1,
      agent: null,
      department: null,
      card: { kind: "tally", block: 1, blocks: 1, wins: 0, losses: 0 },
      words,
    };
  });
}

function readable(beats: readonly Beat[], target: number): void {
  const timing = timeBeats(beats, target);
  if (!timing.ok) throw new Error(`refused ${target}: shortest ${timing.shortest}`);
  expect(Math.abs(timing.total - target)).toBeLessThanOrEqual(STAGE.toleranceSeconds);
  expect(timing.slots.map((s) => s.beat)).toEqual(beats.map((_, i) => i));
  for (const slot of timing.slots) {
    const beat = beats[slot.beat];
    expect(slot.hold).toBeGreaterThanOrEqual(STAGE.minHoldSeconds);
    expect(slot.hold).toBeGreaterThanOrEqual(wordCount(beat?.words ?? "") / 3 - 1e-9);
    expect(slot.fast).toBeGreaterThanOrEqual(0);
  }
}

describe("B145.23 timing", () => {
  it("B145.23 a target too short is refused with the shortest that fits", () => {
    const random = seeded(23);
    for (let n = 0; n < 200; n += 1) {
      const beats = drawnBeats(random);
      const shortest = timeBeats(beats, 0);
      expect(shortest.ok).toBe(false);
      if (shortest.ok) continue;
      expect(shortest.shortest).toBeGreaterThanOrEqual(STAGE.minSeconds);
      expect(timeBeats(beats, shortest.shortest - 1).ok).toBe(false);
      if (shortest.shortest <= STAGE.maxSeconds) readable(beats, shortest.shortest);
    }
  });

  it("B145.23 a timed replay meets its target and every beat can be read", () => {
    const random = seeded(145);
    for (let n = 0; n < 300; n += 1) {
      const beats = drawnBeats(random);
      const refused = timeBeats(beats, 0);
      const shortest = refused.ok ? STAGE.minSeconds : refused.shortest;
      if (shortest > STAGE.maxSeconds) continue;
      const target = shortest + random() * (STAGE.maxSeconds - shortest);
      readable(beats, target);
      expect(timeBeats(beats, target)).toEqual(timeBeats(beats, target));
    }
  });

  it("B145.23 the fixture runs fit the default length", () => {
    for (const run of STAGE_RUNS) {
      readable(beatsFrom(stageLog(run), DEFAULT_VOCABULARY), STAGE.defaultSeconds);
    }
  });

  it("B145.23 the replay's position moves forward with its clock and ends on the whole log", () => {
    const log = stageLog("graduated");
    const beats = beatsFrom(log, DEFAULT_VOCABULARY);
    const timing = timeBeats(beats, STAGE.defaultSeconds);
    if (!timing.ok) throw new Error("refused");
    let applied = 0;
    let beat = -1;
    for (let t = 0; t <= timing.total + 1; t += 0.25) {
      const position = positionAt(log, beats, timing, t);
      expect(position.applied).toBeGreaterThanOrEqual(applied);
      expect(position.beat).toBeGreaterThanOrEqual(beat);
      applied = position.applied;
      beat = position.beat;
    }
    expect(applied).toBe(log.length);
    expect(beat).toBe(beats.length - 1);
    for (const slot of timing.slots) {
      const at = positionAt(log, beats, timing, slot.at + slot.hold / 2);
      expect(at).toMatchObject({ beat: slot.beat, holding: true });
    }
  });

  it("B145.23 the first beat starts within the 5 seconds that label the places", () => {
    // The proof's dry run: every event after the first two starts a beat.
    const log = stageLog("proof-dry-run");
    const beats = beatsFrom(log, DEFAULT_VOCABULARY);
    const timing = timeBeats(beats, STAGE.defaultSeconds);
    if (!timing.ok) throw new Error(`refused: ${timing.shortest}`);
    expect(timing.slots[0]?.at).toBeLessThanOrEqual(STAGE.labelSeconds);
    readable(beats, STAGE.defaultSeconds);
    // And for any beats.
    const random = seeded(5);
    for (let n = 0; n < 300; n += 1) {
      const drawn = drawnBeats(random);
      const refused = timeBeats(drawn, 0);
      const shortest = refused.ok ? STAGE.minSeconds : refused.shortest;
      if (shortest > STAGE.maxSeconds) continue;
      const target = shortest + random() * (STAGE.maxSeconds - shortest);
      const timed = timeBeats(drawn, target);
      if (!timed.ok) throw new Error("refused");
      expect(timed.slots[0]?.at ?? 0).toBeLessThanOrEqual(STAGE.labelSeconds);
      readable(drawn, target);
    }
  });
});
