import { describe, expect, it } from "vitest";
import { DEFAULT_VOCABULARY, STAGE } from "../../src/floor/contract";
import { beatsFrom } from "../../src/stage/beats";
import { timeBeats } from "../../src/stage/timing";
import { stageLog } from "./stage-fixture";

// Design note 145 §2e (B145.26): a run that ended "No better" or "Not settled" plays to that
// verdict with the weight of a graduation.

function verdictOf(run: "graduated" | "futility" | "cap") {
  const beats = beatsFrom(stageLog(run), DEFAULT_VOCABULARY);
  const timing = timeBeats(beats, STAGE.defaultSeconds);
  if (!timing.ok) throw new Error(`refused: ${timing.shortest}`);
  const index = beats.findIndex((b) => b.kind === "verdict");
  return { beat: beats[index], slot: timing.slots[index] };
}

describe("B145.26 verdict", () => {
  it("B145.26 a run that ended by futility or at the cap says so with the weight of a graduation", () => {
    const graduated = verdictOf("graduated");
    const futility = verdictOf("futility");
    const cap = verdictOf("cap");
    expect(graduated.beat?.words).toBe("Graduated");
    expect(futility.beat?.words).toBe("No better");
    expect(cap.beat?.words).toBe("Not settled");
    expect(futility.slot?.hold).toBeGreaterThanOrEqual(graduated.slot?.hold ?? Infinity);
    expect(cap.slot?.hold).toBeGreaterThanOrEqual(graduated.slot?.hold ?? Infinity);
  });
});
