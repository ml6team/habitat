import { describe, expect, it } from "vitest";
import { fold } from "../../src/domain/reduce";
import { expectedState, sampleEnvelopes } from "./sample";

describe("B057.5 the sample run carries every layer and still folds as Python does", () => {
  const envelopes = sampleEnvelopes();

  it("promotes a context, a harness profile and a model route, and adopts a curriculum", () => {
    const promoted = new Set(
      envelopes.flatMap((e) =>
        e.payload.type === "ArtefactPromoted" && e.payload.gate !== null ? [e.payload.layer] : [],
      ),
    );
    expect([...promoted].sort()).toEqual(["context", "harness", "model"]);
    expect(envelopes.some((e) => e.payload.type === "EnvironmentAdopted")).toBe(true);
    expect(envelopes.some((e) => e.payload.type === "RolledBack")).toBe(true);
    expect(envelopes.some((e) => e.payload.type === "AdapterTrained")).toBe(true);
    expect(envelopes.some((e) => e.payload.type === "TriageDecided")).toBe(true);
  });

  it("has two working days and a decision still waiting for a person", () => {
    expect(envelopes.filter((e) => e.payload.type === "DayStarted")).toHaveLength(2);
    const decided = envelopes.filter(
      (e) => e.payload.type === "GateDecided" && e.payload.outcome === "promote",
    );
    const answered = new Set(
      envelopes.flatMap((e) =>
        e.payload.type === "ArtefactPromoted" || e.payload.type === "PromotionDeclined"
          ? [e.payload.gate]
          : [],
      ),
    );
    expect(decided.some((e) => !answered.has(e.seq))).toBe(true);
  });

  it("folds to the Python state (B008.5, B035.4)", () => {
    const replay = fold(envelopes);
    expect(replay.error).toBeNull();
    expect(replay.state).toEqual(expectedState());
  });
});
