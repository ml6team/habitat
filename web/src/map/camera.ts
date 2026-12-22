// Design note 146 §3 (B146.11, B146.12): what the screen shows of the floor. The close-up is
// nine tiles of the floor's depth, the back half or the front half, staying where the case in
// focus is. The whole floor shows every zone. On a laptop `/map` opens on the whole floor
// (amended 21 Nov 2026); the room's `/stage` opens on the close-up. Scale steps are whole
// numbers, so art pixels stay square. Pure.
import { TILE } from "./atlas";
import type { FloorPlan } from "./floor-plan";

export interface Size {
  readonly width: number;
  readonly height: number;
}

export interface Point {
  readonly x: number;
  readonly y: number;
}

export interface View {
  /** Whole screen pixels per art pixel. */
  readonly scale: number;
  /** The art pixel at the canvas's top-left corner. */
  readonly x: number;
  readonly y: number;
}

export type ViewMode = "close" | "whole";

/** The view an address opens on (B146.11, amended 21 Nov 2026). `/map` opens on the whole
 * floor unless its address names the close-up, a zone, a case or an agent; the room's map
 * opens on the close-up unless the whole floor is asked for. */
export function openingMode(search: string, room: boolean): ViewMode {
  const params = new URLSearchParams(search);
  const view = params.get("view");
  if (view === "whole") return "whole";
  if (view === "close" || room) return "close";
  return ["zone", "case", "agent"].some((key) => params.get(key)) ? "close" : "whole";
}

/** The page from top to bottom, in screen pixels: the top bar, the strip, the map, the band. */
export interface Layout {
  readonly mode: ViewMode;
  readonly scale: number;
  /** The page's unit: 1 on a conference screen, 0.64 on a laptop; type and spacing scale by it. */
  readonly unit: number;
  readonly bar: number;
  readonly strip: number;
  readonly map: { readonly top: number; readonly height: number };
  readonly band: { readonly top: number; readonly height: number };
}

/** The close-up shows this many tiles of the floor's depth. */
export const CLOSE_TILES = 9;
/** Where the close-up starts for the back half and for the front half of the floor, in tiles. */
const BACK_HALF = 2;
const FRONT_HALF = 9.5;

/** 1 at 1920 wide and beyond, 0.64 at 1440 and below, as the approved frames; even between. */
function unitOf(width: number): number {
  if (width >= 1920) return 1;
  if (width <= 1440) return 0.64;
  return 0.64 + ((width - 1440) / 480) * 0.36;
}

/** The band's least height with an experiment's transport and timeline in it (note 152): 300 px
 * at 1440 by 900, growing with the page's unit. */
export function transportBand(unit: number): number {
  return Math.round((300 * unit) / 0.64);
}

/** The page's layout for a screen. `room` is the map for a room: no top bar. `transport` makes
 * room in the band for an experiment's transport and timeline (note 152): the close-up gives up
 * rows of aisle for it. */
export function layoutOf(
  plan: FloorPlan,
  screen: Size,
  mode: ViewMode,
  room: boolean,
  transport = false,
): Layout {
  const unit = unitOf(screen.width);
  const bar = room ? 0 : 52;
  const band = transport ? transportBand(unit) : 0;
  if (mode === "close") {
    const strip = Math.round(100 * unit);
    // Room for the sentence and two rows of cases.
    const least = Math.round(250 * unit);
    const scale = Math.max(
      1,
      Math.floor((screen.height - bar - strip - least) / (CLOSE_TILES * TILE)),
    );
    const height = Math.min(
      CLOSE_TILES * TILE * scale,
      screen.height - bar - strip - Math.max(96, band),
    );
    const top = bar + strip;
    return {
      mode,
      scale,
      unit,
      bar,
      strip,
      map: { top, height },
      band: { top: top + height, height: screen.height - top - height },
    };
  }
  const least = Math.max(Math.round(160 * unit), band);
  const scale = Math.max(
    1,
    Math.min(
      Math.floor(screen.width / (plan.width * TILE)),
      Math.floor((screen.height - bar - least) / (plan.height * TILE)),
    ),
  );
  const height = Math.min(plan.height * TILE * scale, screen.height - bar - Math.max(96, band));
  return {
    mode,
    scale,
    unit,
    bar,
    strip: 0,
    map: { top: bar, height },
    band: { top: bar + height, height: screen.height - bar - height },
  };
}

/** The whole floor, centred across the canvas, its back wall at the top. */
export function wholeFloor(plan: FloorPlan, canvas: Size, scale: number): View {
  return { scale, x: Math.round((plan.width * TILE - canvas.width / scale) / 2), y: 0 };
}

/** The close-up on a point of the floor: the half of the floor the point is in, the point as
 * near the middle as the walls allow. */
export function closeUp(plan: FloorPlan, canvas: Size, scale: number, focus: Point): View {
  const wide = canvas.width / scale;
  const floor = plan.width * TILE;
  const least = -TILE;
  const most = floor + TILE - wide;
  const x = most < least ? (floor - wide) / 2 : Math.min(Math.max(focus.x - wide / 2, least), most);
  const front = focus.y >= (plan.aisle.bottom + 1) * TILE;
  return { scale, x: Math.round(x), y: (front ? FRONT_HALF : BACK_HALF) * TILE };
}

/** How long the camera takes to get most of the way to where it looks, in seconds. */
export const GLIDE_SECONDS = 0.45;

/** The view `dt` seconds on, on its way from `from` to `to`: it closes the same share of what
 * is left in the same time, so it eases in. Pure: a capture steps it by the time between two
 * frames (B146.25). With no time passed, or nowhere to come from, it is at `to`. */
export function glideStep(from: View | null, to: View, dt: number): View {
  if (!from || dt <= 0) return to;
  const share = 1 - 2 ** ((-10 * dt) / GLIDE_SECONDS);
  const next = {
    scale: from.scale + (to.scale - from.scale) * share,
    x: from.x + (to.x - from.x) * share,
    y: from.y + (to.y - from.y) * share,
  };
  const near =
    Math.abs(next.x - to.x) < 0.5 &&
    Math.abs(next.y - to.y) < 0.5 &&
    Math.abs(next.scale - to.scale) < 0.01;
  return near ? to : next;
}

/** The point the camera goes to for somebody on the way: the tile they are on, so a walk is
 * in view from where it starts to where it ends. */
export function walkerPoint(tile: Point): Point {
  return { x: (tile.x + 0.5) * TILE, y: (tile.y + 0.5) * TILE };
}

/** The point of a zone the camera goes to: the middle of its carpet. */
export function focusPoint(plan: FloorPlan, zone: string | null): Point {
  const found = plan.zones.find((z) => z.id === zone) ?? plan.zones[0];
  if (!found) return { x: 0, y: 0 };
  return {
    x: (found.rect.x + found.rect.w / 2) * TILE,
    y: (found.rect.y + found.rect.h / 2) * TILE,
  };
}

/** Where the close-up is on the whole floor, as fractions of the floor: the inset's frame. */
export function insetFrame(
  plan: FloorPlan,
  canvas: Size,
  view: View,
): {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
} {
  const floor = { width: plan.width * TILE, height: plan.height * TILE };
  const left = Math.max(0, view.x) / floor.width;
  const top = Math.max(0, view.y) / floor.height;
  return {
    left,
    top,
    width: Math.min(1 - left, canvas.width / view.scale / floor.width),
    height: Math.min(1 - top, canvas.height / view.scale / floor.height),
  };
}
