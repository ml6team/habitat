// Design note 146 §3 (B146.11, B146.12): the close-up is the default and the whole floor is one
// step out, both at whole-number scales. Binds web/features/146-view.feature.
import { describe, expect, it } from "vitest";
import { TILE } from "../../src/map/atlas";
import {
  closeUp,
  focusPoint,
  glideStep,
  layoutOf,
  openingMode,
  type Size,
  wholeFloor,
} from "../../src/map/camera";
import type { MapEnvironment } from "../../src/map/environment";
import { floorPlan } from "../../src/map/floor-plan";

function made(departments: number, agents = 2): MapEnvironment {
  return {
    id: "made",
    name: "Made",
    departments: Array.from({ length: departments }, (_, d) => ({
      id: `d${d}`,
      name: `D${d}`,
      function: null,
      requester: true,
      agents: Array.from({ length: agents }, (_, a) => `d${d}a${a}`),
      people: [],
    })),
    people: [{ id: "p", role: "reviewer" }],
    processes: [],
  };
}

const PLAN = floorPlan(made(4));
const ROOM: Size = { width: 1920, height: 1080 };
const LAPTOP: Size = { width: 1440, height: 900 };

describe("B146.11 the map opens on the close-up, at a whole-number scale", () => {
  it("is five screen pixels per art pixel for a room, four on a laptop, nine tiles deep", () => {
    const room = layoutOf(PLAN, ROOM, "close", true);
    expect(room).toMatchObject({ scale: 5, bar: 0, strip: 100 });
    expect(room.map).toEqual({ top: 100, height: 9 * TILE * 5 });
    expect(room.band).toEqual({ top: 820, height: 260 });
    const laptop = layoutOf(PLAN, LAPTOP, "close", false);
    expect(laptop).toMatchObject({ scale: 4, bar: 52, strip: 64 });
    expect(laptop.map).toEqual({ top: 116, height: 9 * TILE * 4 });
    expect(laptop.band).toEqual({ top: 692, height: 208 });
    // A laptop screen of the room's size has its top bar too: one step out, so the band keeps
    // room for the sentence and two rows of cases.
    expect(layoutOf(PLAN, ROOM, "close", false)).toMatchObject({ scale: 4, bar: 52 });
  });

  it("keeps a whole scale and a band on any screen", () => {
    for (const size of [
      { width: 1280, height: 720 },
      { width: 1366, height: 768 },
      { width: 1728, height: 1117 },
      { width: 2560, height: 1440 },
      { width: 3840, height: 2160 },
    ]) {
      for (const mode of ["close", "whole"] as const) {
        const layout = layoutOf(PLAN, size, mode, false);
        expect(Number.isInteger(layout.scale) && layout.scale >= 1, `${size.width} ${mode}`).toBe(
          true,
        );
        expect(layout.bar + layout.strip + layout.map.height + layout.band.height).toBe(
          size.height,
        );
        expect(layout.band.height, `${size.width} ${mode}`).toBeGreaterThanOrEqual(96);
        expect(layout.map.top).toBe(layout.bar + layout.strip);
      }
    }
  });

  it("keeps the point in focus in view, in the back half or the front half of the floor", () => {
    const layout = layoutOf(PLAN, ROOM, "close", true);
    const canvas = { width: ROOM.width, height: layout.map.height };
    for (const zone of PLAN.zones) {
      const focus = focusPoint(PLAN, zone.id);
      const view = closeUp(PLAN, canvas, layout.scale, focus);
      expect(view.scale).toBe(5);
      expect(focus.x).toBeGreaterThanOrEqual(view.x);
      expect(focus.x).toBeLessThanOrEqual(view.x + canvas.width / view.scale);
      expect(focus.y).toBeGreaterThanOrEqual(view.y);
      expect(focus.y).toBeLessThanOrEqual(view.y + canvas.height / view.scale);
      // The back half shows from the windows down to the aisle; the front half from the
      // aisle to the front wall.
      expect(view.y).toBe(zone.row === "back" ? 2 * TILE : 9.5 * TILE);
      // The whole of the zone's depth is in view.
      expect(zone.rect.y * TILE).toBeGreaterThanOrEqual(view.y);
      expect((zone.rect.y + zone.rect.h) * TILE).toBeLessThanOrEqual(view.y + 9 * TILE);
    }
  });

  it("does not show more than a tile of ground beyond the wall, and centres a narrow floor", () => {
    const canvas = { width: 1920, height: 720 };
    const left = closeUp(PLAN, canvas, 5, { x: 0, y: 5 * TILE });
    expect(left.x).toBe(-TILE);
    const right = closeUp(PLAN, canvas, 5, { x: PLAN.width * TILE, y: 5 * TILE });
    expect(right.x).toBe(PLAN.width * TILE + TILE - 1920 / 5);
    const narrow = closeUp(PLAN, { width: 3840, height: 720 }, 5, { x: 0, y: 5 * TILE });
    expect(narrow.x).toBe((PLAN.width * TILE - 3840 / 5) / 2);
  });

  it("puts the trunk in view with the back half, for a case on its way", () => {
    const view = closeUp(PLAN, { width: 1920, height: 720 }, 5, {
      x: 200,
      y: PLAN.aisle.trunk * TILE,
    });
    expect(view.y).toBe(2 * TILE);
  });
});

