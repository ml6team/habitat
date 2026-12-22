// Design note 155 (B155.8, B155.9): what the Experiment page says of the checkpoints' plays
// and of changes that won only at canaries, from the recorded experiment response of the
// workbench's fixture. Binds web/features/155-measurable-failures.feature.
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
      id: "airline",
      name: "Airline",
      function: null,
      requester: true,
      agents: ["dev"],
      people: [],
    },
  ],
  people: [],
  processes: [],
};
const NAMES = namesFor(ENVIRONMENT, DEFAULT_VOCABULARY, new Map([["dev", "Dev"]]));
const TALLY = (right: number, of: number) => ({ right, of, cases_right: right, cases: of });

describe("B155.8 overlapping checkpoint ranges are never up from", () => {
  it("says the final checkpoint is within the range of the starting checkpoint's plays", () => {
    const within: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        checkpoint_start: TALLY(2, 7),
        checkpoint_end: TALLY(3, 7),
        checkpoint_start_plays: [2, 3, 2],
        checkpoint_within: true,
      },
    };
    const transfer = experimentOf(within, NAMES).transfer;
    expect(transfer).toBe(
      "On other journeys, the latest checkpoint: 3 of 7 cases end right, within the range of the starting checkpoint's plays (2 to 3 over 3 plays).",
    );
    expect(transfer).not.toContain("up from");
  });

  it("says up from when the ranges part", () => {
    const parted: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        checkpoint_start: TALLY(2, 7),
        checkpoint_end: TALLY(5, 7),
        checkpoint_start_plays: [2, 2, 1],
        checkpoint_within: false,
      },
    };
    expect(experimentOf(parted, NAMES).transfer).toContain("up from 2 at the starting checkpoint");
  });
});

describe("B155.9 canary-only changes are counted apart", () => {
  const tally = (right: number) => ({ right, of: 7, cases_right: 0, cases: 3 });

  it("says one change made an agent better at a canary and never says It learned", () => {
    const canary: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        changes_adopted: 2,
        more_right: 0,
        faster: 1,
        at_canaries: 1,
        learned: false,
        within_range: false,
        now: tally(4),
        baseline: tally(3),
      },
    };
    const headline = experimentOf(canary, NAMES).headline;
    expect(headline).toContain(
      "It adopted 2 changes: 1 made an agent better at a canary, at no failure point, 1 made an agent as right and faster.",
    );
    expect(headline).not.toContain("It learned");
  });
});
