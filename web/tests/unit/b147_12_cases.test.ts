// Design note 147 §3 (B147.7, B147.8, B147.12 to B147.14, B147.24): Cases, pure, from the
// recorded responses of note 150 §6 and from responses built here for what they lack. Binds
// web/features/147-cases.feature.
import { describe, expect, it } from "vitest";
import { actionWords, CANNOT_BE_UNDONE, mainArguments } from "../../src/workbench/action";
import { caseDetailOf, caseListOf, defaultCase } from "../../src/workbench/cases";
import { markRow } from "../../src/workbench/marks";
import { marked } from "../../src/workbench/words";
import { copy, recorded, type Schemas, setting } from "./workbench-fixture";

const page = recorded<Schemas["CasesPage"]>("cases");
const detail = recorded<Schemas["CaseDetail"]>("case");
const { names } = setting();
const NOWHERE = { experiment: null, list: {}, picked: null };

function row(change: Partial<Schemas["CaseListRow"]>): Schemas["CaseListRow"] {
  const first = page.cases[0];
  if (!first) throw new Error("the recorded cases are empty");
  return { ...copy(first), ...change };
}

describe("B147.7 a case that was not verified is never shown as right", () => {
  it("shows the ring and the words in a list", () => {
    const rows = [row({ case: "a", outcome: "not_verified", why: "" })];
    const list = caseListOf(page, rows, NOWHERE, names);
    expect(list.items[0]?.outcome).toMatchObject({
      mark: "hollow_circle",
      word: "not verified",
      short: "not verified",
    });
    expect(list.items[0]?.why).toBe("ended not verified");
  });

  it("shows it in a path", () => {
    const changed = copy(detail);
    const step = changed.steps[0];
    if (!step) throw new Error("the recorded case has no step");
    step.outcome = "not_verified";
    expect(caseDetailOf(changed, names).path[0]?.outcome).toMatchObject({
      mark: "hollow_circle",
      word: "not verified",
    });
  });

  it("counts it in no row of marks as right", () => {
    const marks: Schemas["Marks"] = {
      fresh: false,
      // A tally that counted it as right would be wrong: the row counts its own marks.
      tally: { right: 3, of: 3, cases_right: 1, cases: 2 },
      cases: [
        { run: "r", case: "a", outcome: "not_verified", steps: ["right", "not_verified"] },
        { run: "r", case: "b", outcome: "right", steps: ["right"] },
      ],
    };
    const made = markRow("The new way", marks);
    expect(made.right).toBe(2);
    expect(made.counts).toBe("2 right");
    expect(made.groups[0]?.steps.map((s) => s.mark)).toEqual(["tick", "hollow_circle"]);
  });

  it("gives each of the four outcomes the map's shape and word", () => {
    expect(
      (["right", "wrong", "not_verified", "to_person"] as const).map((o) => [
        marked(o).mark,
        marked(o).word,
      ]),
    ).toEqual([
      ["tick", "verified right"],
      ["cross", "verified wrong"],
      ["hollow_circle", "not verified"],
      ["moving_file", "handed to a person"],
    ]);
  });
});

describe("B147.8 a tool the policy does not name", () => {
  it("reads as its own name and its arguments, and makes no claim", () => {
    const words = actionWords({
      tool: "issue_refund",
      title: null,
      arguments: { order: "4417", amount: 240 },
      undoable: null,
      failed: false,
    });
    expect(words.line).toBe("issue_refund: 4417, 240");
    expect(words.named).toBe(false);
    expect(words.cannotBeUndone).toBe(false);
  });

  it("makes no claim even when a kind came with no title", () => {
    expect(actionWords({ tool: "issue_refund", title: "", undoable: false }).cannotBeUndone).toBe(
      false,
    );
  });
});