describe("B146.12 the whole floor is one step out", () => {
  it("is three screen pixels per art pixel for a room, two on a laptop, every zone in view", () => {
    const room = layoutOf(PLAN, ROOM, "whole", true);
    expect(room).toMatchObject({ scale: 3, bar: 0, strip: 0 });
    expect(room.map).toEqual({ top: 0, height: PLAN.height * TILE * 3 });
    expect(room.band.height).toBe(168);
    const laptop = layoutOf(PLAN, LAPTOP, "whole", false);
    expect(laptop).toMatchObject({ scale: 2, bar: 52, strip: 0 });
    expect(laptop.map.height).toBe(PLAN.height * TILE * 2);
    for (const [layout, size] of [
      [room, ROOM],
      [laptop, LAPTOP],
    ] as const) {
      const canvas = { width: size.width, height: layout.map.height };
      const view = wholeFloor(PLAN, canvas, layout.scale);
      expect(view.scale).toBe(layout.scale);
      expect(view.x).toBeLessThanOrEqual(0);
      expect(view.x + canvas.width / view.scale).toBeGreaterThanOrEqual(PLAN.width * TILE);
      expect(view.y).toBe(0);
    }
  });

  it("steps the scale down for a floor too wide to fit", () => {
    const wide = floorPlan(made(8, 3));
    const layout = layoutOf(wide, ROOM, "whole", true);
    expect(layout.scale).toBeLessThan(3);
    expect(wide.width * TILE * layout.scale).toBeLessThanOrEqual(ROOM.width);
    expect(layoutOf(wide, ROOM, "close", true).scale).toBe(5);
  });
});

describe("B146.25 the camera moves by the time between two frames", () => {
  const from = { scale: 5, x: 0, y: 32 };
  const to = { scale: 5, x: 200, y: 152 };

  it("is where it looks with no time passed, or nowhere to come from", () => {
    expect(glideStep(null, to, 0.04)).toBe(to);
    expect(glideStep(from, to, 0)).toBe(to);
    expect(glideStep(from, to, -1)).toBe(to);
  });

  it("closes the same share of what is left in the same time, and arrives", () => {
    const one = glideStep(from, to, 0.04);
    expect(one.x).toBeGreaterThan(0);
    expect(one.x).toBeLessThan(200);
    expect((one.y - 32) / 120).toBeCloseTo(one.x / 200);
    // Two frames of 40 ms are one step of 80 ms.
    const two = glideStep(one, to, 0.04);
    expect(two.x).toBeCloseTo(glideStep(from, to, 0.08).x);
    let view = from;
    for (let frame = 0; frame < 50; frame++) view = glideStep(view, to, 0.04);
    expect(view).toBe(to);
  });

  it("gives the same views for the same frames", () => {
    const run = () => {
      const views = [glideStep(null, from, 0)];
      for (let frame = 1; frame < 20; frame++) {
        views.push(glideStep(views.at(-1) ?? null, to, 0.04));
      }
      return views;
    };
    expect(run()).toEqual(run());
  });
});

// Amended 21 Nov 2026: `/map` opens on the whole floor; an address that names the
// close-up, a zone, a case or an agent opens close on it; the room's `/stage` opens close.
describe("B146.11 the opening view, as the address says", () => {
  it("opens /map on the whole floor when the address names nothing", () => {
    expect(openingMode("", false)).toBe("whole");
    expect(openingMode("?experiment=e", false)).toBe("whole");
    expect(openingMode("?view=whole", false)).toBe("whole");
  });

  it("opens /map close on what the address names", () => {
    for (const search of ["?view=close", "?zone=lab", "?case=c1", "?agent=noor"])
      expect(openingMode(search, false), search).toBe("close");
    // The whole floor asked for by name wins over a zone that only marks where to go back in.
    expect(openingMode("?view=whole&zone=lab", false)).toBe("whole");
  });

  it("opens the room's map on the close-up unless the whole floor is asked for", () => {
    expect(openingMode("", true)).toBe("close");
    expect(openingMode("?view=whole", true)).toBe("whole");
  });
});
