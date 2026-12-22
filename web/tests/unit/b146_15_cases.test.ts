// Design note 146 §2 and §5 (B146.4, B146.10, B146.15, B146.16): cases, the board, the strip's
// marks and the band's sentence, from the log. Binds web/features/146-view.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Envelope, OrganisationView } from "../../src/domain/types";
import { agentNow } from "../../src/floor/agent-now";
import { boardOf, casesOf, focusOf, type MapCase } from "../../src/map/cases";
import { environmentOf, vocabularyFor } from "../../src/map/environment";
import { floorPlan } from "../../src/map/floor-plan";
import { sentenceOf } from "../../src/map/sentence";
import { signsOf, stripOf } from "../../src/map/strip";
import { stageLog } from "./stage-fixture";

const WEB = join(__dirname, "..", "..");
const REPO = join(WEB, "..");
const log: Envelope[] = readFileSync(join(REPO, "fixtures", "back-office", "events.jsonl"), "utf8")
  .split("\n")
  .filter((line) => line.trim() !== "")
  .map((line) => JSON.parse(line) as Envelope);
const view = JSON.parse(
  readFileSync(join(WEB, "tests", "fixtures", "map", "back-office.organisation.json"), "utf8"),
) as OrganisationView;
const env = environmentOf(view);
const plan = floorPlan(env);
const vocabulary = vocabularyFor(view);

/** The log up to and including the event with this sequence number. */
function upTo(seq: number): Envelope[] {
  return log.filter((e) => e.seq <= seq);
}

function find(cases: readonly MapCase[], id: string): MapCase {
  const found = cases.find((c) => c.id === id);
  if (!found) throw new Error(`no case ${id} among ${cases.map((c) => c.id).join(", ")}`);
  return found;
}

describe("A case is one piece of work on its way through a process", () => {
  it("joins a process's steps into one case, in the order they happened", () => {
    const cases = casesOf(log, env);
    // 3 invoices and 2 change requests of two steps each, and one payment.
    expect(cases.map((c) => c.id)).toEqual([
      "invoice_match:1",
      "invoice_match:2",
      "invoice_match:3",
      "change_request:1",
      "change_request:2",
      "payment_release:1",
    ]);
    const first = find(cases, "invoice_match:1");
    expect(first.process).toBe("invoice_match");
    expect(first.steps.map((s) => [s.index, s.department, s.agent, s.status])).toEqual([
      [0, "ledger_office", "mira", "done"],
      [1, "ledger_office", "pell", "done"],
    ]);
    expect(first.finished).toBe(true);
    const across = find(cases, "change_request:1");
    expect(across.steps.map((s) => s.department)).toEqual(["yard_office", "ledger_office"]);
  });

  it("follows a case as it is queued, worked and handed on", () => {
    const queued = find(casesOf(upTo(1), env), "invoice_match:1");
    expect(queued.steps.map((s) => s.status)).toEqual(["queued"]);
    expect(queued.finished).toBe(false);
    expect(queued.at).toEqual({ department: "ledger_office", agent: null, person: null });
    const working = find(casesOf(upTo(2), env), "invoice_match:1");
    expect(working.steps.map((s) => s.status)).toEqual(["working"]);
    expect(working.at).toEqual({ department: "ledger_office", agent: "mira", person: null });
    // Its first step is done and the next has not started: it is on its way, not finished.
    const between = find(casesOf(upTo(4), env), "invoice_match:1");
    expect(between.steps.map((s) => s.status)).toEqual(["done"]);
    expect(between.finished).toBe(false);
    expect(find(casesOf(upTo(7), env), "invoice_match:1").finished).toBe(true);
  });

  it("marks a case a person was asked about as handed to that person", () => {
    const payment = find(casesOf(log, env), "payment_release:1");
    expect(payment.outcome).toBe("handed_to_person");
    expect(payment.at).toEqual({ department: null, agent: null, person: env.people[0]?.id });
    expect(payment.finished).toBe(false);
    expect(payment.request).toBe(53);
    // Before the request it had left its first step and was on its way.
    expect(find(casesOf(upTo(39), env), "payment_release:1").outcome).toBeNull();
  });

  it("keeps a task that belongs to no process as a case of its own", () => {
    const bare = environmentOf({ ...view, processes: [] });
    const cases = casesOf(log, bare);
    expect(cases.length).toBe(11);
    expect(find(cases, "invoice_match:1/0").steps).toHaveLength(1);
    expect(find(cases, "invoice_match:1/0").process).toBe("ledger_office");
    expect(find(cases, "invoice_match:1/0").finished).toBe(true);
  });
});

