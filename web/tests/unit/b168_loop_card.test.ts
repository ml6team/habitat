// Design note 168 §1, §5 (B168.20, B168.21): the loop card on Cases and Decisions, and a case's
// path that says what a tile is. Binds web/features/168-a-card-for-each-learning-loop.feature.
// The card below is synthetic: its words follow control's shapes, from no recorded run.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { components } from "../../src/api/schema";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import type { MapEnvironment } from "../../src/map/environment";
import type { PathStep } from "../../src/workbench/cases";
import {
  cardLayoutOf,
  type LoopCardView,
  PATH_TILES_AT_MOST,
  pathLayoutOf,
  tokenWords,
} from "../../src/workbench/loop-card";
import { loopDecisionsOf } from "../../src/workbench/per-loop";
import { namesFor } from "../../src/workbench/words";

type Schemas = components["schemas"];
type ExperimentView = Schemas["ExperimentView"];

const experiment = JSON.parse(
  readFileSync(
    join(__dirname, "..", "fixtures", "workbench", "responses", "experiment.json"),
    "utf8",
  ),
) as ExperimentView;

const ENVIRONMENT: MapEnvironment = {
  id: "demo",
  name: "Demo",
  departments: [],
  people: [],
  processes: [],
};
const NAMES = namesFor(ENVIRONMENT, DEFAULT_VOCABULARY, new Map());

const HELD_TASK = "held-task-7";

const CARD: LoopCardView = {
  headline: "Learning loop 2: Dev, the Airline. Adopted by the lab agent.",
  performance: {
    against: "learning loop 1",
    against_run: "exp-demo-layers-s0",
    state: "compared",
    words: "Compared on the same cases: pinned set (2 cases), held-out tasks (5 cases).",
    comparisons: [
      {
        purpose: "pinned",
        label: "pinned set",
        cases: 2,
        before: { right: 2, wrong: 0, not_verified: 0, to_person: 0 },
        after: { right: 2, wrong: 0, not_verified: 0, to_person: 0 },
      },
      {
        purpose: "held_out",
        label: "held-out tasks",
        cases: 5,
        before: { right: 1, wrong: 1, not_verified: 0, to_person: 3 },
        after: { right: 4, wrong: 1, not_verified: 0, to_person: 0 },
      },
    ],
    gain: "provisional",
    gain_points: 60,
    gain_words: "provisional: no check yet",
    minutes: 33.4,
    tokens: 2_634_422,
    choosing: 194_440,
    previous_minutes: 89.3,
    previous_tokens: 9_836_195,
    total_minutes: 122.7,
    total_tokens: 12_470_617,
  },
  candidates: [
    {
      statement: "Dev writes from its own summary",
      agent: "dev",
      agent_name: "Dev",
      chosen: true,
      rank: 1,
    },
    {
      statement: "Dev hands a request to a person",
      agent: "dev",
      agent_name: "Dev",
      chosen: false,
      left_out: "tried in learning loop 1",
    },
  ],
  diagnosis: {
    statement: "Dev writes from its own summary",
    agent_name: "Dev",
    cause: "no re-read before a write",
    refuted_by: "the same writes after a re-read",
    lever: "context",
    learning: 7,
    learning_failed: 7,
    held_out: 9,
  },
  plan: { predicts: "wrong writes fall to at most 2", at_risk: "required writes", changes: [] },
  change_set: {
    summary: "re-read before a write",
    surfaces: [{ surface: "instructions", lines: ["+ re-read the order before writing"] }],
  },
  screen: {
    fixes: 1,
    failure_points: 4,
    breaks: 0,
    guard_points: 2,
    asks_again: 0,
    not_readable: 0,
    points: [],
    risk: "required writes",
    words: "1 of 4 failure points fixed, 0 of 2 guard points broken",
  },
  held_out: {
    tasks: 5,
    words: "5 held-out tasks: 3 won, 0 lost, 2 tied",
    predicts: "",
    signals: [],
  },
  decision: {
    verdict: "Adopted",
    words: "Adopted by the lab agent: fewer hand-overs",
    reason: "fewer hand-overs",
    rule: "by the rule: would adopt",
  },
  moves: [
    { number: 1, tool: "plan", reason: "the diagnosis stands", seconds: 120, tokens: 50_000 },
  ],
};

