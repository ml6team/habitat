// Design note 147 §6 (B147.1, B147.19 to B147.21): Decisions, pure. The recorded responses
// hold no request, so each is built here from the typed shape. Binds
// web/features/147-decisions.feature.
import { describe, expect, it } from "vitest";
import {
  answerOf,
  decisionsOf,
  headlineOf,
  NOT_MEASURED,
  neededOf,
} from "../../src/workbench/decisions";
import { requestRow } from "../e2e/workbench";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

const experiment = recorded<Schemas["ExperimentView"]>("experiment");
const { names } = setting("commerce-demo", experiment);
const controller = setting("back-office").names;
const LIVE = { live: true, experiment, experimentId: null, zone: "UTC" };

function view(requests: Schemas["RequestRow"][], enabled = true): Schemas["RequestsView"] {
  return { enabled, run: enabled ? "the-run" : null, requests };
}

const HANDED = requestRow({ seq: 53, note: "Release the payment batch" });
const CHANGE = requestRow({
  seq: 60,
  reason: "supervised_gate",
  route: "gate",
  layer: "context",
  subject: { id: "d-1", kind: "decision" },
});

describe("B147.19 what waits is one card per open request", () => {
  it("counts the cards in the headline, for the person's role", () => {
    const made = decisionsOf(view([HANDED, CHANGE]), LIVE, controller);
    expect(made.cards).toHaveLength(2);
    expect(made.headline).toBe("Two things wait for the controller.");
    expect(decisionsOf(view([HANDED]), LIVE, controller).headline).toBe(
      "One thing waits for the controller.",
    );
    expect(decisionsOf(view([]), LIVE, names).headline).toBe("Nothing waits for the person.");
    expect(headlineOf(14, controller)).toBe("14 things wait for the controller.");
  });

  it("gives a case handed to a person its question, who asks, since when, and its actions", () => {
    const [card] = decisionsOf(view([HANDED]), LIVE, names).cards;
    expect(card).toMatchObject({
      seq: 53,
      kind: "case",
      agent: "dev",
      question: "Release the payment batch",
      who: "Dev, Airline · waiting since 19 Nov, 14:02",
      reason: "Dev handed this case to the person.",
      labels: ["Approve", "Refuse"],
    });
    expect(card?.link).toEqual({ words: "Open the case", href: "/cases?run=the-run&case=case-1" });
    expect(answerOf(HANDED, true)).toEqual({ kind: "review", verdict: "ok", note: "" });
    expect(answerOf(HANDED, false)).toEqual({ kind: "review", verdict: "rework", note: "" });
  });

  it("gives a change to adopt its sentence, Adopt and Refuse, and a link to the cases", () => {
    const [card] = decisionsOf(view([CHANGE]), LIVE, names).cards;
    expect(card).toMatchObject({
      kind: "change",
      question: "Adopt the change to Dev's instructions?",
      labels: ["Adopt", "Refuse"],
      link: { words: "See the cases", href: "/cases?agent=dev" },
    });
    expect(answerOf(CHANGE, true)).toEqual({ kind: "approve", reason: "" });
    expect(answerOf(CHANGE, false)).toEqual({ kind: "decline", reason: "" });
    // A layer never reads as its id.
    expect(card?.question).not.toMatch(/context|harness|prompt/);
  });

  it("shows the two rows of marks when the newest loop is that agent's and holds both ways", () => {
    const both = copy(experiment);
    const newest = [...both.loops].sort((a, b) => b.loop - a.loop)[0];
    const adopted = both.loops.find((l) => l.old_way && l.new_way);
    if (!newest || !adopted) throw new Error("the recorded experiment lacks an adopting loop");
    newest.old_way = adopted.old_way ?? null;
    newest.new_way = adopted.new_way ?? null;
    const request = { ...CHANGE, agent: newest.agent };
    const [card] = decisionsOf(view([request]), { ...LIVE, experiment: both }, names).cards;
    expect(card?.rows.map((r) => r.label)).toEqual(["The old way", "The new way"]);
    // Another agent's change shows none: the rows would be of somebody else's cases.
    const [other] = decisionsOf(
      view([{ ...CHANGE, agent: "somebody" }]),
      { ...LIVE, experiment: both },
      names,
    ).cards;
    expect(other?.rows).toEqual([]);
  });

  it("moves an answered request to Decided before, newest first, the person as a role", () => {
    const answered = requestRow({
      seq: 40,
      state: "answered",
      answer: "review",
      verdict: "ok",
      answered_by: "human",
      answerer: "Sam Example",
      closed_at: "2026-11-19T11:40:00Z",
      closed_seq: 45,
      note: "Refund of 610 on a case",
    });
    const adopted = {
      ...CHANGE,
      seq: 41,
      state: "answered" as const,
      answer: "approve",
      answered_by: "simulated_person" as const,
      answerer: "Sam Example",
      closed_at: "2026-11-19T14:02:00Z",
      closed_seq: 50,
    };
    const made = decisionsOf(view([answered, adopted, HANDED]), LIVE, controller);
    expect(made.cards.map((c) => c.seq)).toEqual([53]);
    expect(made.decided).toEqual([
      {
        seq: 41,
        when: "19 Nov, 14:02",
        what: "Adopt the change to Dev's instructions?",
        who: "A simulated controller",
        decision: "Adopted",
      },
      {
        seq: 40,
        when: "19 Nov, 11:40",
        what: "Refund of 610 on a case",
        who: "The controller",
        decision: "Approved",
      },
    ]);
    // Nobody's own name is on the page, whatever the record holds.
    expect(JSON.stringify(made)).not.toContain("Sam");
  });

  it("words each answer: refused, sent back, withdrawn", () => {
    const of = (change: Partial<Schemas["RequestRow"]>) =>
      decisionsOf(view([requestRow({ seq: 1, state: "answered", ...change })]), LIVE, names)
        .decided[0]?.decision;
    expect(of({ answer: "decline", reason: "guard_hold" })).toBe("Refused");
    expect(of({ answer: "review", verdict: "rework" })).toBe("Refused: sent back");
    expect(of({ state: "withdrawn" })).toBe("Withdrawn, not answered");
    expect(of({ answer: "approve" })).toBe("Approved");
  });
});

