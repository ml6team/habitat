// Design note 147 §2 (B147.4, B147.6, B147.10, B147.11): Experiment, pure, from the recorded
// response of note 150 §6 and from responses built here for what it lacks. Binds
// web/features/147-experiment.feature.
import { describe, expect, it } from "vitest";
import {
  AS_FOUND,
  DISAGREES,
  experimentOf,
  FRESH,
  headlineOf,
  PLAYED_AGAIN,
} from "../../src/workbench/experiment";
import { markRow } from "../../src/workbench/marks";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

type View = Schemas["ExperimentView"];
const view = recorded<View>("experiment");
const { names } = setting("commerce-demo", view);

function tally(right: number, of: number, cases = of): Schemas["Tally"] {
  return { right, of, cases_right: 0, cases };
}

function marks(steps: Schemas["CaseMarks"]["steps"][], fresh = false): Schemas["Marks"] {
  const flat = steps.flat();
  return {
    fresh,
    tally: tally(flat.filter((s) => s === "right").length, flat.length, steps.length),
    cases: steps.map((s, index) => ({
      run: "r",
      case: `c${index}`,
      outcome: s.every((o) => o === "right") ? "right" : "wrong",
      steps: s,
    })),
  };
}

function withHeadline(change: Partial<View["headline"]>, base: View = view): View {
  const changed = copy(base);
  // Note 154 §5: the counts by rule follow the test's own adoptions (every one more right)
  // unless it names them, so a headline never mixes the fixture's counts with its own.
  const adopted = change.changes_adopted ?? changed.headline.changes_adopted;
  changed.headline = { ...changed.headline, more_right: adopted, faster: 0, ...change };
  return changed;
}

describe("B147.6 the headline never says it learned when it did not", () => {
  it("says nothing was adopted, and not that it learned", () => {
    const none = withHeadline({ changes_adopted: 0, learned: false });
    for (const loop of none.loops) {
      loop.verdict = "no_better";
      for (const change of loop.changes) change.outcome = "not_adopted";
    }
    const made = experimentOf(none, names);
    expect(made.headline).toMatch(/^Nothing was adopted\. /);
    expect(made.headline.toLowerCase()).not.toContain("learned");
    expect(made.loops.every((l) => l.changes[0] === "Nothing adopted.")).toBe(true);
  });

  it("names both counts when a change was adopted and no more end right", () => {
    const down = withHeadline({
      changes_adopted: 3,
      learned: false,
      now: tally(1, 7, 3),
      baseline: tally(4, 7, 3),
    });
    expect(headlineOf(down, names)).toBe(
      "It adopted 3 changes. 1 of 7 steps in 3 cases ends right, down from 4.",
    );
    const same = withHeadline({
      changes_adopted: 1,
      learned: false,
      now: tally(4, 7, 3),
      baseline: tally(4, 7, 3),
    });
    expect(headlineOf(same, names)).toBe(
      "It adopted 1 change. 4 of 7 steps in 3 cases end right, the same as at the baseline condition.",
    );
    // The recorded experiment adopted changes: whatever its counts, the rule holds.
    const recordedLine = headlineOf(view, names);
    const { now, baseline } = view.headline;
    expect(recordedLine.includes("It learned")).toBe(
      view.headline.learned && now.right > baseline.right,
    );
  });

  it("says it learned only when a change was adopted and more end right", () => {
    const learned = withHeadline({
      changes_adopted: 2,
      learned: true,
      now: tally(16, 20),
      baseline: tally(9, 20),
    });
    expect(headlineOf(learned, names)).toBe("It learned. 16 of 20 cases now end right, up from 9.");
    // A response that says "learned" with no more right is not believed.
    const not = withHeadline({
      changes_adopted: 2,
      learned: true,
      now: tally(9, 20),
      baseline: tally(9, 20),
    });
    expect(headlineOf(not, names)).not.toContain("learned");
    // Nor is "learned" with nothing adopted.
    const none = withHeadline({
      changes_adopted: 0,
      learned: true,
      now: tally(16, 20),
      baseline: tally(9, 20),
    });
    expect(headlineOf(none, names)).toBe(
      "Nothing was adopted. 16 of 20 cases end right, up from 9.",
    );
  });

  it("gives a loop that ended no better or not settled the same row, the verdict in words", () => {
    const changed = copy(view);
    const [first, second] = changed.loops;
    if (!first || !second) throw new Error("the recorded experiment has under two loops");
    first.verdict = "no_better";
    second.verdict = "not_settled";
    second.old_way = null;
    second.new_way = null;
    second.as_found = marks([["right", "wrong"]]);
    const made = experimentOf(changed, names);
    const rows = made.loops.filter((l) => l.loop === first.loop || l.loop === second.loop);
    expect(rows.map((l) => l.verdict.chip).sort()).toEqual(["No better", "Not settled"]);
    for (const row of rows) {
      expect(row.name).toMatch(/^Learning loop \d+$/);
      expect(row.rows.length).toBeGreaterThan(0);
      expect(row.verdict.reason).toMatch(/^(No better|Not settled): right at \d+ of \d+ asks/);
    }
  });
});