describe("B146.4 a case that was not verified is never shown as right", () => {
  it("gives a completed, never graded step the outcome not verified, whatever it reported", () => {
    // The back office has no grader: every step reports `passed` and none is graded.
    const cases = casesOf(log, env);
    for (const c of cases.filter((x) => x.finished)) expect(c.outcome).toBe("not_verified");
    const board = boardOf(log, env);
    expect(board.kind).toBe("trial");
    const before = boardOf(upTo(39), env);
    if (before.kind !== "cases") throw new Error("no trial yet");
    expect(before.cells.every((cell) => cell.outcome === "not_verified")).toBe(true);
    expect(
      before.cells.every((cell) => cell.word === "not verified" && cell.mark === "hollow_circle"),
    ).toBe(true);
    expect(before.counts).toEqual({ right: 0, wrong: 0, notVerified: 5 });
  });

  it("reads a grade as the verdict: pass right, fail and tamper wrong, ungradable not verified", () => {
    const graded = (episode: string, outcome: string): Envelope =>
      ({
        ...(log[2] as Envelope),
        seq: 1000,
        payload: {
          type: "EpisodeGraded",
          agent: "pell",
          department: "ledger_office",
          task_id: episode.split("#")[0],
          episode_id: episode,
          outcome,
          basis: [],
          checks: [],
          reported: [],
          governed: true,
          termination: "",
          trajectory: "",
        },
      }) as unknown as Envelope;
    const withGrades = [
      ...upTo(39),
      graded("invoice_match:1/1#0", "pass"),
      graded("invoice_match:2/1#0", "fail"),
      graded("invoice_match:3/1#0", "ungradable"),
      graded("change_request:1/1#0", "tamper"),
    ];
    const cases = casesOf(withGrades, env);
    expect(find(cases, "invoice_match:1").outcome).toBe("verified_right");
    expect(find(cases, "invoice_match:2").outcome).toBe("verified_wrong");
    expect(find(cases, "invoice_match:3").outcome).toBe("not_verified");
    expect(find(cases, "change_request:1").outcome).toBe("verified_wrong");
    const board = boardOf(withGrades, env);
    if (board.kind !== "cases") throw new Error("no trial yet");
    expect(board.counts).toEqual({ right: 1, wrong: 2, notVerified: 2 });
    expect(board.cells.map((cell) => cell.mark)).toEqual([
      "tick",
      "cross",
      "hollow_circle",
      "cross",
      "hollow_circle",
    ]);
  });
});

describe("B146.16 with no trial the board shows the last 20 finished cases", () => {
  it("lists them newest last, with counts over the cases shown", () => {
    const board = boardOf(upTo(39), env);
    if (board.kind !== "cases") throw new Error("no trial yet");
    expect(board.cells.map((cell) => cell.id)).toEqual([
      "invoice_match:1",
      "invoice_match:2",
      "invoice_match:3",
      "change_request:1",
      "change_request:2",
    ]);
    expect(board.size).toBe(20);
    const { right, wrong, notVerified } = board.counts;
    expect(right + wrong + notVerified).toBe(
      board.cells.filter((c) => c.outcome !== "handed_to_person").length,
    );
  });

  it("keeps only the last 20 of more", () => {
    // 30 one-step cases, each queued, started and completed.
    const many: Envelope[] = [log[0] as Envelope];
    for (let n = 0; n < 30; n++) {
      for (const source of [log[5], log[6], log[7]] as Envelope[]) {
        const payload = JSON.parse(
          JSON.stringify(source.payload).replaceAll("invoice_match:1/1", `solo:${n}`),
        ) as Envelope["payload"];
        many.push({ ...source, seq: many.length, payload });
      }
    }
    const board = boardOf(many, env);
    if (board.kind !== "cases") throw new Error("no trial");
    expect(board.cells).toHaveLength(20);
    expect(board.cells[0]?.id).toBe("solo:10");
    expect(board.cells.at(-1)?.id).toBe("solo:29");
    expect(board.counts.notVerified).toBe(20);
  });

  it("shows a case handed to a person with its own mark, outside the three counts", () => {
    const answered = log.filter(
      (e) => e.seq !== 51 && e.seq !== 52 && (e.seq < 40 || e.seq === 53),
    );
    const board = boardOf(answered, env);
    if (board.kind !== "cases") throw new Error("no trial in this prefix");
    expect(board.cells.at(-1)).toMatchObject({
      id: "payment_release:1",
      outcome: "handed_to_person",
      mark: "moving_file",
    });
    expect(board.counts).toEqual({ right: 0, wrong: 0, notVerified: 5 });
  });
});

