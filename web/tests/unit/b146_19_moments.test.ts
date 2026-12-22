// Design note 146 §6 (B146.5, B146.19): a replay's key moments, their sentences, where each
// happens, and how long each holds. Binds web/features/146-replay.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Envelope, OrganisationView } from "../../src/domain/types";
import { agentNow } from "../../src/floor/agent-now";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import { boardOf } from "../../src/map/cases";
import { environmentOf, vocabularyFor } from "../../src/map/environment";
import { floorPlan } from "../../src/map/floor-plan";
import { positionOf, type Story, storyOf, timedStory } from "../../src/map/moments";
import { sceneFrom } from "../../src/map/scene";
import { namesOf } from "../../src/stage/beats";
import { type StageRun, stageLog } from "./stage-fixture";

const WEB = join(__dirname, "..", "..");
const backOffice: Envelope[] = readFileSync(
  join(WEB, "..", "fixtures", "back-office", "events.jsonl"),
  "utf8",
)
  .split("\n")
  .filter((line) => line.trim() !== "")
  .map((line) => JSON.parse(line) as Envelope);
const view = JSON.parse(
  readFileSync(join(WEB, "tests", "fixtures", "map", "back-office.organisation.json"), "utf8"),
) as OrganisationView;
const EMPTY = {
  environments: [],
  departments: [],
  processes: [],
  scenarios: [],
} as unknown as OrganisationView;

function staged(run: StageRun) {
  const log = stageLog(run);
  const names = namesOf(log);
  // A bare replay: no organisation is served, the floor is the run's own departments and agents.
  const environment = environmentOf(EMPTY, {
    departments: [...names.departments].map(([id, name]) => ({ id, name })),
    agents: [...agentNow(log, DEFAULT_VOCABULARY).values()].flatMap((n) =>
      n.department ? [{ id: n.agent, department: n.department }] : [],
    ),
  });
  return { log, environment, story: storyOf(log, environment, DEFAULT_VOCABULARY, names.agents) };
}

const office = {
  log: backOffice,
  environment: environmentOf(view),
  story: storyOf(backOffice, environmentOf(view), vocabularyFor(view), namesOf(backOffice).agents),
};

function words(text: string): number {
  return text.split(/\s+/).filter(Boolean).length;
}

describe("The key moments have plain names", () => {
  it("names a graduated run's moments, in order", () => {
    expect(staged("graduated").story.moments.map((m) => m.name)).toEqual([
      "The baseline",
      "A case fails",
      "A change is written",
      "Active lab",
      "The verdict",
      "The person decides",
    ]);
  });

  it("names the person who decides by the environment's word for the role", () => {
    expect(office.story.moments.at(-1)?.name).toBe("The controller decides");
  });

  it("has no moment for what a run does not have", () => {
    expect(staged("futility").story.moments.map((m) => m.kind)).toEqual([
      "baseline",
      "fails",
      "change",
      "trial",
      "verdict",
    ]);
    expect(storyOf([], office.environment, DEFAULT_VOCABULARY, new Map()).moments).toEqual([]);
  });

  it("keeps one moment for a trial however many blocks it plays", () => {
    const { story } = staged("cap");
    expect(story.moments.filter((m) => m.kind === "trial")).toHaveLength(1);
    expect(story.stops.filter((s) => story.moments[s.moment]?.kind === "trial")).toHaveLength(1);
  });
});

