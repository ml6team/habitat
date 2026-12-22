// Design note 146 §2 (B146.14, B146.18): a step on trial and a changed process, on the strip, the
// signs and the line. Binds web/features/146-trial.feature.
import { describe, expect, it } from "vitest";
import type { Envelope } from "../../src/domain/types";
import type { MapEnvironment, MapProcess, MapStep } from "../../src/map/environment";
import { floorPlan } from "../../src/map/floor-plan";
import { LINE, lineStyle } from "../../src/map/picture";
import { processChangesOf } from "../../src/map/process-change";
import { route } from "../../src/map/route";
import { changedProcess, named, signsOf, stripOf, stripOnTrial } from "../../src/map/strip";

const step = (department: string): MapStep => ({
  department,
  agent: `${department}-a`,
  person: null,
});
const person: MapStep = { department: null, agent: null, person: "p" };
const REFUND: MapProcess = {
  id: "refund",
  title: "Refund request",
  steps: [step("service"), step("sales"), step("finance"), person],
};
const ENV: MapEnvironment = {
  id: "made",
  name: "Made",
  departments: ["service", "sales", "logistics", "finance"].map((id) => ({
    id,
    name: id.charAt(0).toUpperCase() + id.slice(1),
    function: null,
    requester: true,
    agents: [`${id}-a`],
    people: [],
  })),
  people: [{ id: "p", role: "reviewer" }],
  processes: [REFUND],
};
const PLAN = floorPlan(ENV);

describe("B146.14 the step of the agent on trial is marked on the strip", () => {
  it("shows the first process the agent has a step in, that step on trial, the rest to come", () => {
    const strip = stripOnTrial(ENV, "sales-a");
    expect(strip?.process?.id).toBe("refund");
    expect(strip?.stations.map((s) => s.state)).toEqual(["to_come", "trial", "to_come", "to_come"]);
    expect(stripOnTrial(ENV, "nobody")).toBeNull();
    const signs = signsOf(PLAN, ENV, strip ?? { process: null, stations: [] }, { trial: true });
    expect(signs.find((s) => s.zone === "department:sales")?.state).toBe("trial");
    expect(signs.find((s) => s.zone === "lab")?.state).toBe("trial");
  });
});

describe("Two steps in one zone are told apart on the strip", () => {
  it("adds who does the step when another step shares its zone, and only then", () => {
    const twice: MapProcess = {
      id: "twice",
      title: "Twice",
      steps: [
        step("service"),
        { department: "service", agent: "other", person: null },
        step("sales"),
      ],
    };
    const env = { ...ENV, processes: [twice] };
    const strip = stripOf(env, null, "twice");
    const upper = (id: string) => id.toUpperCase();
    expect(named(strip.stations, upper).map((s) => s.name)).toEqual([
      "Service, SERVICE-A",
      "Service, OTHER",
      "Sales",
    ]);
  });
});

describe("B146.18 a change that adds, moves or removes a step shows as the process changing", () => {
  const added = [step("service"), step("sales"), step("logistics"), step("finance"), person];

  it("marks an added step new once the change is adopted, and leaves the others as they were", () => {
    const change = changedProcess(REFUND, added, "adopted");
    expect(change.process.steps).toEqual(added);
    expect(change.process.id).toBe("refund");
    expect([...change.changed]).toEqual([2]);
    const strip = stripOf({ ...ENV, processes: [change.process] }, null, "refund", change);
    expect(strip.stations.map((s) => [s.number, s.name, s.state])).toEqual([
      [1, "Service", "to_come"],
      [2, "Sales", "to_come"],
      [3, "Logistics", "new"],
      [4, "Finance", "to_come"],
      [5, "The reviewer", "to_come"],
    ]);
    const signs = signsOf(PLAN, ENV, strip);
    expect(signs.find((s) => s.zone === "department:logistics")).toMatchObject({
      numbers: [3],
      state: "new",
    });
    expect(signs.find((s) => s.zone === "department:finance")).toMatchObject({ numbers: [4] });
  });

  it("marks the step on trial while the change is not adopted, and dashes its leg", () => {
    const change = changedProcess(REFUND, added, "trial");
    const strip = stripOf({ ...ENV, processes: [change.process] }, null, "refund", change);
    expect(strip.stations[2]?.state).toBe("trial");
    const legs = route(PLAN, change.process);
    expect(legs).toHaveLength(5);
    const styles = legs.map((leg) => lineStyle(leg, change));
    expect(styles[2]).toEqual({ colours: LINE.change, dashed: true });
    expect(styles[1]).toEqual({ colours: LINE.agent, dashed: false });
    expect(styles[4]).toEqual({ colours: LINE.person, dashed: false });
    expect(
      lineStyle(legs[2] as (typeof legs)[number], changedProcess(REFUND, added, "adopted")),
    ).toEqual({
      colours: LINE.change,
      dashed: false,
    });
    expect(lineStyle(legs[2] as (typeof legs)[number], null)).toEqual({
      colours: LINE.agent,
      dashed: false,
    });
  });

  it("marks a moved step, and only it", () => {
    const moved = [step("sales"), step("service"), step("finance"), person];
    const change = changedProcess(REFUND, moved, "adopted");
    // One of the two that swapped places is the one that moved; the other kept its order.
    expect(change.changed.size).toBe(1);
    expect([...change.changed].every((i) => i === 0 || i === 1)).toBe(true);
  });

  it("shows a removed step by its absence: nothing is marked", () => {
    const removed = [step("service"), step("finance"), person];
    const change = changedProcess(REFUND, removed, "adopted");
    expect(change.changed.size).toBe(0);
    const strip = stripOf({ ...ENV, processes: [change.process] }, null, "refund", change);
    expect(strip.stations.map((s) => s.name)).toEqual(["Service", "Finance", "The reviewer"]);
    expect(route(PLAN, change.process).map((leg) => leg.zone)).toEqual([
      "department:service",
      "department:finance",
      "person:p",
    ]);
  });

  it("keeps a case's own marks on the steps the change did not touch", () => {
    const change = changedProcess(REFUND, added, "adopted");
    const env = { ...ENV, processes: [change.process] };
    const strip = stripOf(
      env,
      {
        id: "refund:1",
        key: "refund:1",
        process: "refund",
        steps: [
          {
            index: 0,
            department: "service",
            agent: "service-a",
            episode: null,
            status: "done",
            outcome: "not_verified",
            handedOff: true,
          },
          {
            index: 1,
            department: "sales",
            agent: "sales-a",
            episode: null,
            status: "done",
            outcome: "not_verified",
            handedOff: true,
          },
          {
            index: 2,
            department: "logistics",
            agent: "logistics-a",
            episode: null,
            status: "working",
            outcome: null,
            handedOff: null,
          },
        ],
        finished: false,
        outcome: null,
        at: { department: "logistics", agent: "logistics-a", person: null },
        request: null,
        moved: 9,
        trial: false,
      },
      null,
      change,
    );
    expect(strip.stations.map((s) => s.state)).toEqual([
      "done",
      "done",
      "new",
      "to_come",
      "to_come",
    ]);
  });
});