describe("B146.15 during a trial the board has two rows over the same cases", () => {
  it("has no rows before a block starts and two from the first block on", () => {
    expect(boardOf(upTo(43), env).kind).toBe("cases");
    const started = boardOf(upTo(44), env);
    if (started.kind !== "trial") throw new Error("a block started");
    expect(started.old.cells).toHaveLength(0);
    expect(started.fresh.cells).toHaveLength(0);
    expect(started.size).toBe(started.blocks * started.perBlock);
  });

  it("gains each finished block's cases in both rows, with the log's counts of right", () => {
    for (const seq of [45, 47, 53]) {
      const prefix = upTo(seq);
      const board = boardOf(prefix, env);
      if (board.kind !== "trial") throw new Error("on trial");
      const pairs = prefix.flatMap((e) =>
        e.payload.type === "ComparisonBlockPlayed" ? e.payload.pairs : [],
      );
      expect(board.old.cells.map((c) => c.id)).toEqual(pairs.map((p) => p.task_id));
      expect(board.fresh.cells.map((c) => c.id)).toEqual(pairs.map((p) => p.task_id));
      expect(board.old.right).toBe(pairs.filter((p) => p.condition_passed).length);
      expect(board.fresh.right).toBe(pairs.filter((p) => p.candidate_passed).length);
      expect(board.old.cells.map((c) => c.outcome === "verified_right")).toEqual(
        pairs.map((p) => p.condition_passed),
      );
      expect(board.decided).toBe(pairs.length);
      expect(board.size).toBeGreaterThanOrEqual(pairs.length);
    }
  });

  it("holds for the stage's recorded trials, and shows an unverified episode as not verified", () => {
    for (const run of ["graduated", "futility", "cap"] as const) {
      const recorded = stageLog(run);
      const view2 = environmentOf({
        environments: [],
        departments: [],
        processes: [],
        scenarios: [],
      } as unknown as OrganisationView);
      const board = boardOf(recorded, view2);
      if (board.kind !== "trial") throw new Error(`${run} is a trial`);
      const pairs = recorded.flatMap((e) =>
        e.payload.type === "ComparisonBlockPlayed" ? e.payload.pairs : [],
      );
      expect(board.decided).toBe(pairs.length);
      expect(board.old.cells).toHaveLength(pairs.length);
      const rights = board.old.cells.filter((c) => c.outcome === "verified_right").length;
      expect(board.old.right).toBe(rights);
      expect(rights).toBeLessThanOrEqual(pairs.filter((p) => p.condition_passed).length);
    }
  });
});

