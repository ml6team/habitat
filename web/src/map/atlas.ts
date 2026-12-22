// Design note 146 §8: what the compiled atlas says about each sprite. `web/scripts/art.ts` writes
// it beside the atlas image; the map's renderer reads it. Types and names only, no drawing.
import type { BusinessFunction } from "../floor/contract";

/** One tile of the floor, in art pixels. */
export const TILE = 16;

export type SpriteLayer = "floor" | "wall" | "object" | "overlay" | "character";

export interface AtlasPlace {
  readonly x: number;
  readonly y: number;
}

export interface AtlasSprite {
  readonly layer: SpriteLayer;
  /** The picture's size, in art pixels; every frame has it. */
  readonly width: number;
  readonly height: number;
  /** The tiles it stands on. */
  readonly footprint: readonly [number, number];
  /** The pixel of the picture that sits on the footprint's top-left corner. */
  readonly origin: readonly [number, number];
  /** A nudge to the paint order inside a row; a higher one paints later. */
  readonly zbias: number;
  /** Frames per second when its frames animate; 0 when they do not. */
  readonly fps: number;
  readonly variants: readonly string[];
  /** By `frameKey`: where each frame, and each frame of each variant, lies in the atlas. */
  readonly frames: Readonly<Record<string, AtlasPlace>>;
}

export interface AtlasMeta {
  readonly tile: number;
  readonly width: number;
  readonly height: number;
  readonly sprites: Readonly<Record<string, AtlasSprite>>;
}

/** A frame's key in `AtlasSprite.frames`: its name, and its variant's after an `@`. */
export function frameKey(frame: string, variant: string | null = null): string {
  return variant === null ? frame : `${frame}@${variant}`;
}

/** The sprite that stands for a business function (B146.22): one prop per function. */
export function propOfFunction(id: BusinessFunction): string {
  return `fn-${id.replaceAll("_", "-")}`;
}

/** Where the build puts the atlas, under the app's public files. */
export const ATLAS_IMAGE = "/art/atlas.png";
export const ATLAS_META = "/art/atlas.json";
