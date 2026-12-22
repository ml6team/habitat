// Design note 146 §2, §4, §5 (B146.2, B146.3, B146.9): the process line, the case files and
// trays, the name tags, the bubble and the honesty label, as the pure functions give them to
// the page. Binds web/features/146-view.feature and 146-floor-plan.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { compileArt, readSources } from "../../scripts/art.ts";
import type { Envelope, OrganisationView, RunInfo } from "../../src/domain/types";
import { agentNow } from "../../src/floor/agent-now";
import type { AgentNow } from "../../src/floor/contract";
import { TILE } from "../../src/map/atlas";
import { casesOf } from "../../src/map/cases";
import { environmentOf, vocabularyFor } from "../../src/map/environment";
import { floorPlan, zoneOfDepartment, zoneOfPerson } from "../../src/map/floor-plan";
import { honestyOf } from "../../src/map/honesty";
import { bubbleOf, tagsOf } from "../../src/map/overlay";
import { caseDraws, DEPTH, LINE, legFills } from "../../src/map/picture";
import { route } from "../../src/map/route";
import { sceneFrom } from "../../src/map/scene";

const WEB = join(__dirname, "..", "..");
const META = compileArt(readSources(join(WEB, "art"))).meta;
const log: Envelope[] = readFileSync(
  join(WEB, "..", "fixtures", "back-office", "events.jsonl"),
  "utf8",
)
  .split("\n")
  .filter((line) => line.trim() !== "")
  .map((line) => JSON.parse(line) as Envelope);
const view = JSON.parse(
  readFileSync(join(WEB, "tests", "fixtures", "map", "back-office.organisation.json"), "utf8"),
) as OrganisationView;
const env = environmentOf(view);
const plan = floorPlan(env);
const vocabulary = vocabularyFor(view);
const names = new Map([
  ["mira", "Mira"],
  ["odo", "Odo"],
  ["pell", "Pell"],
]);

function at(seq: number) {
  const prefix = log.filter((e) => e.seq <= seq);
  const now = agentNow(prefix, vocabulary);
  const scene = sceneFrom(plan, env, now);
  return { prefix, now, scene, cases: casesOf(prefix, env) };
}

describe("B146.9 the process line is painted along the trunk and up each spur", () => {
  const payment = env.processes.find((p) => p.id === "payment_release");
  if (!payment) throw new Error("the fixture has a payment process");
  const legs = route(plan, payment);

  it("paints each leg five pixels wide through the middle of its tiles, an edge darker", () => {
    const first = legs[0];
    if (!first) throw new Error("the process has a first leg");
    const fills = legFills(first, { colours: LINE.agent, dashed: false }, 0);
    const trunk = plan.aisle.trunk * TILE + TILE / 2;
    const along = fills.filter((f) => f.h <= 4 && f.w > 5);
    expect(along.map((f) => [f.y, f.h, f.colour])).toEqual([
      [trunk - 2, 4, LINE.agent[0]],
      [trunk + 2, 1, LINE.agent[1]],
    ]);
    const stop = zoneOfDepartment(plan, "ledger_office")?.stop;
    const spur = fills.filter((f) => f.w <= 4 && f.h > 5);
    expect(spur[0]?.x).toBe((stop?.x ?? 0) * TILE + TILE / 2 - 2);
    expect(Math.min(...spur.map((f) => f.y))).toBeLessThanOrEqual((stop?.y ?? 0) * TILE + TILE / 2);
    for (const fill of fills) {
      expect(fill.depth).toBeGreaterThanOrEqual(DEPTH.line);
      expect(fill.depth).toBeLessThan(DEPTH.sky);
    }
  });

  it("gives a person's step its own colour, and a step on trial a dashed line", () => {
    const person = legs.find((leg) => leg.kind === "person");
    if (!person) throw new Error("the process has a person's step");
    const fills = legFills(person, { colours: LINE.person, dashed: false }, 1);
    expect(new Set(fills.map((f) => f.colour))).toEqual(new Set(LINE.person));
    const dashed = legFills(person, { colours: LINE.change, dashed: true }, 1);
    expect(dashed.length).toBeGreaterThan(fills.length);
    const painted = (list: typeof fills) =>
      list.filter((f) => f.colour === list[0]?.colour).reduce((sum, f) => sum + f.w * f.h, 0);
    expect(painted(dashed)).toBeLessThan(painted(fills));
  });
});

