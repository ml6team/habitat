import { describe, expect, it } from "vitest";
import { adoptionRequest, adoptPath } from "../../src/replay/adoptions";

// Note 119 and 055 amendments of 21 Oct 2026: adopting from the page.
describe("B119.25 and B119.26: the page's adoption request", () => {
  it("posts to the baseline's adopt route", () => {
    expect(adoptPath("commerce")).toBe("/api/baselines/commerce/adopt");
    expect(adoptPath("retail principal")).toBe("/api/baselines/retail%20principal/adopt");
  });

  it("cites the run only when it incorporates one", () => {
    expect(adoptionRequest("new_scan", "exp-1", " first scan ")).toEqual({
      reason: "new_scan",
      cites: [],
      note: "first scan",
    });
    expect(adoptionRequest("incorporate", " exp-1 ", "")).toEqual({
      reason: "incorporate",
      cites: ["exp-1"],
      note: "",
    });
  });
});