describe("B147.24 a tool the policy names", () => {
  it("reads as its title and its main arguments", () => {
    const words = actionWords({
      tool: "cancel_reservation",
      title: "Cancel the whole reservation",
      arguments: { reservation_id: "5BGGWZ" },
      undoable: false,
    });
    expect(words.line).toBe("Cancel the whole reservation: 5BGGWZ");
    expect(words.cannotBeUndone).toBe(true);
    expect(CANNOT_BE_UNDONE).toBe("cannot be undone");
  });

  it("says a call cannot be undone exactly when its kind is an irreversible write", () => {
    const of = (undoable: boolean | null) =>
      actionWords({ tool: "t", title: "Look something up", undoable }).cannotBeUndone;
    expect([of(false), of(true), of(null)]).toEqual([true, false, false]);
  });

  it("names the plain arguments in the order recorded, three at most, a long one cut", () => {
    expect(mainArguments({ a: "x", list: [1, 2], b: 2, c: true, d: "more" })).toBe("x, 2, true");
    expect(mainArguments({ note: "n".repeat(80) })).toHaveLength(48);
    expect(mainArguments(null)).toBe("");
    expect(actionWords({ tool: "t", title: "Look something up" }).line).toBe("Look something up");
  });

  it("holds for every action of the recorded case", () => {
    const lines = [...(detail.decided?.lines ?? []), ...(detail.other_way?.lines ?? [])].filter(
      (line) => line.kind === "action",
    );
    expect(lines.length).toBeGreaterThan(0);
    for (const line of lines) {
      const words = actionWords(line);
      expect(words.line.startsWith(line.title ?? line.tool ?? "")).toBe(true);
      expect(words.cannotBeUndone).toBe(line.title != null && line.undoable === false);
    }
  });
});

describe("B147.12 the list and its filters", () => {
  it("keeps the order control serves, newest first, and carries the log's counts", () => {
    const list = caseListOf(page, page.cases, NOWHERE, names);
    expect(list.items.map((item) => item.key.case)).toEqual(page.cases.map((c) => c.case));
    const finished = page.cases.map((c) => c.finished_at ?? "");
    expect([...finished].sort().reverse()).toEqual(finished);
    expect(list.filters.map((f) => [f.filter, f.count])).toEqual([
      ["all", page.counts.all],
      ["wrong", page.counts.wrong],
      ["not_verified", page.counts.not_verified],
      ["to_person", page.counts.to_person],
    ]);
    expect(list.filters.map((f) => f.word)).toEqual([
      `All ${page.counts.all}`,
      `Wrong ${page.counts.wrong}`,
      `Not verified ${page.counts.not_verified}`,
      `To a person ${page.counts.to_person}`,
    ]);
    expect(list.filters.filter((f) => f.current).map((f) => f.filter)).toEqual(["all"]);
  });

  it("names each case by the environment's word, its number and its title", () => {
    const first = page.cases[0];
    const item = caseListOf(page, page.cases, NOWHERE, names).items[0];
    expect(item?.number).toBe(`Case ${first?.number}`);
    expect(item?.title).toBe(first?.title);
    expect(item?.outcome.outcome).toBe(first?.outcome);
  });

  it("keeps the list a case was picked from in its address", () => {
    const list = caseListOf(
      page,
      page.cases,
      { experiment: "e", list: { scope: "r1", filter: "wrong" }, picked: null },
      names,
    );
    expect(list.filters.find((f) => f.filter === "to_person")?.href).toBe(
      "/cases?experiment=e&in=r1&filter=to_person",
    );
    expect(list.filters.find((f) => f.filter === "all")?.href).toBe("/cases?experiment=e&in=r1");
    expect(list.items[0]?.href).toContain("in=r1&filter=wrong&run=");
    expect(list.filters.filter((f) => f.current).map((f) => f.filter)).toEqual(["wrong"]);
  });

  it("shows the newest wrong case when none is picked, else the newest", () => {
    const rows = [
      row({ case: "a", outcome: "right" }),
      row({ case: "b", outcome: "wrong" }),
      row({ case: "c", outcome: "wrong" }),
    ];
    expect(defaultCase(rows)?.case).toBe("b");
    expect(defaultCase([row({ case: "a", outcome: "right" })])?.case).toBe("a");
    expect(defaultCase([])).toBeNull();
    const list = caseListOf(page, rows, NOWHERE, names);
    expect(list.items.filter((item) => item.picked).map((item) => item.key.case)).toEqual(["b"]);
    const picked = caseListOf(page, rows, { ...NOWHERE, picked: { run: null, case: "c" } }, names);
    expect(picked.items.filter((item) => item.picked).map((item) => item.key.case)).toEqual(["c"]);
  });

  it("says so when a filter holds nothing", () => {
    const list = caseListOf(page, [], { ...NOWHERE, list: { filter: "not_verified" } }, names);
    expect(list.empty).toBe("No case here ended not verified.");
  });
});