function step(n: number): PathStep {
  return {
    step: n,
    agent: "dev",
    person: false,
    who: "Dev",
    department: "Airline",
    did: "booked",
    outcome: null,
    decided: false,
    traceHref: null,
  };
}

describe("B168.21 the card on Decisions", () => {
  it("shows no card lines for a loop with no card and leaves the final checkpoint out", () => {
    const view: ExperimentView = {
      ...experiment,
      loops: experiment.loops.map((row) => (row.loop === 4 ? { ...row, final: true } : row)),
    };
    const decisions = loopDecisionsOf(view, NAMES);
    expect(decisions.map((d) => d.loop)).toEqual([3, 2, 1]);
    expect(decisions.find((d) => d.loop === 1)?.card).toBeNull();
  });

  it("shows the card's headline and performance line, linked to Cases with the loop picked", () => {
    const view: ExperimentView = {
      ...experiment,
      loops: experiment.loops.map((row) => (row.loop === 2 ? { ...row, card: CARD } : row)),
    };
    const two = loopDecisionsOf(view, NAMES).find((d) => d.loop === 2);
    expect(two?.card?.lines).toEqual([
      CARD.headline,
      `Against learning loop 1: ${CARD.performance.words}`,
    ]);
    expect(two?.card?.href).toBe(`/cases?experiment=${experiment.experiment}&loop=2`);
  });
});

describe("B168.21 the card on Cases", () => {
  const layout = cardLayoutOf(CARD);

  it("puts the headline first and the performance beside it with each comparison's cases", () => {
    expect(layout.top.headline).toBe(CARD.headline);
    expect(layout.top.performance).toBe(`Against learning loop 1: ${CARD.performance.words}`);
    expect(layout.top.comparisons.map((c) => [c.label, c.cases])).toEqual([
      ["pinned set", 2],
      ["held-out tasks", 5],
    ]);
    expect(layout.top.gain).toBe("Gain 60 points, provisional: no check yet");
    expect(layout.top.cost).toBe(
      "Took 33.4 min and 2.63M tokens (choosing 194,440), against 89.3 min and 9.84M; 122.7 min and 12.47M since the baseline condition",
    );
  });

  it("follows the card's order", () => {
    expect(layout.sections.map((s) => s.id)).toEqual([
      "candidates",
      "diagnosis",
      "plan",
      "change_set",
      "screen",
      "held_out",
      "decision",
      "moves",
    ]);
    const chosen = layout.sections[0]?.lines.find((line) => line.mark === "chosen");
    expect(chosen?.text).toBe("Dev: Dev writes from its own summary");
  });

  it("counts held-out work and names no held-out task", () => {
    const text = JSON.stringify(layout);
    expect(text).not.toContain(HELD_TASK);
    expect(text).toContain("9 held-out cases");
  });

  it("writes tokens as the CLI does", () => {
    expect(tokenWords(206_645)).toBe("206,645");
    expect(tokenWords(9_836_195)).toBe("9.84M");
  });
});

describe("B168.20 the case's path", () => {
  it("is a list of rows past six steps, each labelled in order", () => {
    const long = pathLayoutOf(Array.from({ length: 27 }, (_, i) => step(i + 1)));
    expect(long.list).toBe(true);
    expect(long.steps).toHaveLength(27);
    expect(long.steps.map((s) => s.label)).toEqual(
      Array.from({ length: 27 }, (_, i) => `Step ${i + 1}`),
    );
    expect(long.heading).toBe("Its path: 27 steps, each a visit to a department, in order.");
  });

  it("is tiles that say what they are up to six steps", () => {
    const short = pathLayoutOf([step(1), step(2), step(3)]);
    expect(short.list).toBe(false);
    expect(short.steps.map((s) => s.label)).toEqual(["Step 1", "Step 2", "Step 3"]);
    expect(short.heading).toBe("Its path: 3 steps, each a visit to a department, in order.");
    expect(pathLayoutOf(Array.from({ length: PATH_TILES_AT_MOST }, (_, i) => step(i))).list).toBe(
      false,
    );
  });
});
