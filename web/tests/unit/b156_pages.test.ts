// Design note 156 (B156.1): what the Experiment page says of the visits held out of reach,
// from the recorded experiment response of the workbench's fixture. Binds
// web/features/156-learning-outcomes.feature.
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
      id: "banking_knowledge",
      name: "Bank",
      function: null,
      requester: false,
      agents: ["fatima"],
      people: [],
    },
  ],
  people: [],
  processes: [],
};
const NAMES = namesFor(ENVIRONMENT, DEFAULT_VOCABULARY, new Map([["fatima", "Fatima"]]));

describe("B156.1 the Experiment page names each visit held out of reach", () => {
  it("says the cancelled trip's visit to the Bank is held out of reach, with its reason", () => {
    const held: ExperimentView = {
      ...experiment,
      out_of_reach: [
        {
          scenario: "cancelled_trip",
          store: "banking_knowledge",
          reason: "the customer cannot run the tool the agent gives it",
        },
      ],
    };
    expect(experimentOf(held, NAMES).outOfReach).toEqual([
      "Held out of reach: the cancelled trip's visit to the Bank, because the customer cannot run the tool the agent gives it. Its failures still count; no loop works on it.",
    ]);
  });

  it("says nothing when no visit is held out of reach", () => {
    expect(experimentOf({ ...experiment, out_of_reach: [] }, NAMES).outOfReach).toEqual([]);
    const { out_of_reach: _, ...without } = experiment;
    expect(experimentOf(without as ExperimentView, NAMES).outOfReach).toEqual([]);
  });
});
