// Design note 154 (B154.2, B154.9, B154.13): what the Experiment page says of the better
// learning loops, from the recorded experiment response of the workbench's fixture. Binds
// web/features/154-learning-loops.feature.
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

describe("B154.13 the baseline condition says which version its loops kept", () => {
  it("says the rollout changed and the loops keep the version they started with", () => {
    const base = experiment.baseline;
    expect(base).toBeTruthy();
    const kept: ExperimentView = {
      ...experiment,
      baseline: base ? { ...base, kept_version: 3, changed: ["scan.episode_code.rollout"] } : null,
    };
    const page = experimentOf(kept, NAMES);
    expect(page.baseline?.kept).toBe(
      "The rollout changed during the experiment; its learning loops keep the baseline condition they started with, version 3.",
    );
  });

  it("says nothing when the workspace did not change", () => {
    const page = experimentOf(experiment, NAMES);
    expect(page.baseline?.kept ?? null).toBeNull();
  });
});

const TALLY = (right: number, of: number) => ({ right, of, cases_right: right, cases: of });

describe("B154.2 the headline names both checkpoints", () => {
  it("says the final checkpoint's count on other journeys against the starting one's", () => {
    const both: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        checkpoint_start: TALLY(2, 7),
        checkpoint_end: TALLY(3, 7),
      },
    };
    expect(experimentOf(both, NAMES).transfer).toBe(
      "On other journeys, the latest checkpoint: 3 of 7 cases end right, up from 2 at the starting checkpoint.",
    );
  });

  it("says transfer was not measured when only the final checkpoint was played", () => {
    const only: ExperimentView = {
      ...experiment,
      headline: { ...experiment.headline, checkpoint_start: null, checkpoint_end: TALLY(3, 7) },
    };
    expect(experimentOf(only, NAMES).transfer).toMatch(
      /^Transfer to other journeys was not measured: no checkpoint was played before the loops/,
    );
  });

  it("says nothing of transfer without a checkpoint", () => {
    const none: ExperimentView = {
      ...experiment,
      headline: { ...experiment.headline, checkpoint_start: null, checkpoint_end: null },
    };
    expect(experimentOf(none, NAMES).transfer).toBeNull();
  });

  it("names the latest checkpoint when the experiment has no final one", () => {
    expect(experimentOf(experiment, NAMES).transfer).toMatch(/\(the latest checkpoint: /);
  });
});

describe("B154.18 the final checkpoint is named and has no verdict", () => {
  it("is 'The final checkpoint' with both checkpoints' marks, and the sub-line skips it", () => {
    const last = [...experiment.loops].sort((a, b) => b.loop - a.loop)[0];
    expect(last).toBeTruthy();
    if (!last) return;
    const marks = last.as_found ?? last.new_way ?? last.old_way;
    expect(marks).toBeTruthy();
    const final = {
      ...last,
      loop: last.loop + 1,
      run: `${last.run}-final`,
      final: true,
      verdict: null,
      changes: [],
      checkpoint: marks ?? null,
    };
    const view: ExperimentView = {
      ...experiment,
      loops: [final, ...experiment.loops],
      starting_checkpoint: marks ?? null,
    };
    const page = experimentOf(view, NAMES);
    const row = page.loops.find((l) => l.loop === final.loop);
    expect(row?.name).toBe("The final checkpoint");
    expect(row?.verdict.chip).toBe("Checkpoint");
    expect(row?.rows.map((r) => r.label)).toEqual(["At the start", "At the end"]);
    expect(page.sub).toBe(experimentOf(experiment, NAMES).sub);
  });
});

describe("B154.9 the headline counts more right apart from as right and faster", () => {
  const tally = (right: number) => ({ right, of: 7, cases_right: 0, cases: 3 });

  it("says how many made an agent more right and how many as right and faster", () => {
    const both: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        changes_adopted: 3,
        more_right: 1,
        faster: 2,
        learned: false,
        now: tally(2),
        baseline: tally(2),
      },
    };
    expect(experimentOf(both, NAMES).headline).toContain(
      "It adopted 3 changes: 1 made an agent more right, 2 made agents as right and faster.",
    );
  });

  it("never says it learned when every change only made an agent faster", () => {
    const faster: ExperimentView = {
      ...experiment,
      headline: {
        ...experiment.headline,
        changes_adopted: 2,
        more_right: 0,
        faster: 2,
        learned: false,
        now: tally(4),
        baseline: tally(2),
      },
    };
    const headline = experimentOf(faster, NAMES).headline;
    expect(headline).not.toContain("It learned");
    expect(headline).toContain("2 made agents as right and faster");
  });
});

describe("B154.3, B154.4 runs played three times read as ranges", () => {
  const base = experiment.baseline;
  const tally = (right: number) => ({ right, of: 7, cases_right: 0, cases: 3 });

  it("says each row's range and plots the median", () => {
    expect(base).toBeTruthy();
    if (!base) return;
    const right = base.marks.tally.right;
    const played: ExperimentView = {
      ...experiment,
      baseline: { ...base, marks: { ...base.marks, plays: [right, right + 2, right + 1] } },
    };
    const page = experimentOf(played, NAMES);
    expect(page.baseline?.row.counts).toContain(`${right} to ${right + 2} over 3 plays`);
    expect(page.chart?.points[0]?.right).toBe(right + 1);
  });

  it("never says up from when the ranges overlap", () => {
    if (!base) return;
    const overlapping: ExperimentView = {
      ...experiment,
      baseline: { ...base, marks: { ...base.marks, plays: [2, 3, 4] } },
      headline: {
        ...experiment.headline,
        changes_adopted: 1,
        more_right: 1,
        faster: 0,
        learned: false,
        within_range: true,
        now: tally(4),
        baseline: tally(2),
      },
    };
    const headline = experimentOf(overlapping, NAMES).headline;
    expect(headline).not.toContain("up from");
    expect(headline).not.toContain("It learned");
    expect(headline).toContain(
      "within the range of the baseline condition's plays (2 to 4 over 3 plays)",
    );
  });
});