describe("B146.10 the strip and the signs follow the case in focus", () => {
  it("puts the case that last moved in focus, and a picked one over it", () => {
    expect(focusOf(casesOf(upTo(0), env), null)).toBeNull();
    expect(focusOf(casesOf(upTo(2), env), null)?.id).toBe("invoice_match:1");
    expect(focusOf(casesOf(upTo(30), env), null)?.id).toBe("change_request:2");
    const all = casesOf(log, env);
    expect(focusOf(all, null)?.id).toBe("payment_release:1");
    expect(focusOf(all, { case: "invoice_match:2" })?.id).toBe("invoice_match:2");
    // An agent's pick is the case it last worked; a station's, the latest case at that zone.
    expect(focusOf(all, { agent: "odo" })?.id).toBe("change_request:2");
    expect(focusOf(all, { zone: "department:yard_office" })?.id).toBe("change_request:2");
    expect(focusOf(all, { case: "no-such" })?.id).toBe("payment_release:1");
  });

  it("marks finished steps done, the current step now, the rest to come", () => {
    // The payment: Pell's step is done, the controller's is now, Odo's is to come.
    const cases = casesOf(log, env);
    const strip = stripOf(env, focusOf(cases, null));
    expect(strip.process?.id).toBe("payment_release");
    expect(strip.stations.map((s) => [s.number, s.state])).toEqual([
      [1, "done"],
      [2, "now"],
      [3, "to_come"],
    ]);
    // A case being worked: its step is now.
    const working = stripOf(env, focusOf(casesOf(upTo(27), env), null));
    expect(working.process?.id).toBe("change_request");
    expect(working.stations.map((s) => s.state)).toEqual(["done", "now"]);
    // Queued at its first step: that step is now.
    expect(stripOf(env, focusOf(casesOf(upTo(1), env), null)).stations.map((s) => s.state)).toEqual(
      ["now", "to_come"],
    );
    // Finished: every step done.
    expect(stripOf(env, focusOf(casesOf(upTo(7), env), null)).stations.map((s) => s.state)).toEqual(
      ["done", "done"],
    );
  });

  it("shows the environment's first process, every step to come, with no case", () => {
    const strip = stripOf(env, null);
    expect(strip.process?.id).toBe(env.processes[0]?.id);
    expect(strip.stations.every((s) => s.state === "to_come")).toBe(true);
    expect(stripOf(env, null, "change_request").process?.id).toBe("change_request");
  });

  it("gives each step's zone a sign with the same number and mark, other zones their name", () => {
    const strip = stripOf(env, focusOf(casesOf(log, env), null));
    const signs = signsOf(plan, env, strip);
    expect(signs.map((s) => s.zone)).toEqual(plan.zones.map((z) => z.id));
    const sign = (zone: string) => signs.find((s) => s.zone === zone);
    expect(sign("department:ledger_office")).toMatchObject({
      name: "Ledger",
      numbers: [1],
      state: "done",
      kind: "department",
    });
    expect(sign("person:controller")).toMatchObject({
      name: "The controller's desk",
      numbers: [2],
      state: "now",
      kind: "person",
    });
    expect(sign("department:yard_office")).toMatchObject({ numbers: [3], state: "to_come" });
    expect(sign("lab")).toMatchObject({ name: "Lab", numbers: [], state: "place" });
    // B146.14: while a trial is on, the lab's sign says so.
    expect(signsOf(plan, env, strip, { trial: true }).find((s) => s.zone === "lab")?.state).toBe(
      "trial",
    );
    expect(sign("lounge")).toMatchObject({ name: "Lounge", numbers: [], state: "place" });
    // Two steps in one zone share its sign; the sign shows the step that is not done yet.
    const invoice = stripOf(env, focusOf(casesOf(upTo(6), env), null));
    expect(
      signsOf(plan, env, invoice).find((s) => s.zone === "department:ledger_office"),
    ).toMatchObject({
      numbers: [1, 2],
      state: "now",
    });
    expect(
      signsOf(plan, env, invoice).find((s) => s.zone === "department:yard_office"),
    ).toMatchObject({
      numbers: [],
      state: "place",
    });
    // A person's desk is named for the role: an environment declares no person by name.
    expect(signsOf(plan, env, strip).find((s) => s.kind === "person")?.name).toBe(
      "The controller's desk",
    );
  });
});