describe("B147.10 the learning loops", () => {
  const made = experimentOf(view, names, "e");

  it("lists them newest first, named Learning loop n", () => {
    const numbers = made.loops.map((l) => l.loop);
    expect(numbers).toEqual([...numbers].sort((a, b) => b - a));
    expect(made.loops.map((l) => l.name)).toEqual(numbers.map((n) => `Learning loop ${n}`));
  });

  it("gives a loop that adopted two rows over the same cases, played again", () => {
    const adopted = view.loops.filter((l) => l.old_way && l.new_way);
    expect(adopted.length).toBeGreaterThan(0);
    for (const row of adopted) {
      const shown = made.loops.find((l) => l.loop === row.loop);
      expect(shown?.rows.map((r) => r.label)).toEqual(["The old way", "The new way"]);
      expect(shown?.rowsNote).toBe(PLAYED_AGAIN);
      expect(shown?.rows.map((r) => r.groups.length)).toEqual([
        row.old_way?.cases.length,
        row.new_way?.cases.length,
      ]);
    }
  });

  it("gives a loop that adopted nothing one row, the cases as it found them", () => {
    const found = view.loops.filter((l) => l.as_found);
    expect(found.length).toBeGreaterThan(0);
    for (const row of found) {
      const shown = made.loops.find((l) => l.loop === row.loop);
      expect(shown?.rows).toHaveLength(1);
      expect(shown?.rowsNote).toBe(AS_FOUND);
    }
  });

  it("makes each row's marks and count the response's, a mark per step, grouped by case", () => {
    for (const row of view.loops) {
      const shown = made.loops.find((l) => l.loop === row.loop);
      const given = [row.old_way, row.new_way, row.as_found].filter((m) => m != null);
      expect(shown?.rows).toHaveLength(given.length);
      for (const [index, marksOf] of given.entries()) {
        const line = shown?.rows[index];
        expect(line?.groups.map((g) => g.steps.map((s) => s.outcome))).toEqual(
          marksOf.cases.map((c) => c.steps),
        );
        expect(line?.right).toBe(
          marksOf.cases.flatMap((c) => c.steps).filter((s) => s === "right").length,
        );
        expect(line?.counts).toBe(`${line?.right} right`);
      }
    }
  });

  it("labels no learning loop's row fresh; only a proof run's", () => {
    expect(made.loops.map((l) => l.rowsNote)).not.toContain(FRESH);
    const withProof = copy(view);
    // A loop's marks marked fresh by mistake are still not called fresh.
    const loop = withProof.loops.find((l) => l.as_found);
    if (loop?.as_found) loop.as_found.fresh = true;
    withProof.proofs = [
      {
        run: "cmp",
        agent: "dev",
        what: "instructions",
        verdict: "graduated",
        old_way: marks([["right"], ["wrong"]], true),
        new_way: marks([["right"], ["right"]], true),
      },
    ];
    const shown = experimentOf(withProof, names);
    expect(shown.loops.map((l) => l.rowsNote)).not.toContain(FRESH);
    expect(shown.proofs).toHaveLength(1);
    expect(shown.proofs[0]).toMatchObject({ name: "Proof run", rowsNote: FRESH });
    expect(shown.proofs[0]?.verdict.chip).toBe("Graduated");
    expect(shown.proofs[0]?.rows.map((r) => r.counts)).toEqual(["1 right", "2 right"]);
  });

  it("makes the chart's points the rows' counts, oldest first, an adopted loop a filled dot", () => {
    const chart = made.chart;
    expect(chart?.points.map((p) => p.label)).toEqual([
      "Baseline",
      ...[...view.loops]
        .map((l) => l.loop)
        .sort((a, b) => a - b)
        .map(String),
    ]);
    expect(chart?.points[0]?.right).toBe(made.baseline?.row.right);
    for (const row of made.loops) {
      const point = chart?.points.find((p) => p.label === String(row.loop));
      expect(point?.right).toBe(row.rows.at(-1)?.right);
      expect(point?.filled).toBe(row.verdict.kind === "adopted");
    }
    expect(chart?.points[0]?.filled).toBe(true);
  });

  it("ends with the baseline condition: the process as declared, its cases, one row of marks", () => {
    expect(made.baseline?.name).toBe("Baseline condition");
    expect(made.baseline?.row.groups).toHaveLength(view.baseline?.marks.cases.length ?? -1);
    expect(made.baseline?.detail).toContain(`${view.baseline?.marks.tally.cases} cases`);
    expect(made.baseline?.casesHref).toContain("in=");
  });

  it("carries with each verdict the measurement that decided it, and says when the marks disagree", () => {
    for (const row of view.loops) {
      const shown = made.loops.find((l) => l.loop === row.loop);
      if (row.reason) {
        expect(shown?.verdict.reason).toContain(
          `right at ${row.reason.right_after} of ${row.reason.asks} asks where it failed`,
        );
        expect(shown?.verdict.reason).toContain(String(row.reason.right_before));
      }
      if (row.verdict === "adopted" && row.disagrees)
        expect(shown?.verdict.disagrees).toBe(DISAGREES);
      if (row.verdict !== "adopted") expect(shown?.verdict.disagrees).toBeNull();
    }
  });

  it("names who adopted: a role, the loop's rule, or nobody on an older loop", () => {
    const changed = copy(view);
    const adopted = changed.loops.filter((l) => l.verdict === "adopted");
    const [a, b, c] = adopted;
    if (!a || !b || !c) throw new Error("the recorded experiment has under three adoptions");
    a.adopted_by = { by: "person", name: "controller" };
    b.adopted_by = { by: "rule", name: "screen" };
    c.adopted_by = null;
    const shown = experimentOf(changed, names);
    const chip = (loop: number) => shown.loops.find((l) => l.loop === loop)?.verdict.chip;
    expect(chip(a.loop)).toBe("Adopted by the controller");
    expect(chip(b.loop)).toBe("Adopted by the screen's rule");
    expect(chip(c.loop)).toBe("Adopted");
  });

  it("says what was changed and for whom, a layer as what it changes", () => {
    const row = view.loops.find((l) => l.changes.some((c) => c.outcome === "adopted"));
    const shown = made.loops.find((l) => l.loop === row?.loop);
    expect(shown?.changed).toMatch(
      /^Changed: \w+'s (model|instructions|tools)|^Changed: the process/,
    );
    expect(shown?.changed).toContain(`${row?.agent_name}, ${names.department(row?.department)}`);
    expect(shown?.casesHref).toBe(`/cases?experiment=e&in=${row?.run}`);
    expect(shown?.mapHref).toBe(`/map?agent=${row?.agent}`);
  });
});

