import { describe, expect, it } from "vitest";
import { fold } from "../../src/domain/reduce";
import { registryEnvelopes } from "./registry-fixture";

const REGISTRY_EVENTS = new Set([
  "CandidateProposed",
  "CandidateEvaluated",
  "GateDecided",
  "ArtefactPromoted",
  "PromotionDeclined",
  "RolledBack",
  "ExperimentStarted",
  "SealedMeasured",
]);

describe("note 020: the town's reducer replays registry events and leaves its state alone", () => {
  it("folds the registry fixture without error", () => {
    const envelopes = registryEnvelopes();
    const replay = fold(envelopes);
    expect(replay.error).toBeNull();
    expect(replay.applied).toBe(envelopes.length);
    const types = new Set(envelopes.map((envelope) => envelope.payload.type));
    for (const type of REGISTRY_EVENTS) expect(types.has(type as never)).toBe(true);
  });

  it("changes nothing but the seq and the head on each registry event", () => {
    const envelopes = registryEnvelopes();
    let checked = 0;
    envelopes.forEach((envelope, at) => {
      if (!REGISTRY_EVENTS.has(envelope.payload.type)) return;
      const before = fold(envelopes.slice(0, at)).state;
      const after = fold(envelopes.slice(0, at + 1)).state;
      expect(after).toEqual({ ...before, last_seq: envelope.seq, head: envelope.hash });
      checked += 1;
    });
    expect(checked).toBeGreaterThanOrEqual(REGISTRY_EVENTS.size);
  });
});
