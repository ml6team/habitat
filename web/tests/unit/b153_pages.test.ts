// Design note 153 §2 to §5 (B153.9 to B153.16): what Cases, Agent and Decisions show for the
// loop selected, from the recorded responses of the workbench's fixture (a baseline condition
// and four learning loops). Binds web/features/153-loops.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { components } from "../../src/api/schema";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import type { MapEnvironment } from "../../src/map/environment";
import { agentLoopHomeOf, agentPageOf, landingOf, stepsOf } from "../../src/workbench/agent";
import {
  casesHomeOf,
  journeyOf,
  loopDecisionsOf,
  pairedOf,
  pointsOf,
  runOf,
} from "../../src/workbench/per-loop";
import { namesFor } from "../../src/workbench/words";

type Schemas = components["schemas"];

function recorded<T>(name: string): T {
  return JSON.parse(
    readFileSync(
      join(__dirname, "..", "fixtures", "workbench", "responses", `${name}.json`),
      "utf8",
    ),
  ) as T;
}

const experiment = recorded<Schemas["ExperimentView"]>("experiment");
const agent = recorded<Schemas["AgentDetail"]>("agent");
const agents = recorded<Schemas["AgentsView"]>("agents");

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
    {
      id: "banking_knowledge",
      name: "Bank",
      function: null,
      requester: true,
      agents: ["fatima"],
      people: [],
    },
  ],
  people: [],
  processes: [],
};
const NAMES = namesFor(
  ENVIRONMENT,
  DEFAULT_VOCABULARY,
  new Map([
    ["dev", "Dev"],
    ["fatima", "Fatima"],
  ]),
);

describe("B153.9 Cases' overview: a row per run of the processes", () => {
  it("starts with the baseline condition and adds one row per loop that adopted", () => {
    const points = pointsOf(experiment, NAMES);
    const adopting = experiment.loops.filter((l) => l.verdict === "adopted").length;
    expect(points).toHaveLength(1 + adopting);
    expect(points[0]?.label).toBe("The baseline condition");
    expect(points[1]?.label).toBe("After learning loop 1: Dev, the Airline");
    for (const point of points) {
      const { right, wrong, notVerified, toPerson } = point.counts;
      expect(right + wrong + notVerified + toPerson).toBe(point.row.of);
      expect(right).toBe(point.row.right);
    }
  });
});

describe("B153.10 a loop's home: before and after, fixed and broke", () => {
  it("pairs a loop's two ways by journey", () => {
    expect(journeyOf("refund~j1a2b#12")).toBe("refund~j1a2b");
    const before = {
      tally: { right: 0, of: 2, cases_right: 0, cases: 2 },
      fresh: false,
      cases: [
        { run: "a", case: "refund~j1#1", outcome: "wrong" as const, steps: ["wrong" as const] },
        { run: "a", case: "order~j2#2", outcome: "right" as const, steps: ["right" as const] },
      ],
    };
    const after = {
      ...before,
      cases: [
        { run: "b", case: "refund~j1#7", outcome: "right" as const, steps: ["right" as const] },
        { run: "b", case: "order~j2#8", outcome: "wrong" as const, steps: ["wrong" as const] },
      ],
    };
    expect(pairedOf(before, after)).toEqual({ fixed: ["The refund"], broke: ["The order"] });
  });

  it("shows an adopting loop's two rows, its evidence and its list's run", () => {
    const home = casesHomeOf(experiment, 1, NAMES);
    expect(home?.headline).toMatch(/^Learning loop 1: Dev, the Airline\. Adopted: /);
    expect(home?.rows.map((r) => r.label)).toEqual(["The old way", "The new way"]);
    expect(home?.paired).not.toBeNull();
    expect(home?.evidence).toMatch(/asks where it failed/);
    expect(runOf(experiment, 1)).toBe(experiment.loops.find((l) => l.loop === 1)?.run);
    expect(runOf(experiment, "baseline")).toBe(experiment.baseline?.run);
    expect(runOf(experiment, null)).toBeNull();
  });

  it("shows one row as found for a loop that adopted nothing, and none for All loops", () => {
    const home = casesHomeOf(experiment, 4, NAMES);
    expect(home?.rows.map((r) => r.label)).toEqual(["As found"]);
    expect(home?.paired).toBeNull();
    expect(casesHomeOf(experiment, null, NAMES)).toBeNull();
    expect(casesHomeOf(experiment, "baseline", NAMES)?.headline).toMatch(
      /^The baseline condition: /,
    );
  });
});

