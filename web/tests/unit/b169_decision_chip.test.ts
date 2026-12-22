// Design note 169, part 9 (B169.31): a harness loop's row reads its result: the chip is its
// decision and its reason the decision's line, never the screen's count. Synthetic rows built
// from the recorded response's shape.
import { describe, expect, it } from "vitest";
import { experimentOf } from "../../src/workbench/experiment";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

type View = Schemas["ExperimentView"];
const view = recorded<View>("experiment");
const { names } = setting("commerce-demo", view);

describe("B169.31 a harness loop's chip reads its decision", () => {
  it("says who refused, with the decision's line as its reason and no screen count", () => {
    const changed = copy(view);
    const [first] = changed.loops;
    if (!first) throw new Error("the recorded experiment holds no loop");
    first.verdict = "no_better";
    first.decision = "Refused by the lab agent: the held-out reading did not reach the line";
    first.reason = { right_after: 9, right_before: 2, asks: 10 };
    const [loop] = experimentOf(changed, names).loops;
    expect(loop?.verdict.chip).toBe("Refused by the lab agent");
    expect(loop?.verdict.reason).toBe(
      "Refused by the lab agent: the held-out reading did not reach the line.",
    );
    expect(loop?.verdict.reason).not.toMatch(/asks/);
  });

  it("keeps a loop without a decision as before", () => {
    const changed = copy(view);
    const [first] = changed.loops;
    if (!first) throw new Error("the recorded experiment holds no loop");
    first.verdict = "no_better";
    delete first.decision;
    const [loop] = experimentOf(changed, names).loops;
    expect(loop?.verdict.chip).not.toBe("Refused by the lab agent");
  });
});
