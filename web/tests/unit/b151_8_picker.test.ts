// Design note 151 §2 (B151.8, B151.9): the top bar's experiment and its list, pure. Binds
// web/features/151-picker.feature.
import { describe, expect, it } from "vitest";
import { navOf, pickedHref } from "../../src/workbench/address";
import { pickerOf } from "../../src/workbench/view/Frame";
import { recorded, type Schemas } from "./workbench-fixture";

type List = Schemas["ExperimentsView"];
const one = recorded<List>("experiments");
const first = one.experiments[0];
if (first === undefined) throw new Error("the fixture lists no experiment");
const two: List = {
  default: first.experiment,
  experiments: [
    {
      experiment: "layers-commerce-memory-workstation",
      title: "Layers commerce memory workstation",
      loops: 3,
      running: true,
      last: "2026-10-26T22:24:55Z",
    },
    first,
  ],
};

describe("B151.9 with one experiment the title is not a menu", () => {
  it("is the experiment's title, plain", () => {
    const picker = pickerOf(one, first.experiment, null, "UTC");
    expect(picker.menu).toBe(false);
    expect(picker.title).toBe(first.title);
  });

  it("shows even when the title is the name", () => {
    const bare: List = { ...one, experiments: [{ ...first, title: first.experiment }] };
    expect(pickerOf(bare, first.experiment, null, "UTC").title).toBe(first.experiment);
  });

  it("falls back to the shown experiment's title when the list cannot be read", () => {
    const picker = pickerOf(null, first.experiment, "Shown title", "UTC");
    expect(picker).toEqual({ title: "Shown title", menu: false, rows: [] });
  });
});

describe("B151.8 with two experiments the title opens the list", () => {
  const picker = pickerOf(two, first.experiment, null, "UTC");

  it("is a menu listing every experiment in control's order", () => {
    expect(picker.menu).toBe(true);
    expect(picker.rows.map((row) => row.experiment)).toEqual([
      "layers-commerce-memory-workstation",
      first.experiment,
    ]);
  });

  it("gives each its title, its learning loops and when it last changed", () => {
    expect(picker.rows[0]).toEqual({
      experiment: "layers-commerce-memory-workstation",
      title: "Layers commerce memory workstation",
      detail: "3 learning loops · changed 26 Oct, 22:24",
      running: true,
      current: false,
    });
  });

  it("marks the shown one, and the title is its", () => {
    expect(picker.rows.filter((row) => row.current).map((row) => row.experiment)).toEqual([
      first.experiment,
    ]);
    expect(picker.title).toBe(first.title);
  });

  it("picking keeps the view and the rest of the address", () => {
    expect(pickedHref("/cases", "?filter=wrong&in=r1", "other")).toBe(
      "/cases?filter=wrong&in=r1&experiment=other",
    );
    expect(pickedHref("/trace", "?experiment=a&run=r&case=c%23132&step=1", "b")).toBe(
      "/trace?experiment=b&run=r&case=c%23132&step=1",
    );
    expect(pickedHref("/", "", "other")).toBe("/?experiment=other");
  });

  it("every link of the top bar keeps it", () => {
    expect(navOf("cases", "other").every((link) => link.href.includes("experiment=other"))).toBe(
      true,
    );
  });
});