describe("The sentence says what is happening in at most 14 words", () => {
  const INTERNAL = /held_out|#new|#old|\bprompt\b|\bseq\b|sha256|exp-|synthetic|\d{4,}/;
  const names = new Map([
    ["mira", "Mira"],
    ["odo", "Odo"],
    ["pell", "Pell"],
  ]);

  it("holds over every prefix of the back office's log and the stage's runs", () => {
    const logs: [string, Envelope[], typeof env][] = [["back office", log, env]];
    for (const run of ["graduated", "futility", "cap"] as const) {
      logs.push([
        run,
        stageLog(run),
        environmentOf({
          environments: [],
          departments: [],
          processes: [],
          scenarios: [],
        } as unknown as OrganisationView),
      ]);
    }
    for (const [label, events, environment] of logs) {
      for (let end = 0; end <= events.length; end += label === "back office" ? 1 : 7) {
        const prefix = events.slice(0, end);
        const said = sentenceOf(
          prefix,
          environment,
          agentNow(prefix, vocabulary),
          vocabulary,
          names,
        );
        const words = said.sentence.split(/\s+/).filter(Boolean);
        expect(words.length, `${label} after ${end}: ${said.sentence}`).toBeLessThanOrEqual(14);
        expect(words.length, `${label} after ${end}`).toBeGreaterThan(1);
        expect(said.sentence, `${label} after ${end}`).not.toMatch(INTERNAL);
        expect(said.sentence).toMatch(/[.?]$/);
      }
    }
  });

  it("says who waits for whom, what is on trial, and what is being worked", () => {
    const say = (seq: number) =>
      sentenceOf(upTo(seq), env, agentNow(upTo(seq), vocabulary), vocabulary, names);
    expect(say(53).sentence).toBe("Pell waits for the controller.");
    expect(say(53).waiting.map((w) => [w.agent, w.what, w.request])).toEqual([
      ["pell", "Release the payment batch", 53],
    ]);
    expect(say(51).sentence).toBe("Mira waits for the controller.");
    expect(say(51).waiting[0]?.what).toBe("Approve Mira's new context");
    expect(say(45).sentence).toBe(
      "Active lab: Mira's old and new way get the same fresh documents.",
    );
    expect(say(45).detail).toBe("3 of 12 decided");
    expect(say(49).sentence).toBe("Mira is graded where no learner can look.");
    expect(say(27).sentence).toBe("Mira is working on a document in Ledger.");
    expect(say(0).sentence).toBe("3 agents are at their desks. Nothing is waiting.");
  });
});

describe("A journey's visits are one case (note 146, step 4)", () => {
  const WEB = join(__dirname, "..", "..");
  const journeyLog = readFileSync(
    join(WEB, "tests", "fixtures", "journey-run", "events.jsonl"),
    "utf8",
  )
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
  const commerce = environmentOf(
    JSON.parse(
      readFileSync(
        join(WEB, "tests", "fixtures", "map", "commerce-demo.organisation.json"),
        "utf8",
      ),
    ) as OrganisationView,
  );

  it("joins the visits of each journey into one case of its process, in order", () => {
    const found = casesOf(journeyLog, commerce);
    expect(found).toHaveLength(2);
    for (const one of found) {
      expect(one.process).toBe("shopping_trip");
      expect(one.steps.map((s) => [s.index, s.department, s.agent, s.status])).toEqual([
        [0, "retail", "gus", "done"],
        [1, "airline", "dev", "done"],
      ]);
      expect(one.finished).toBe(true);
    }
    // A journey passes only when every visit passed.
    expect(found.map((c) => c.outcome)).toEqual(["verified_right", "verified_wrong"]);
    expect(found[1]?.steps.map((s) => s.outcome)).toEqual(["verified_right", "verified_wrong"]);
  });

  it("makes no case of the customer's own agent's episode", () => {
    const found = casesOf(journeyLog, commerce);
    expect(found.some((c) => c.steps.some((s) => s.department === "commerce"))).toBe(false);
    const board = boardOf(journeyLog, commerce);
    expect(board.kind).toBe("cases");
    if (board.kind === "cases") expect(board.cells).toHaveLength(2);
  });

  it("shows a journey on its way at the visit it has reached", () => {
    // Through the first journey's first visit, started and not yet completed.
    const started = journeyLog.findIndex(
      (e) => e.payload.type === "EpisodeStarted" && e.payload.department === "retail",
    );
    const [one] = casesOf(journeyLog.slice(0, started + 1), commerce);
    expect(one?.finished).toBe(false);
    expect(one?.steps.map((s) => s.status)).toEqual(["working"]);
    expect(one?.at).toEqual({ department: "retail", agent: "gus", person: null });
    const strip = stripOf(commerce, one ?? null);
    expect(strip.stations.map((s) => s.state)).toEqual(["now", "to_come"]);
  });

  it("keeps two journeys of the same id apart", () => {
    // A journey played again keeps its id, as a recorded baseline's journeys do.
    const again = JSON.parse(
      JSON.stringify(journeyLog).replaceAll("shopping_trip~j2", "shopping_trip~j1"),
    ) as Envelope[];
    expect(casesOf(again, commerce)).toHaveLength(2);
  });
});
