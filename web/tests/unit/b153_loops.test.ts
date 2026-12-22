// Design note 153 §1 (B153.2 to B153.6): the loop selection in the address, the dropdown's
// options and the ring Previous, Next and the arrows go round. Binds web/features/153-loops.feature.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { components } from "../../src/api/schema";
import { DEFAULT_VOCABULARY } from "../../src/floor/contract";
import type { MapEnvironment } from "../../src/map/environment";
import {
  arrowMayStep,
  loopHref,
  loopOf,
  loopOptions,
  optionOf,
  ringStep,
} from "../../src/workbench/loops";
import { namesFor } from "../../src/workbench/words";

type ExperimentView = components["schemas"]["ExperimentView"];

const view = JSON.parse(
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

describe("B153.4 the address names the selection", () => {
  it("reads none as All loops, the baseline condition and a loop's number", () => {
    expect(loopOf("")).toBeNull();
    expect(loopOf("?loop=baseline")).toBe("baseline");
    expect(loopOf("?experiment=e&loop=3")).toBe(3);
    for (const bad of ["?loop=0", "?loop=-1", "?loop=x", "?loop=2.5"])
      expect(loopOf(bad)).toBeNull();
  });

  it("writes it beside the rest of the query, and drops it for All loops", () => {
    expect(loopHref("/cases", "?experiment=e", 2)).toBe("/cases?experiment=e&loop=2");
    expect(loopHref("/cases", "?experiment=e&loop=2", "baseline")).toBe(
      "/cases?experiment=e&loop=baseline",
    );
    expect(loopHref("/agent", "?loop=2", null)).toBe("/agent");
  });
});

describe("B153.5 the dropdown names every loop", () => {
  it("lists All loops, the baseline condition and each loop by its agent and department", () => {
    expect(loopOptions(view, NAMES).map((o) => o.label)).toEqual([
      "All loops",
      "The baseline condition",
      "Learning loop 1: Dev, the Airline",
      "Learning loop 2: Fatima, the Bank",
      "Learning loop 3: Dev, the Airline",
      "Learning loop 4: Dev, the Airline",
    ]);
    expect(loopOptions(null, NAMES).map((o) => o.label)).toEqual(["All loops"]);
  });

  it("names the run that recorded the chain's stop the final checkpoint", () => {
    const stopped = structuredClone(view);
    const last = stopped.loops.find((l) => l.loop === 4);
    if (!last) throw new Error("no loop 4");
    last.final = true;
    last.agent = "";
    const options = loopOptions(stopped, NAMES);
    expect(options.at(-1)?.label).toBe("The final checkpoint");
    expect(options.at(-1)?.short).toBe("the final checkpoint");
  });
});

describe("B153.6 Previous, Next and the arrows go round a ring", () => {
  const options = loopOptions(view, NAMES);

  it("goes from All loops to the baseline condition to each loop and back to All loops", () => {
    let pick = ringStep(options, null, 1);
    expect(pick).toBe("baseline");
    pick = ringStep(options, pick, 1);
    expect(pick).toBe(1);
    expect(ringStep(options, 4, 1)).toBeNull();
    expect(ringStep(options, null, -1)).toBe(4);
    expect(ringStep(options, "baseline", -1)).toBeNull();
    // A selection the experiment does not hold reads as All loops.
    expect(optionOf(options, 9).label).toBe("All loops");
  });
});

describe("B153.2 an arrow steps only with no modifier and no field in focus", () => {
  const key = (k: string, extra: Partial<Parameters<typeof arrowMayStep>[0]> = {}) =>
    arrowMayStep({
      key: k,
      altKey: false,
      ctrlKey: false,
      metaKey: false,
      shiftKey: false,
      target: null,
      ...extra,
    });

  it("steps on a bare arrow, and not on another key", () => {
    expect(key("ArrowRight")).toBe(1);
    expect(key("ArrowLeft")).toBe(-1);
    expect(key("ArrowUp")).toBeNull();
  });

  it("does nothing with a modifier held, or with focus in a field", () => {
    for (const modifier of ["altKey", "ctrlKey", "metaKey", "shiftKey"] as const)
      expect(key("ArrowRight", { [modifier]: true })).toBeNull();
    const field = { closest: (selector: string) => (selector.includes("select") ? {} : null) };
    expect(key("ArrowRight", { target: field as unknown as EventTarget })).toBeNull();
  });
});