describe("B147.4 a sealed measurement is counts only", () => {
  it("shows a row with a tally and no cases as counts, with nothing to link", () => {
    const sealed: Schemas["Marks"] = { fresh: true, tally: tally(12, 20), cases: [] };
    const row = markRow("The new way", sealed);
    expect(row).toMatchObject({ countsOnly: true, counts: "12 of 20 right", groups: [] });
  });
});

describe("B147.11 what changed for people", () => {
  it("is absent without two verification maps", () => {
    const none = copy(view);
    none.people = null;
    expect(experimentOf(none, names).people).toBeNull();
  });

  it("gives the recorded experiment's two counts, which has both maps", () => {
    const people = view.people;
    expect(people).not.toBeNull();
    const kinds = (n: number) => `${n} ${n === 1 ? "kind" : "kinds"} of step`;
    expect(experimentOf(view, names).people).toContain(
      `asked at ${kinds(people?.asked_now ?? 0)} now, against ${people?.asked_baseline} at the baseline condition.`,
    );
  });

  it("names where a person is asked now against the baseline condition, with both counts", () => {
    const changed = copy(view);
    changed.people = { asked_baseline: 5, asked_now: 3, changed: ["Cancel an order", "Refund"] };
    expect(experimentOf(changed, names).people).toBe(
      "The person is asked at 3 kinds of step now, against 5 at the baseline condition. Changed: Cancel an order; Refund.",
    );
    const controller = setting("back-office").names;
    changed.people = { asked_baseline: 2, asked_now: 1, changed: [] };
    expect(experimentOf(changed, controller).people).toBe(
      "The controller is asked at 1 kind of step now, against 2 at the baseline condition.",
    );
  });
});