describe("B146.19 a replay stops at each key moment", () => {
  const all: [string, { log: Envelope[]; story: Story; environment: typeof office.environment }][] =
    [
      ["back office", office],
      ["graduated", staged("graduated")],
      ["futility", staged("futility")],
      ["cap", staged("cap")],
    ];

  it("gives every stop a sentence of at most 14 words that names no internals", () => {
    for (const [label, { story }] of all) {
      expect(story.stops.length, label).toBeGreaterThan(3);
      for (const stop of story.stops) {
        expect(words(stop.sentence), `${label}: ${stop.sentence}`).toBeLessThanOrEqual(14);
        expect(words(stop.sentence), `${label}: ${stop.sentence}`).toBeGreaterThan(2);
        expect(stop.sentence).not.toMatch(/block \d|\bprompt\b|#|\bseq\b|[0-9a-f]{12}/);
        expect(stop.sentence).toMatch(/\.$/);
      }
    }
  });

  it("holds each stop at least 4 seconds and a second per 3 words of its sentence", () => {
    for (const [label, { story }] of all) {
      for (const seconds of [60, 90, 300]) {
        const timed = timedStory(story, seconds);
        expect(timed.total, label).toBeGreaterThanOrEqual(seconds - 2);
        expect(timed.total, label).toBeLessThanOrEqual(seconds + 2);
        for (const slot of timed.slots) {
          const stop = story.stops[slot.beat];
          if (!stop) throw new Error("a slot has its stop");
          expect(slot.hold, `${label}: ${stop.sentence}`).toBeGreaterThanOrEqual(
            Math.max(4, words(stop.sentence) / 3) - 1e-9,
          );
        }
      }
      // A length too short for the holds is lengthened to the shortest that fits, never cut.
      const short = timedStory(story, 5);
      expect(short.total).toBeGreaterThan(5);
    }
  });

  it("applies the log in order between stops, and holds on each stop's own event", () => {
    for (const [label, { log, story }] of all) {
      const timed = timedStory(story, 90);
      let before = 0;
      for (let t = 0; t <= timed.total; t += 0.5) {
        const at = positionOf(log, story, timed, t);
        expect(at.applied, `${label} at ${t}`).toBeGreaterThanOrEqual(before);
        before = at.applied;
        expect(at.applied).toBeLessThanOrEqual(log.length);
      }
      for (const slot of timed.slots) {
        const stop = story.stops[slot.beat];
        const at = positionOf(log, story, timed, slot.at + slot.hold / 2);
        expect(at).toMatchObject({ stop: slot.beat, holding: true });
        // While it holds, the log is applied through the moment's own event, the last one's too.
        expect(at.applied, label).toBe(log.filter((e) => e.seq <= (stop?.start ?? 0)).length);
        expect(at.ended).toBe(false);
      }
      // After the last hold the whole log is shown.
      expect(positionOf(log, story, timed, timed.total + 10)).toMatchObject({
        stop: story.stops.length - 1,
        applied: log.length,
        ended: true,
      });
      // The same log, length and second give the same position.
      expect(positionOf(log, story, timedStory(story, 90), 33.3)).toEqual(
        positionOf(log, story, timed, 33.3),
      );
    }
  });

  it("puts the camera where each moment happens", () => {
    const { story, environment } = office;
    const plan = floorPlan(environment);
    const zoneOf = (kind: string) =>
      story.stops.find((s) => story.moments[s.moment]?.kind === kind)?.zone;
    expect(zoneOf("baseline")).toBe("department:ledger_office");
    expect(zoneOf("fails")).toBe("lab");
    expect(zoneOf("change")).toBe("lab");
    expect(zoneOf("trial")).toBe("lab");
    expect(zoneOf("verdict")).toBe("lab");
    expect(zoneOf("decides")).toBe("person:controller");
    for (const stop of story.stops) {
      expect(
        plan.zones.some((z) => z.id === stop.zone),
        stop.sentence,
      ).toBe(true);
    }
    // At the trial's stop the agent on trial is in the lab; at the decision's, at the desk.
    const at = (kind: string) => {
      const stop = story.stops.find((s) => story.moments[s.moment]?.kind === kind);
      const prefix = backOffice.filter((e) => e.seq <= (stop?.start ?? 0));
      return sceneFrom(plan, environment, agentNow(prefix, vocabularyFor(view)));
    };
    expect(
      at("trial")
        .figures.filter((f) => f.agent === "mira")
        .map((f) => f.zone),
    ).toEqual(["lab", "lab"]);
    expect(at("decides").figures.find((f) => f.agent === "mira")?.zone).toBe("person:controller");
  });

  it("says each moment in plain words", () => {
    const said = Object.fromEntries(
      office.story.stops.map((s) => [office.story.moments[s.moment]?.kind, s.sentence]),
    );
    expect(said.trial).toBe("Active lab: Mira's old and new way get the same fresh documents.");
    expect(said.decides).toBe("Mira waits for the controller.");
    expect(said.change).toBe("A change is written for Mira from its failed documents.");
    expect(office.story.stops.map((s) => s.sentence)).toContain(
      "Mira is graded where no learner can look.",
    );
    const graduated = staged("graduated").story.stops.map((s) => s.sentence);
    expect(graduated).toContain("The verdict: the new way is better.");
    expect(graduated.at(-1)).toBe("The person adopted the new way.");
  });
});

describe("B146.5 a run that ended no better or not settled plays to that verdict", () => {
  it("ends on the verdict in words, with both rows of the board as they ended", () => {
    for (const [run, said] of [
      ["futility", /^The verdict: no better\./],
      ["cap", /^The verdict: not settled\./],
    ] as const) {
      const { log, story, environment } = staged(run);
      const last = story.stops.at(-1);
      expect(story.moments[last?.moment ?? -1]?.kind).toBe("verdict");
      expect(last?.sentence).toMatch(said);
      const timed = timedStory(story, 90);
      const end = positionOf(log, story, timed, timed.total);
      expect(end).toMatchObject({ stop: story.stops.length - 1, applied: log.length, ended: true });
      const board = boardOf(log.slice(0, end.applied), environment);
      if (board.kind !== "trial") throw new Error(`${run} ended on trial rows`);
      const pairs = log.flatMap((e) =>
        e.payload.type === "ComparisonBlockPlayed" ? e.payload.pairs : [],
      );
      expect(board.old.cells).toHaveLength(pairs.length);
      expect(board.fresh.cells).toHaveLength(pairs.length);
    }
  });

  it("gives the three verdicts the same weight: one stop each, held as long as any other", () => {
    const holds = (["graduated", "futility", "cap"] as const).map((run) => {
      const { story } = staged(run);
      const timed = timedStory(story, 90);
      const index = story.stops.findIndex((s) => story.moments[s.moment]?.kind === "verdict");
      return timed.slots.find((slot) => slot.beat === index)?.hold ?? 0;
    });
    for (const hold of holds) expect(hold).toBeGreaterThanOrEqual(4);
  });
});
