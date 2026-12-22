// Design note 163 §8 (B163.32): the desk's proposal card reads the report a person decides on.
import { describe, expect, it } from "vitest";
import type { AdaptersView } from "../../src/replay/adapters";
import { adapterPath } from "../../src/replay/adapters";
import { adapterCardsOf } from "../../src/workbench/adapters";

const VERSION = {
  adapter: "foundry-eval",
  version: 2,
  digest: "sha256:dd",
  saved_at: "2026-12-14T12:00:00Z",
  saved_by: "intake",
  source: "foundry-2026-11",
  report_digest: "sha256:ee",
  decided_by: null,
  reason: null,
  report: {
    passed: true,
    checks: { source: { passed: true, problems: [] }, sandbox: null },
    unread: [{ stream: "results", field: "properties.raw", fill: 0.25 }],
    shape: {
      cases: 12,
      spans_by_kind: { model: 30, tool: 8 },
      model_spans_with_tokens: 1,
      model_spans_with_messages: 0.5,
      tool_spans_with_arguments: null,
      evaluations: { "groundedness (judge)": 12 },
    },
  },
} as const;

const VIEW: AdaptersView = {
  environment: "habitat_export",
  adapters: [
    { ...VERSION, state: "proposed" },
    {
      ...VERSION,
      version: 1,
      digest: "sha256:cc",
      state: "refused",
      decided_by: "ada",
      reason: "drops tool results",
    },
    { ...VERSION, version: 3, digest: "sha256:ff", state: "tried", report: null },
  ],
};

describe("B163.32 the desk's proposal card", () => {
  const { cards, decided } = adapterCardsOf(VIEW);

  it("shows a proposed version with its checks, unread fields and shape", () => {
    expect(cards.map((c) => c.digest)).toEqual(["sha256:dd"]);
    const [card] = cards;
    expect(card?.title).toBe("Approve the adapter foundry-eval@2 for habitat_export?");
    expect(card?.checks).toEqual([{ name: "source", passed: true, problems: [] }]);
    expect(card?.unread).toEqual(["results: properties.raw (in 25%)"]);
    expect(card?.shape[0]).toBe("12 cases");
    expect(card?.shape).toContain("Tool spans with arguments: none");
  });

  it("lists what was decided with who and why, and not what was only tried", () => {
    expect(decided).toEqual([
      {
        digest: "sha256:cc",
        what: "foundry-eval@1",
        state: "Refused",
        who: "ada",
        reason: "drops tool results",
      },
    ]);
  });

  it("posts a decision to the version's own path", () => {
    expect(adapterPath("sha256:dd", "approve")).toBe("/api/adapters/sha256%3Add/approve");
  });
});