describe("B153.11 the agents landing page", () => {
  it("lists every agent by department, with its version, latest change and visits", () => {
    const landing = landingOf(agents, NAMES, null);
    const rows = landing.groups.flatMap((g) => g.rows);
    expect(rows).toHaveLength(agents.agents.length);
    const dev = rows.find((r) => r.agent === "dev");
    expect(dev?.version).toBe("version 3");
    expect(dev?.latest).toMatch(/· learning loop 3$/);
    expect(dev?.visits).toMatch(/^\d+ of \d+ visits? right, /);
    expect(dev?.href).toBe("/agent?agent=dev");
    expect(landing.groups.find((g) => g.department === "Airline")?.rows[0]?.agent).toBe("dev");
  });

  it("draws every agent as declared for the baseline condition", () => {
    const rows = landingOf(agents, NAMES, null, true).groups.flatMap((g) => g.rows);
    expect(new Set(rows.map((r) => r.version))).toEqual(new Set(["version 1"]));
    expect(new Set(rows.map((r) => r.latest))).toEqual(new Set(["As declared at the start"]));
  });
});

describe("B153.12 an agent's loop home", () => {
  it("names the version at the start and at the end, and each step in words", () => {
    const row = experiment.loops.find((l) => l.loop === 3);
    if (!row) throw new Error("no loop 3");
    const home = agentLoopHomeOf(row, experiment.loops, agents, NAMES);
    expect(home.headline).toBe(
      "Dev: version 2 at the start of learning loop 3, version 3 at its end.",
    );
    expect(home.steps.length).toBeGreaterThan(0);
    for (const step of home.steps) expect(step).toMatch(/^The \w+ step: /);
    expect(home.others).toMatch(/^Not changed in this loop: /);
    expect(home.others).not.toMatch(/\bDev\b/);
    const kept = experiment.loops.find((l) => l.loop === 4);
    if (!kept) throw new Error("no loop 4");
    expect(agentLoopHomeOf(kept, experiment.loops, agents, NAMES).headline).toBe(
      "Dev: nothing adopted in learning loop 4; version 3 stays.",
    );
  });

  it("splits a finding into its steps' clauses", () => {
    expect(
      stepsOf(
        "Learning loop 6: Dev: 2 failures. The models step: settled. The context step: adopted; won 15. In the run of the processes after it, x.",
      ),
    ).toEqual(["The models step: settled.", "The context step: adopted; won 15."]);
  });
});

describe("B153.13 an agent's versions in words", () => {
  it("lists them newest first, the current one marked, each with its loop and change", () => {
    const view = agentPageOf(agent, NAMES);
    expect(view.versions.map((v) => v.title)).toEqual([
      "Version 3 · now · learning loop 3",
      "Version 2 · learning loop 1",
      "Version 1 · the baseline condition",
    ]);
    expect(view.versions[0]?.visits).toMatch(/^Dev's visits right: \d+ of \d+ after it, /);
    expect(view.versions[0]?.tried[0]).toMatch(/^Learning loop 4: /);
    expect(view.versions.at(-1)?.changes).toEqual(["As declared at the start."]);
  });
});

describe("B153.15 each loop's decision", () => {
  it("lists every learning loop newest first, with who decided and each step's gate", () => {
    const decisions = loopDecisionsOf(experiment, NAMES);
    expect(decisions.map((d) => d.loop)).toEqual([4, 3, 2, 1]);
    const first = decisions.at(-1);
    expect(first?.adopted).toBe(true);
    expect(first?.chip).toMatch(/^Adopted/);
    expect(first?.gates.some((g) => g.adopted)).toBe(true);
    expect(decisions[0]?.adopted).toBe(false);
  });
});