describe("B147.1 a replay offers no action", () => {
  it("shows the cards with no labels and says why", () => {
    const made = decisionsOf(view([HANDED, CHANGE], false), { ...LIVE, live: false }, names);
    expect(made.cards.map((c) => c.labels)).toEqual([null, null]);
    expect(made.run).toBeNull();
    expect(made.note).toBe("This is a replay: nothing can be answered here.");
  });

  it("offers none on a live control that takes no answers", () => {
    const made = decisionsOf(view([HANDED], false), LIVE, names);
    expect(made.cards[0]?.labels).toBeNull();
    expect(made.note).toBe("This control takes no answers: it runs without a decisions token.");
  });
});

describe("B147.20 a plugin's approval and an alarm are listed and not answered", () => {
  it("lists them in the queue with no action and no link", () => {
    const plugin = requestRow({
      seq: 70,
      reason: "plugin_approval",
      route: "plugins",
      agent: null,
      department: null,
      subject: { id: "p-1", kind: "plugin" },
    });
    const alarm = requestRow({
      seq: 71,
      reason: "alarm",
      route: "alarms",
      agent: null,
      department: null,
      subject: { id: "a-1", kind: "alarm" },
    });
    const made = decisionsOf(view([plugin, alarm, HANDED]), LIVE, names);
    expect(made.headline).toBe("Three things wait for the person.");
    expect(made.cards.map((c) => [c.kind, c.labels, c.link])).toEqual([
      ["case", ["Approve", "Refuse"], expect.anything()],
      ["listed", null, null],
      ["listed", null, null],
    ]);
    expect(made.cards[1]?.reason).toContain("on the command line, not here");
    expect(answerOf(plugin, true)).toBeNull();
    expect(answerOf(alarm, true)).toBeNull();
  });
});

describe("B147.2 a hand-off's question never holds the log's ids", () => {
  it("says the log's own sentence in the page's words, and keeps a question a person wrote", () => {
    const logged = [
      requestRow({ seq: 1, note: "dev handed task 49 in airline to a person" }),
      requestRow({ seq: 2, note: "gus handed task 91~pd7572f96 in retail to a person" }),
      requestRow({ seq: 3, note: "Release the payment batch" }),
    ];
    const made = decisionsOf(view(logged), LIVE, names);
    expect(made.cards.map((card) => card.question)).toEqual([
      "Dev hands a case to the person",
      "Dev hands a case to the person",
      "Release the payment batch",
    ]);
  });
});

describe("B147.21 where a person is needed", () => {
  const change = recorded<Schemas["VerificationChange"]>("verification");

  it("has one row per kind of step, its check at the baseline condition and now", () => {
    const rows = neededOf(change, names);
    expect(rows).toHaveLength(change.rows.length);
    for (const [index, row] of rows.entries()) {
      const from = change.rows[index];
      expect(row.kind).toBe(from?.title);
      expect(row.department).toBe(names.department(from?.department));
      expect(row.changed).toBe(from?.changed);
    }
  });

  it("says each check in words, and marks a row whose check changed", () => {
    const rows = neededOf(
      {
        baseline_run: "b",
        now_run: "n",
        rows: [
          {
            department: "airline",
            kind: "read",
            title: "Look something up",
            check_baseline: "none",
            check_now: "none",
            changed: false,
          },
          {
            department: "airline",
            kind: "irreversible_write",
            title: "Cancel",
            check_baseline: "person",
            check_now: "judge",
            changed: true,
          },
          {
            department: "airline",
            kind: "hand_over",
            title: "",
            check_baseline: null,
            check_now: "programmatic",
            changed: true,
          },
        ],
      },
      names,
    );
    expect(rows.map((r) => [r.kind, r.baseline, r.now, r.changed])).toEqual([
      ["Look something up", "nothing", "nothing", false],
      ["Cancel", "a person", "a judge", true],
      ["hand over", NOT_MEASURED, "a programmatic check", true],
    ]);
  });

  it("is empty without a verification map", () => {
    expect(neededOf(null, names)).toEqual([]);
  });
});