describe("B147.13 the picked case's path", () => {
  const view = caseDetailOf(detail, names);

  it("lists the process's steps in order with who did each and each step's outcome", () => {
    expect(view.path.map((step) => step.step)).toEqual(
      [...detail.steps].map((s) => s.step).sort((a, b) => a - b),
    );
    for (const [index, step] of view.path.entries()) {
      const from = detail.steps[index];
      expect(step.who).toBe(names.agent(from?.agent));
      expect(step.department).toBe(names.department(from?.department));
      expect(step.outcome?.outcome).toBe(from?.outcome);
      expect(step.did).toBe(from?.did);
    }
    // The department reads as the environment names it, never as its id.
    expect(view.path.map((s) => s.department)).not.toContain(detail.steps[0]?.department);
  });

  it("marks the step that decided a wrong outcome, and no other", () => {
    expect(view.path.filter((step) => step.decided).map((step) => step.step)).toEqual(
      detail.steps.filter((s) => s.decided).map((s) => s.step),
    );
    expect(view.path.filter((step) => step.decided)).toHaveLength(1);
    expect(view.did?.heading).toBe(`What ${view.path.find((s) => s.decided)?.who} did`);
    expect(view.why?.heading).toBe("Why it is wrong");
  });

  it("shows a person's step as the role, with no trace of its own", () => {
    const changed = copy(detail);
    changed.steps.push({
      step: 2,
      department: "desk",
      agent: null,
      person: true,
      outcome: "to_person",
      decided: false,
      episode: null,
      did: "was asked to decide",
      recorded: false,
    });
    const last = caseDetailOf(changed, names).path.at(-1);
    expect(last?.who).toBe("The person");
    expect(last?.agent).toBeNull();
    expect(last?.traceHref).toBeNull();
    expect(last?.outcome?.mark).toBe("moving_file");
  });

  it("says in the header how it was played, and points at its trace and the map", () => {
    expect(view.number).toBe(`Case ${detail.row.number}`);
    expect(view.played).toBe(`Learning loop ${detail.row.loop}, the new way`);
    const trace = new URL(view.traceHref, "http://habitat.test");
    expect(trace.pathname).toBe("/trace");
    expect(Object.fromEntries(trace.searchParams)).toEqual({
      run: detail.row.run,
      case: detail.row.case,
    });
    const map = new URL(view.mapHref, "http://habitat.test");
    expect(map.pathname).toBe("/map");
    expect(Object.fromEntries(map.searchParams)).toEqual({ case: detail.row.case });
  });

  it("puts what the agent did in order, a message as said and an action in plain words", () => {
    const lines = view.did?.lines ?? [];
    expect(lines.map((l) => l.kind)).toEqual(detail.decided?.lines.map((l) => l.kind));
    const said = lines.find((l) => l.kind === "received");
    expect(said && said.kind !== "action" ? said.label : "").toBe("From the customer");
    const sent = lines.find((l) => l.kind === "sent");
    expect(sent && sent.kind !== "action" ? sent.label : "").toBe("To the customer");
  });
});

describe("B147.14 the same case, the other way", () => {
  it("shows the other way's actions at the same step and its outcome", () => {
    const view = caseDetailOf(detail, names);
    expect(view.otherWay?.heading).toBe("The old way, same case");
    expect(view.otherWay?.outcome.outcome).toBe(detail.other_way?.outcome);
    expect(view.otherWay?.lines).toHaveLength(detail.other_way?.lines.length ?? -1);
    const other = new URL(view.otherWay?.href ?? "", "http://habitat.test");
    expect(Object.fromEntries(other.searchParams)).toEqual({
      run: detail.other_way?.run,
      case: detail.other_way?.case,
    });
  });

  it("names the other arm by how it was played", () => {
    const changed = copy(detail);
    if (!changed.other_way) throw new Error("the recorded case has no other way");
    changed.other_way.played_as = "new";
    expect(caseDetailOf(changed, names).otherWay?.heading).toBe("The new way, same case");
  });

  it("shows none for a case played one way, and nothing to explain for a right one", () => {
    const one = copy(detail);
    one.other_way = null;
    one.decided = null;
    one.row.outcome = "right";
    const view = caseDetailOf(one, names);
    expect(view.otherWay).toBeNull();
    expect(view.did).toBeNull();
    expect(view.why).toBeNull();
  });
});