describe("A case is a yellow file: in a tray, on a desk (note 146 §4)", () => {
  const files = (seq: number) => {
    const { cases, scene } = at(seq);
    return caseDraws(plan, cases, scene.figures, META);
  };
  const trays = (seq: number) =>
    Object.fromEntries(
      files(seq)
        .filter((d) => d.sprite === "tray")
        .map((d) => [
          `${d.x / TILE},${Math.round((d.y + (META.sprites.tray?.origin[1] ?? 0)) / TILE)}`,
          d.frame,
        ]),
    );

  it("fills a department's tray while a case waits in it, and empties it when it is taken", () => {
    const ledger = zoneOfDepartment(plan, "ledger_office")?.tray;
    const key = `${ledger?.x},${ledger?.y}`;
    expect(trays(0)[key]).toBe("empty");
    expect(trays(1)[key]).toBe("default");
    expect(trays(2)[key]).toBe("empty");
    // One tray per department and one at the entrance, always painted.
    expect(Object.keys(trays(0))).toHaveLength(env.departments.length + 1);
  });

  it("lays the file on the desk of the agent working the case", () => {
    expect(files(1).filter((d) => d.sprite === "case-file")).toHaveLength(0);
    const working = files(2).filter((d) => d.sprite === "case-file");
    expect(working).toHaveLength(1);
    const seat = zoneOfDepartment(plan, "ledger_office")?.seats.find(
      (s) => s.occupant?.id === "mira",
    );
    expect(working[0]).toMatchObject({
      x: ((seat?.tile.x ?? 0) - 1) * TILE + 2,
      y: ((seat?.tile.y ?? 0) - 1) * TILE - 9,
    });
    // Done and handed on: no file lies on that desk.
    expect(files(4).filter((d) => d.sprite === "case-file")).toHaveLength(0);
  });

  it("lays a case a person is asked about on that person's desk", () => {
    const waiting = files(53).filter((d) => d.sprite === "case-file");
    expect(waiting).toHaveLength(1);
    const desk = zoneOfPerson(plan, "controller")?.seats[0];
    expect(waiting[0]?.x).toBe(((desk?.tile.x ?? 0) - 1) * TILE + 34);
    for (const draw of files(53)) {
      expect(
        META.sprites[draw.sprite]?.frames[draw.frame],
        `${draw.sprite} ${draw.frame}`,
      ).toBeDefined();
    }
  });
});

describe("Name tags and the bubble of the agent in focus (note 146 §4)", () => {
  it("names an agent as the record does, and a person by the environment's word for the role", () => {
    const { scene } = at(53);
    const tags = tagsOf(scene.figures, env, names);
    expect(Object.fromEntries(tags.map((t) => [t.id, [t.kind, t.name]]))).toEqual({
      mira: ["agent", "Mira"],
      odo: ["agent", "Odo"],
      pell: ["agent", "Pell"],
      controller: ["person", "Controller"],
    });
    // An agent the record does not name is named by its id, capitalised.
    expect(tagsOf(scene.figures, env, new Map()).find((t) => t.id === "odo")?.name).toBe("Odo");
  });

  it("puts a tag over a figure's head, and under an agent that stands at a person's desk", () => {
    const { scene } = at(53);
    const tags = tagsOf(scene.figures, env, names);
    const mira = scene.figures.find((f) => f.id === "mira");
    const pell = scene.figures.find((f) => f.id === "pell");
    expect(tags.find((t) => t.id === "mira")).toMatchObject({
      x: ((mira?.tile.x ?? 0) + 0.5) * TILE,
      below: false,
    });
    expect(tags.find((t) => t.id === "mira")?.y).toBeLessThan((mira?.tile.y ?? 0) * TILE);
    expect(tags.find((t) => t.id === "pell")?.below).toBe(true);
    expect(tags.find((t) => t.id === "pell")?.y).toBeGreaterThan((pell?.tile.y ?? 0) * TILE);
  });

  it("gives only the agent in focus a bubble, in plain words, naming the person asked", () => {
    const { scene, now } = at(53);
    expect(bubbleOf(scene.figures, now, env, null, plan.width)).toBeNull();
    expect(bubbleOf(scene.figures, now, env, "controller", plan.width)).toBeNull();
    const pell = bubbleOf(scene.figures, now, env, "pell", plan.width);
    expect(pell?.text).toBe("Waiting for the controller: Release the payment batch");
    expect(pell?.text).not.toMatch(/\byou\b/);
    // Studied, an agent says so without naming a lab runner or a layer.
    const studied = new Map([
      [
        "mira",
        {
          ...(now.get("mira") as AgentNow),
          state: "studied" as const,
          words: "The lab runner is writing its context change",
        },
      ],
    ]);
    const inLab = sceneFrom(plan, env, studied);
    expect(bubbleOf(inLab.figures, studied, env, "mira", plan.width)?.text).toBe(
      "The lab studies what I got wrong",
    );
    // The bubble opens towards the middle of the floor.
    expect(pell?.side).toBe("left");
    const working = at(2);
    const mira = bubbleOf(working.scene.figures, working.now, env, "mira", plan.width);
    expect(mira).toMatchObject({ text: "Working on a document", side: "right" });
    // An agent that is free at its desk has nothing to say.
    expect(bubbleOf(working.scene.figures, working.now, env, "odo", plan.width)).toBeNull();
  });
});

