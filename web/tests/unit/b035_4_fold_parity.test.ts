import { describe, expect, it } from "vitest";
import { fold } from "../../src/domain/reduce";
import { floorEnvelopes, floorExpectedState } from "./floor-fixture";
import { expectedState, sampleEnvelopes } from "./sample";

describe("B035.4 the TypeScript fold of the floor's events equals the Python fold", () => {
  it("folds the engine's sample day to expected-state.json", () => {
    const envelopes = sampleEnvelopes();
    // The sample day (dispatcher) and the self-organised fixture together cover every
    // Phase 4 event type, so each one's fold rule is compared with Python's.
    const types = new Set(
      [...envelopes, ...floorEnvelopes("floor-run")].map((e) => e.payload.type),
    );
    for (const type of ["DayStarted", "DayEnded", "PlanMade", "MemoryRecorded", "CaseHandedOff"]) {
      expect(types).toContain(type);
    }
    const replay = fold(envelopes);
    expect(replay.error).toBeNull();
    expect(replay.state).toEqual(expectedState());
  });

  it("folds a score-matrix day with walks, plans and a backlog", () => {
    const replay = fold(floorEnvelopes("floor-run"));
    expect(replay.error).toBeNull();
    expect(replay.state).toEqual(floorExpectedState("floor-run"));
    expect(replay.state.day?.executor).toBe("matrix");
    expect(replay.state.day?.ended).toBe(true);
  });

  it("folds a day with a seated visitor and a visitor who left the queue", () => {
    const envelopes = floorEnvelopes("visit-run");
    const types = new Set(envelopes.map((e) => e.payload.type));
    expect(types).toContain("TaskWithdrawn");
    const replay = fold(envelopes);
    expect(replay.error).toBeNull();
    expect(replay.state).toEqual(floorExpectedState("visit-run"));
  });

  it("counts a waiting visitor, then seats or withdraws it", () => {
    const envelopes = floorEnvelopes("visit-run");
    const queued = envelopes.findIndex(
      (e) => e.payload.type === "TaskQueued" && e.payload.visit === "visit-one",
    );
    const started = envelopes.findIndex(
      (e) => e.payload.type === "EpisodeStarted" && e.payload.visit === "visit-one",
    );
    const at = (n: number) => fold(envelopes.slice(0, n + 1)).state;
    const retail = (n: number) => at(n).departments.find((d) => d.id === "retail");
    expect(retail(queued)?.visitors).toBe(1);
    expect(retail(started)?.visitors).toBe(0);
    const seated = at(started).agents.find((a) => a.visit === "visit-one");
    expect(seated?.status).toBe("working");
    expect(seated?.case).not.toBeNull();
  });
});
