// Design note 157 §5 (B157.20, B157.21): each visit of the checkpoints on the Experiment page,
// from the recorded experiment response of the workbench's fixture. Binds
// web/features/157-adoption-with-an-error-rate.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { components } from "../../src/api/schema";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import type { MapEnvironment } from "../../src/map/environment";
import { experimentOf } from "../../src/workbench/experiment";
import { namesFor } from "../../src/workbench/words";

type Schemas = components["schemas"];
type ExperimentView = Schemas["ExperimentView"];
type CheckpointVisit = Schemas["CheckpointVisit"];

const experiment = JSON.parse(
  readFileSync(
    join(__dirname, "..", "fixtures", "workbench", "responses", "experiment.json"),
    "utf8",
  ),
) as ExperimentView;

const ENVIRONMENT: MapEnvironment = {
  id: "commerce",
  name: "Commerce",
  departments: [
    {
      id: "banking_knowledge",
      name: "Bank",
      function: null,
      requester: false,
      agents: ["fatima"],
      people: [],
    },
    { id: "airline", name: "Airline", function: null, requester: false, agents: [], people: [] },
  ],
  people: [],
  processes: [],
};
const NAMES = namesFor(ENVIRONMENT, DEFAULT_VOCABULARY, new Map([["fatima", "Fatima"]]));

const FIXED: CheckpointVisit = {
  scenario: "cancelled_trip",
  store: "banking_knowledge",
  before: { passes: 0, plays: 5, low: 0, high: 0.4345 },
  after: { passes: 5, plays: 5, low: 0.5655, high: 1 },
  verdict: "fixed",
  p_lower: 1,
  p_higher: 1 / 252,
  shows: true,
};
const SAME: CheckpointVisit = {
  scenario: "travel_abroad",
  store: "airline",
  before: { passes: 3, plays: 5, low: 0.231, high: 0.882 },
  after: { passes: 3, plays: 5, low: 0.231, high: 0.882 },
  verdict: "unchanged",
  p_lower: 0.74,
  p_higher: 0.74,
  shows: false,
};
const BROKEN: CheckpointVisit = {
  ...SAME,
  before: { passes: 5, plays: 5, low: 0.5655, high: 1 },
  after: { passes: 0, plays: 5, low: 0, high: 0.4345 },
  verdict: "broken",
  p_lower: 1 / 252,
  p_higher: 1,
};

function withCheckpoints(visits: readonly CheckpointVisit[]): ExperimentView {
  return {
    ...experiment,
    headline: {
      ...experiment.headline,
      checkpoint_start: { right: 3, of: 7, cases_right: 0, cases: 3 },
      checkpoint_end: { right: 4, of: 7, cases_right: 1, cases: 3 },
      checkpoint_start_plays: [3, 2, 3, 4, 3],
      checkpoint_end_plays: [4, 5, 4, 4, 3],
      checkpoint_within: true,
    },
    checkpoint_visits: [...visits],
  };
}

describe("B157.20 the Experiment page shows each visit's passes, interval and verdict", () => {
  it("draws a row per visit with both checkpoints' passes and the Wilson interval", () => {
    const rows = experimentOf(withCheckpoints([FIXED, SAME]), NAMES).checkpointVisits;
    expect(rows).toEqual([
      {
        visit: "the cancelled trip's visit to the Bank",
        before: "0 of 5 (0 to 43%)",
        after: "5 of 5 (57 to 100%)",
        verdict: "fixed, p 0.004",
        word: "fixed",
      },
      {
        visit: "the travel abroad's visit to the Airline",
        before: "3 of 5 (23 to 88%)",
        after: "3 of 5 (23 to 88%)",
        verdict: "unchanged",
        word: "unchanged",
      },
    ]);
  });

  it("reads both checkpoints' plays as ranges, never the first play alone", () => {
    const transfer = experimentOf(withCheckpoints([FIXED, SAME]), NAMES).transfer;
    expect(transfer).toBe(
      "On other journeys, of 7 steps in 3 cases: 3 to 5 end right over the latest checkpoint's 5 plays, against 2 to 4 over the starting checkpoint's 5 plays; the ranges overlap, so neither is better.",
    );
    expect(transfer).not.toContain("up from");
  });

  it("draws no row without both checkpoints", () => {
    expect(experimentOf(experiment, NAMES).checkpointVisits).toEqual([]);
    expect(experimentOf(experiment, NAMES).learningShows).toBeNull();
  });
});

describe("B157.21 learning shows only at a visit fixed with none broken", () => {
  it("says learning shows at the visit fixed when none is broken", () => {
    expect(experimentOf(withCheckpoints([FIXED, SAME]), NAMES).learningShows).toBe(
      "Learning shows in outcomes at the cancelled trip's visit to the Bank (p 0.004), with no visit broken.",
    );
  });

  it("never says learning shows when a visit is broken, and names it", () => {
    const said = experimentOf(
      withCheckpoints([{ ...FIXED, shows: false }, BROKEN]),
      NAMES,
    ).learningShows;
    expect(said).toBe(
      "Learning does not show in outcomes: broken at the final checkpoint, the travel abroad's visit to the Airline.",
    );
    expect(said).not.toContain("Learning shows");
  });
});
