// Design note 147 §5 (B147.17, B147.18, B147.25): Agent, pure, from the recorded response of
// note 150 §6 and from responses built here for what it lacks. Binds
// web/features/147-agent.feature.
import { describe, expect, it } from "vitest";
import { AGENT_NOW_ORDER } from "../../src/floor/contract";
import { agentPageOf, failureWords, NOT_LOCATED, nowWords } from "../../src/workbench/agent";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

type Detail = Schemas["AgentDetail"];
const detail = recorded<Detail>("agent");
const { names } = setting();
const controller = setting("back-office").names;

describe("B147.17 the card", () => {
  const view = agentPageOf(detail, names);

  it("says who the agent is, where it works and what it does there", () => {
    expect(view.name).toBe(detail.name);
    // The recorded agent's title is its department's name: it is said once.
    const department = names.department(detail.department);
    expect(detail.title).toBe(department);
    expect(view.role).toBe(department);
    const titled = agentPageOf({ ...detail, title: "Handles rebookings" }, names);
    expect(titled.role).toBe(`${department} · Handles rebookings`);
    expect(view.mapHref).toBe(`/map?agent=${detail.agent}`);
  });

  it("has a line each for its model, instructions and tools, equal to its configuration", () => {
    expect(view.lines.map((line) => line.label)).toEqual(["Model", "Instructions", "Tools"]);
    const [model, told, tools] = view.lines;
    expect(model?.value).toBe(detail.model ?? "not recorded");
    expect(told?.value).toContain(`${detail.instructions.length} line`);
    expect(tools?.value).toContain(`${detail.tools.length} tools`);
    expect(tools?.detail).toEqual(detail.tools.map((t) => t.title ?? t.tool));
    const irreversible = detail.tools.filter((t) => t.kind === "irreversible_write").length;
    expect(tools?.value).toContain(`${irreversible} that cannot be undone`);
  });

  it("names its model when the record has one, and a tool with no title by its own name", () => {
    const changed = copy(detail);
    changed.model = "a larger one";
    changed.tools = [{ tool: "issue_refund", title: null, kind: null }];
    const lines = agentPageOf(changed, names).lines;
    expect(lines[0]?.value).toBe("a larger one");
    expect(lines[2]).toMatchObject({ value: "1 tool", detail: ["issue_refund"] });
  });

  it("shows whom it asks only where the workspace declares a control for its role", () => {
    expect(detail.asks).toEqual([]);
    expect(view.lines.map((line) => line.label)).not.toContain("Asks a person");
    const asking = copy(detail);
    asking.asks = [{ role: "controller", actions: ["refund"], above: 100, unit: "EUR" }];
    expect(agentPageOf(asking, names).lines.at(-1)).toMatchObject({
      label: "Asks a person",
      value: "the controller, above 100 EUR (refund)",
    });
  });

  it("says what it is doing from agentNow's state, and nothing when no run is live", () => {
    expect(detail.now ?? null).toBeNull();
    expect(view.now).toBeNull();
    const working = copy(detail);
    working.now = { state: "working", run: "r1", case: "c#1" };
    const shown = agentPageOf(working, names).now;
    expect(shown?.state).toBe("working");
    expect(shown?.words).toBe("Working on a case");
    expect(shown?.traceHref).toBe("/trace?run=r1&case=c%231");
  });

  it("has words for each of agentNow's states, and never says trial", () => {
    const said = AGENT_NOW_ORDER.map((state) => nowWords(state, controller));
    expect(said).toEqual([
      "Waiting for the controller",
      "Being graded under seal",
      "In the active lab",
      "Being studied",
      // The environment's own word for a case.
      "Working on a document",
      "Set aside",
      "At its desk",
    ]);
    expect(said.join(" ").toLowerCase()).not.toContain("trial");
  });

  it("links to nothing of a case under seal", () => {
    const sealed = copy(detail);
    sealed.now = { state: "sealed", run: "r1", case: "c#1" };
    expect(agentPageOf(sealed, names).now?.traceHref).toBeNull();
  });
});

