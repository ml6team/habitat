// Design note 147 §1 (B147.9, B147.22): the five words and the addresses, pure.
import { describe, expect, it } from "vitest";
import { casesOf } from "../../src/map/cases";
import { environmentOf } from "../../src/map/environment";
import {
  agentHref,
  caseHref,
  casesHref,
  casesPath,
  mapHref,
  navOf,
  queryOf,
  sessionTracePath,
  traceHref,
} from "../../src/workbench/address";
import { loadLog, organisationOf } from "./workbench-fixture";

describe("B147.9 the top bar's five words", () => {
  it("lists Experiment, Cases, Agent, Decisions and Map, each with its address, one current", () => {
    const nav = navOf("cases");
    expect(nav.map((link) => [link.word, link.href])).toEqual([
      ["Experiment", "/"],
      ["Cases", "/cases"],
      ["Agent", "/agent"],
      ["Decisions", "/decisions"],
      ["Map", "/map"],
    ]);
    expect(nav.filter((link) => link.current).map((link) => link.word)).toEqual(["Cases"]);
  });

  it("keeps a named experiment from view to view", () => {
    expect(navOf("experiment", "refunds").map((link) => link.href)).toEqual([
      "/?experiment=refunds",
      "/cases?experiment=refunds",
      "/agent?experiment=refunds",
      "/decisions?experiment=refunds",
      "/map?experiment=refunds",
    ]);
  });
});

describe("identity is in the address's query", () => {
  it("reads the experiment, run, case, agent, the list's run, step and filter", () => {
    expect(queryOf("?experiment=e&run=r&case=a%23b&agent=dev&in=r2&step=2&filter=wrong")).toEqual({
      experiment: "e",
      run: "r",
      case: "a#b",
      agent: "dev",
      scope: "r2",
      step: 2,
      filter: "wrong",
      loop: null,
    });
    expect(queryOf("")).toEqual({
      experiment: null,
      run: null,
      case: null,
      agent: null,
      scope: null,
      step: null,
      filter: "all",
      loop: null,
    });
    expect(queryOf("?filter=sealed&step=x").filter).toBe("all");
    expect(queryOf("?filter=sealed&step=x").step).toBeNull();
  });

  it("names a case by its run and its key, and a trace by its step", () => {
    const key = { run: "r1", case: "trip~j1#4" };
    expect(caseHref(key)).toBe("/cases?run=r1&case=trip%7Ej1%234");
    expect(queryOf(caseHref(key).split("?")[1] ?? "").case).toBe("trip~j1#4");
    expect(traceHref(key, 1)).toBe("/trace?run=r1&case=trip%7Ej1%234&step=1");
    expect(traceHref(key)).toBe("/trace?run=r1&case=trip%7Ej1%234");
    expect(agentHref("dev")).toBe("/agent?agent=dev");
    expect(casesHref({ agent: "dev" })).toBe("/cases?agent=dev");
    expect(casesHref({ scope: "r1", filter: "wrong" })).toBe("/cases?in=r1&filter=wrong");
    // A case picked from a list keeps that list.
    expect(caseHref(key, null, { scope: "r1", filter: "wrong" })).toBe(
      "/cases?in=r1&filter=wrong&run=r1&case=trip%7Ej1%234",
    );
    expect(mapHref({ agent: "dev" })).toBe("/map?agent=dev");
    expect(mapHref({ case: "trip~j1#4" })).toBe("/map?case=trip%7Ej1%234");
  });

  it("asks control with the run in the query, never in the path", () => {
    expect(casesPath({ experiment: "e", scope: null, agent: null, filter: "all" })).toBe(
      "/api/cases?experiment=e&filter=all",
    );
    expect(casesPath({ experiment: "e", scope: "r1", agent: "dev", filter: "wrong" })).toBe(
      "/api/cases?experiment=e&run=r1&agent=dev&filter=wrong",
    );
    expect(sessionTracePath("r1", "ep/1", "17")).toBe(
      "/api/episodes/ep%2F1/trace?run=r1&payload=1&after=17",
    );
  });
});

describe("B147.22 a case on the map has its key in the run", () => {
  it("names a journey as <journey id>#<seq of its start>, as note 150 §1 does", () => {
    const log = loadLog("journey-run");
    const cases = casesOf(log, environmentOf(organisationOf("commerce-demo")));
    expect(cases.map((c) => c.key)).toEqual(["shopping_trip~j1#1", "shopping_trip~j2#14"]);
    // The map's own id is unchanged.
    expect(cases.map((c) => c.id)).toEqual(["shopping_trip~j1:1", "shopping_trip~j2:14"]);
  });
});
