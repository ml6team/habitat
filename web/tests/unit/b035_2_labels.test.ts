import { describe, expect, it } from "vitest";
import { honestyLabel, profileOf } from "../../src/domain/labels";

const run = (profile: string) => ({ run_id: "r", workspace: "w", profile, seed: 0 });
const live = (transport: "gateway" | "direct", guardrails: boolean) => ({
  regime: "fixed",
  profile: "local",
  transport,
  guardrails,
  speed: 10,
  concurrency: 2,
});

describe("B035.2 every run carries its honesty label", () => {
  it("labels the sample run as synthetic", () => {
    expect(honestyLabel(run("sample"), [], null)).toBe("SAMPLE RUN · VERDICTS SYNTHETIC");
  });

  it("labels a day over a score matrix as simulated", () => {
    expect(honestyLabel(run("local"), ["matrix"], null)).toBe(
      "SIMULATED DAY · OUTCOMES FROM SCORE MATRIX",
    );
  });

  it("labels a synthetic day that is not the sample run as synthetic too", () => {
    expect(honestyLabel(run("local"), ["synthetic"], null)).toBe(
      "SYNTHETIC DAY · VERDICTS SYNTHETIC",
    );
  });

  it("labels any other recorded run as recorded", () => {
    expect(honestyLabel(run("fixture"), [], null)).toBe("RECORDED RUN");
    expect(honestyLabel(run("local"), ["live"], null)).toBe("RECORDED RUN");
  });

  it("labels a live floor with its profile and transport, and says when it has no guardrails", () => {
    expect(honestyLabel(run("local"), ["live"], live("gateway", true))).toBe(
      "LIVE · LOCAL · GATEWAY",
    );
    expect(honestyLabel(run("local"), ["live"], live("direct", false))).toBe(
      "LIVE · LOCAL · DIRECT · NO GUARDRAILS",
    );
    // The suffix comes from the guardrails alone: the gateway transport does not imply them.
    expect(honestyLabel(run("local"), ["live"], live("gateway", false))).toBe(
      "LIVE · LOCAL · GATEWAY · NO GUARDRAILS",
    );
    expect(honestyLabel(run("local"), ["live"], live("direct", true))).toBe(
      "LIVE · LOCAL · DIRECT",
    );
  });

  it("maps run profiles onto the four compute profiles", () => {
    expect(profileOf("local")).toBe("local");
    expect(profileOf("local_fast")).toBe("local");
    expect(profileOf("workstation")).toBe("workstation");
    expect(profileOf("fast")).toBe("fast");
    expect(profileOf("cloud")).toBe("cloud");
    expect(profileOf("sample")).toBeNull();
  });
});