describe("B147.17 the headline and how it got here", () => {
  it("counts its last cases that ended right against the baseline condition", () => {
    const changed = copy(detail);
    changed.name = "Noor";
    changed.headline = {
      last: { right: 13, of: 20, cases_right: 13, cases: 20 },
      baseline: { right: 9, of: 20, cases_right: 9, cases: 20 },
    };
    expect(agentPageOf(changed, names).headline).toBe(
      "13 of Noor's last 20 cases ended right, up from 9 at the baseline condition.",
    );
    changed.headline.baseline = { right: 1, of: 3, cases_right: 0, cases: 3 };
    expect(agentPageOf(changed, names).headline).toBe(
      "13 of Noor's last 20 cases ended right, against 1 of 3 at the baseline condition.",
    );
    changed.headline.last = { right: 0, of: 0, cases_right: 0, cases: 0 };
    expect(agentPageOf(changed, names).headline).toBe("Noor has handled no case yet.");
  });

  it("lists its changes newest first, each adopted or not with its learning loop", () => {
    const view = agentPageOf(detail, names);
    expect(view.changes).toHaveLength(detail.changes.length);
    const loops = view.changes.map((c) =>
      c.kind === "start" ? 0 : Number(/Learning loop (\d+)/.exec(c.decided)?.[1]),
    );
    expect(loops).toEqual([...loops].sort((a, b) => b - a));
    for (const change of view.changes) {
      if (change.kind === "now") expect(change.decided).toMatch(/^Learning loop \d+ · adopted$/);
      if (change.kind === "tried")
        expect(change.decided).toMatch(/^Learning loop \d+ · not adopted$/);
      if (change.kind === "start") expect(change.decided).toBe("Baseline condition");
    }
    expect(view.changes.at(-1)?.mark).toBe("Start");
    expect(new Set(view.changes.map((c) => c.mark))).toEqual(new Set(["Now", "Tried", "Start"]));
  });

  it("puts a change served out of order where its loop belongs", () => {
    const changed = copy(detail);
    changed.changes = [
      { loop: null, what: "instructions", sentence: "As declared", mark: "start" },
      { loop: 1, what: "model", sentence: "A", mark: "now" },
      { loop: 3, what: "tools", sentence: "B", mark: "tried" },
    ];
    expect(agentPageOf(changed, names).changes.map((c) => c.sentence)).toEqual([
      "B",
      "A",
      "As declared",
    ]);
  });

  it("shows its last cases as marks, each a link to its case, and a link to them all", () => {
    const view = agentPageOf(detail, names, "e");
    expect(view.last.cells.map((c) => c.outcome.outcome)).toEqual(
      detail.last_cases.map((c) => c.outcome),
    );
    expect(view.last.heading).toBe(`Last ${detail.last_cases.length} cases`);
    expect(view.last.casesHref).toBe(`/cases?experiment=e&agent=${detail.agent}`);
    expect(view.last.cells[0]?.href).toContain("/cases?experiment=e&run=");
  });
});

describe("B147.18 what it is told", () => {
  it("marks the lines a change added with their learning loop, and no other", () => {
    const view = agentPageOf(detail, names);
    expect(view.told.map((line) => line.n)).toEqual(detail.instructions.map((line) => line.n));
    for (const [index, line] of view.told.entries()) {
      const from = detail.instructions[index];
      expect(line.text).toBe(from?.text);
      expect(line.added).toBe(
        from?.new_in_loop == null ? null : `New in learning loop ${from.new_in_loop}`,
      );
    }
    expect(view.told.some((line) => line.added !== null)).toBe(true);
    expect(view.told.some((line) => line.added === null)).toBe(true);
  });
});

describe("B147.25 where it still fails", () => {
  it("has one bar per located kind and tool, with its count, summing to its failed cases", () => {
    const view = agentPageOf(detail, names);
    const total = detail.failures.reduce((sum, f) => sum + f.count, 0) + detail.not_located;
    expect(view.failed).toBe(total);
    expect(view.failures.reduce((sum, bar) => sum + bar.count, 0)).toBe(total);
    for (const failure of detail.failures) {
      const label = failureWords(failure.kind, failure.title, failure.tool);
      expect(view.failures.find((bar) => bar.label === label)?.count).toBeGreaterThanOrEqual(
        failure.count,
      );
    }
    expect(Math.max(...view.failures.map((bar) => bar.share))).toBe(1);
  });

  it("says each kind in words, at its tool's title", () => {
    expect(failureWords("missing_write", "Book a reservation", "book_reservation")).toBe(
      "never made: Book a reservation",
    );
    expect(failureWords("wrong_write", "Cancel the whole reservation", "cancel_reservation")).toBe(
      "made wrongly: Cancel the whole reservation",
    );
    expect(failureWords("tool_error", null, "book_reservation")).toBe(
      "a tool error at book_reservation",
    );
    expect(failureWords("transfer", "Transfer the user", "transfer_to_human_agents")).toBe(
      "handed to a person",
    );
  });

  it("counts a failure with no location under not located, the last bar", () => {
    const changed = copy(detail);
    changed.not_located = 3;
    const view = agentPageOf(changed, names);
    expect(view.failures.at(-1)).toMatchObject({ label: NOT_LOCATED, count: 3 });
    expect(view.failed).toBe(detail.failures.reduce((sum, f) => sum + f.count, 0) + 3);
  });

  it("has no bar for an agent with no failed case", () => {
    const changed = copy(detail);
    changed.failures = [];
    changed.not_located = 0;
    const view = agentPageOf(changed, names);
    expect(view.failures).toEqual([]);
    expect(view.sub).toBeNull();
  });
});
