import { describe, expect, it } from "vitest";
import { agentNow, stageSentence } from "../../src/floor/agent-now";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import { stageLog } from "./stage-fixture";

// Design note 145 §2a (B145.8): a candidate is on trial while it is being measured, from its
// first block until its arm stops or the comparison is claimed, between blocks too; the words
// and the place agree. On the proof spec's own dry run.

describe("B145.8 on trial between blocks", () => {
  const log = stageLog("proof-dry-run");
  const at = (type: string, nth = 1) => {
    let seen = 0;
    return log.findIndex((e) => e.payload.type === type && ++seen === nth);
  };
  const subject = "kai";

  it("B145.8 a candidate is on trial from its first block until its arm stops", () => {
    // After the first block was played and before the second started.
    const between = log.slice(0, at("ComparisonBlockPlayed") + 1);
    const now = agentNow(between, DEFAULT_VOCABULARY).get(subject);
    expect(now?.state).toBe("on_trial");
    expect(now?.place).toBe("workshop");
    expect(now?.words).toMatch(/block 1 of \d+ played/);
    const caption = stageSentence(
      between,
      agentNow(between, DEFAULT_VOCABULARY),
      DEFAULT_VOCABULARY,
    );
    expect(caption).not.toContain("at its desk");
    // The arm stopped: on trial no more.
    const stopped = log.slice(0, at("ComparisonArmStopped") + 1);
    expect(agentNow(stopped, DEFAULT_VOCABULARY).get(subject)?.state).not.toBe("on_trial");
    expect(agentNow(log, DEFAULT_VOCABULARY).get(subject)?.state).not.toBe("on_trial");
  });
});
