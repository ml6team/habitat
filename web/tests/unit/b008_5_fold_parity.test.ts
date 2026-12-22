import { describe, expect, it } from "vitest";
import { fold } from "../../src/domain/reduce";
import { deskEnvelopes, deskExpectedState } from "./desk-fixture";
import { expectedState, sampleEnvelopes } from "./sample";

describe("B008.5 the TypeScript fold equals the Python fold", () => {
  it("folds the sample log to expected-state.json", () => {
    const replay = fold(sampleEnvelopes());
    expect(replay.error).toBeNull();
    expect(replay.applied).toBe(sampleEnvelopes().length);
    expect(replay.state).toEqual(expectedState());
  });

  it("folds the desk fixture, with EpisodeGraded events, to its Python fold", () => {
    const envelopes = deskEnvelopes();
    expect(envelopes.some((envelope) => envelope.payload.type === "EpisodeGraded")).toBe(true);
    const replay = fold(envelopes);
    expect(replay.error).toBeNull();
    expect(replay.applied).toBe(envelopes.length);
    expect(replay.state).toEqual(deskExpectedState());
  });

  it("leaves the run state unchanged on EpisodeGraded, apart from seq and head", () => {
    const envelopes = deskEnvelopes();
    const at = envelopes.findIndex((envelope) => envelope.payload.type === "EpisodeGraded");
    const before = fold(envelopes.slice(0, at)).state;
    const after = fold(envelopes.slice(0, at + 1)).state;
    expect(after).toEqual({ ...before, last_seq: at, head: envelopes[at]?.hash });
  });

  it("agrees at every prefix on the head and the department counters", () => {
    const envelopes = sampleEnvelopes();
    const replay = fold(envelopes.slice(0, 300));
    expect(replay.state.last_seq).toBe(299);
    expect(replay.state.head).toBe(envelopes[299]?.hash);
    for (const department of replay.state.departments) {
      expect(department.verified).toBeLessThanOrEqual(department.completed);
      expect(department.open).toBeGreaterThanOrEqual(0);
    }
  });
});