describe("B146.14 a trial on the floor: two tags, the same case on both benches", () => {
  it("tags the two figures the old way and the new way, and lays a file on each bench", () => {
    // After the first block started, Mira is on trial.
    const { scene, cases, now } = at(44);
    expect(now.get("mira")?.state).toBe("on_trial");
    const tags = tagsOf(scene.figures, env, names);
    expect(tags.filter((t) => t.id.startsWith("mira")).map((t) => t.name)).toEqual([
      "Mira, the old way",
      "Mira, the new way",
    ]);
    const files = caseDraws(plan, cases, scene.figures, META).filter(
      (d) => d.sprite === "case-file",
    );
    const benches = plan.zones.find((z) => z.kind === "lab")?.seats ?? [];
    expect(files.map((d) => d.x)).toEqual(benches.map((s) => (s.tile.x - 1) * TILE + 2));
    // The two tags and the band say it: the agent on trial has no bubble.
    expect(bubbleOf(scene.figures, now, env, "mira", plan.width)).toBeNull();
  });

  it("clears the benches when the trial has ended", () => {
    const { scene, cases, now } = at(53);
    expect(now.get("mira")?.state).not.toBe("on_trial");
    expect(scene.figures.filter((f) => f.agent === "mira")).toHaveLength(1);
    const lab = plan.zones.find((z) => z.kind === "lab");
    const files = caseDraws(plan, cases, scene.figures, META).filter(
      (d) => d.sprite === "case-file",
    );
    for (const file of files) {
      expect(
        lab?.seats.some(
          (s) => (s.tile.x - 1) * TILE + 2 === file.x && (s.tile.y - 1) * TILE - 9 === file.y,
        ),
      ).toBe(false);
    }
  });
});

describe("B146.3 a sample or synthetic run says so in words; no profile's name is shown", () => {
  const run = (mode: "replay" | "live", profile: string): RunInfo =>
    ({
      mode,
      running: false,
      events: 0,
      head: "",
      run: { profile, run_id: "r", seed: 0, workspace: "w" },
    }) as RunInfo;

  it("labels a sample and a synthetic run, and leaves a recorded or live run unlabelled", () => {
    expect(honestyOf(run("replay", "sample"), log)).toEqual({
      mode: "Replay",
      label: "Sample run. Its verdicts are made up.",
    });
    expect(honestyOf(run("replay", "synthetic"), log).label).toBe(
      "Synthetic run. Its verdicts are made up.",
    );
    expect(honestyOf(run("replay", "workstation_fast"), [])).toEqual({
      mode: "Replay",
      label: null,
    });
    expect(honestyOf(run("live", "local"), [])).toEqual({ mode: "Live", label: null });
  });

  it("labels a day played from a table of scores or by the synthetic executor", () => {
    const day = (executor: string): Envelope =>
      ({
        ...(log[0] as Envelope),
        payload: { type: "DayStarted", executor },
      }) as unknown as Envelope;
    expect(honestyOf(run("replay", "local"), [day("matrix")]).label).toBe(
      "Simulated day. Outcomes come from a table of scores.",
    );
    expect(honestyOf(run("replay", "local"), [day("synthetic")]).label).toMatch(/^Synthetic run/);
    for (const profile of ["sample", "synthetic", "local", "workstation_fast"]) {
      const label = honestyOf(run("replay", profile), log).label ?? "";
      expect(label.toLowerCase()).not.toContain("workstation");
      expect(label).not.toMatch(/local|profile/i);
    }
  });
});