describe("B146.18 the change is read from the log", () => {
  const changed = (
    seq: number,
    status: "trial" | "adopted" | "withdrawn",
    steps: readonly { agent?: string; person?: string }[],
    process = "refund",
  ): Envelope =>
    ({
      v: 1,
      seq,
      run_id: "r",
      at: "2026-11-18T10:00:00Z",
      actor: { kind: "system", id: "control" },
      payload: { type: "ProcessChanged", process, steps, status, candidate: null, reason: "" },
      prev: "",
      hash: "",
    }) as unknown as Envelope;
  const withLogistics = [
    { agent: "service-a" },
    { agent: "sales-a" },
    { agent: "logistics-a" },
    { agent: "finance-a" },
    { person: "p" },
  ];

  it("shows every process as declared while the log records no change", () => {
    const found = processChangesOf([], ENV);
    expect(found.environment).toBe(ENV);
    expect(found.changes.size).toBe(0);
  });

  it("shows a change on trial over the process in force, its step on trial", () => {
    const found = processChangesOf([changed(1, "trial", withLogistics)], ENV);
    const change = found.changes.get("refund");
    expect(change?.status).toBe("trial");
    expect([...(change?.changed ?? [])]).toEqual([2]);
    expect(found.environment.processes[0]?.steps.map((s) => s.department ?? s.person)).toEqual([
      "service",
      "sales",
      "logistics",
      "finance",
      "p",
    ]);
    const strip = stripOf(found.environment, null, "refund", change);
    expect(strip.stations.map((s) => s.state)).toEqual([
      "to_come",
      "to_come",
      "trial",
      "to_come",
      "to_come",
    ]);
  });

  it("marks the step new once the change is adopted, for the rest of the run", () => {
    const log = [changed(1, "trial", withLogistics), changed(2, "adopted", withLogistics)];
    const change = processChangesOf(log, ENV).changes.get("refund");
    expect(change?.status).toBe("adopted");
    expect([...(change?.changed ?? [])]).toEqual([2]);
  });

  it("shows the process as it was once a trial is withdrawn", () => {
    const log = [changed(1, "trial", withLogistics), changed(2, "withdrawn", [])];
    const found = processChangesOf(log, ENV);
    expect(found.changes.size).toBe(0);
    expect(found.environment).toBe(ENV);
  });

  it("marks a second adopted change against the process the first one left", () => {
    const shorter = withLogistics.filter((s) => s.agent !== "sales-a");
    const log = [changed(1, "adopted", withLogistics), changed(2, "adopted", shorter)];
    const found = processChangesOf(log, ENV);
    // The second change removed a step: it shows by its absence, and nothing is marked.
    expect(found.changes.get("refund")?.changed.size).toBe(0);
    expect(found.environment.processes[0]?.steps).toHaveLength(4);
  });

  it("ignores a change to a process the environment does not declare", () => {
    const found = processChangesOf([changed(1, "adopted", withLogistics, "unknown")], ENV);
    expect(found.changes.size).toBe(0);
  });

  it("gives the same answer for the same log", () => {
    const log = [changed(1, "trial", withLogistics)];
    expect(processChangesOf(log, ENV)).toEqual(processChangesOf(log, ENV));
  });
});
