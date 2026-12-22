// The map's only Phaser code, with `mount.ts` (design note 146 §8). It paints what the pure
// functions hand it (`floorPicture`, `figureDraw`, `legFills`, `caseDraws`) from the atlas, in
// art pixels, and reports the tiles its figures stand on. It holds no state of the run and
// decides nothing.
import * as Phaser from "phaser";
import { type AtlasMeta, TILE } from "../atlas";
import type { View } from "../camera";
import type { Draw, Fill, FloorPicture } from "../picture";

export const ATLAS = "atlas";

export interface FigureDraw {
  readonly id: string;
  readonly draw: Draw;
}

/** The whole floor in a corner of the canvas, in screen pixels. */
export interface Inset {
  readonly left: number;
  readonly top: number;
  readonly width: number;
  readonly height: number;
  /** Screen pixels per art pixel. */
  readonly zoom: number;
}

/** One state of the canvas. `floor` changes only when the floor's picture does. */
export interface FloorFrame {
  readonly floor: string;
  readonly picture: FloorPicture;
  readonly figures: readonly FigureDraw[];
  /** What changes with the run: the process line, the trays and the case files. */
  readonly draws: readonly Draw[];
  readonly fills: readonly Fill[];
  readonly view: View;
  readonly inset: Inset | null;
  /** Somebody is on the way: the tiles are reported again once nobody is (B146.13). */
  readonly walking: boolean;
}

export interface Drawn {
  /** Each figure's id to the tile it stands on, as `x,y`; none while somebody walks. */
  readonly tiles: Readonly<Record<string, string>> | null;
}

function frameName(draw: Draw): string {
  return `${draw.sprite}/${draw.frame}`;
}

function colourOf(hex: string): number {
  return Number.parseInt(hex.slice(1, 7), 16);
}

export class FloorScene extends Phaser.Scene {
  private pending: FloorFrame | null = null;
  private ready = false;
  private floor: string | null = null;
  private moving = "";
  private readonly still: Phaser.GameObjects.GameObject[] = [];
  private readonly changing: Phaser.GameObjects.GameObject[] = [];
  private readonly figures = new Map<string, Phaser.GameObjects.Image>();
  private mini: Phaser.Cameras.Scene2D.Camera | null = null;
  private readonly image: string;
  private readonly meta: AtlasMeta;
  private readonly publish: (drawn: Drawn) => void;

  constructor(image: string, meta: AtlasMeta, publish: (drawn: Drawn) => void) {
    super({ key: "floor" });
    this.image = image;
    this.meta = meta;
    this.publish = publish;
  }

  preload(): void {
    this.load.image(ATLAS, this.image);
  }

  create(): void {
    const texture = this.textures.get(ATLAS);
    for (const [name, sprite] of Object.entries(this.meta.sprites)) {
      for (const [frame, at] of Object.entries(sprite.frames)) {
        texture.add(`${name}/${frame}`, 0, at.x, at.y, sprite.width, sprite.height);
      }
    }
    this.cameras.main.setOrigin(0, 0);
    this.ready = true;
    if (this.pending) this.show(this.pending);
  }

  show(frame: FloorFrame): void {
    this.pending = frame;
    if (!this.ready) return;
    if (frame.floor !== this.floor) this.paintFloor(frame);
    this.paintChanging(frame);
    const seen = new Set<string>();
    for (const { id, draw } of frame.figures) {
      seen.add(id);
      const image =
        this.figures.get(id) ?? this.add.image(0, 0, ATLAS, frameName(draw)).setOrigin(0, 0);
      this.figures.set(id, image);
      image
        .setFrame(frameName(draw))
        .setFlipX(draw.flip === true)
        .setPosition(draw.x, draw.y)
        .setDepth(draw.depth);
    }
    for (const [id, image] of this.figures) {
      if (seen.has(id)) continue;
      image.destroy();
      this.figures.delete(id);
    }
    // Whole pixels at rest; between two views the zoom passes through fractions.
    this.cameras.main
      .setRoundPixels(Number.isInteger(frame.view.scale))
      .setZoom(frame.view.scale)
      .setScroll(frame.view.x, frame.view.y);
    this.showInset(frame.inset);
    if (frame.walking) this.publish({ tiles: null });
    else this.report();
  }

  private paintFloor(frame: FloorFrame): void {
    for (const object of this.still.splice(0)) object.destroy();
    for (const fill of frame.picture.fills) this.still.push(this.rectangle(fill));
    for (const draw of frame.picture.draws) this.still.push(this.picture(draw));
    this.floor = frame.floor;
  }

  private paintChanging(frame: FloorFrame): void {
    const key = JSON.stringify([frame.draws, frame.fills]);
    if (key === this.moving) return;
    for (const object of this.changing.splice(0)) object.destroy();
    for (const fill of frame.fills) this.changing.push(this.rectangle(fill));
    for (const draw of frame.draws) this.changing.push(this.picture(draw));
    this.moving = key;
  }

  private rectangle(fill: Fill): Phaser.GameObjects.Rectangle {
    return this.add
      .rectangle(fill.x, fill.y, fill.w, fill.h, colourOf(fill.colour))
      .setOrigin(0, 0)
      .setDepth(fill.depth);
  }

  private picture(draw: Draw): Phaser.GameObjects.Image {
    return this.add
      .image(draw.x, draw.y, ATLAS, frameName(draw))
      .setOrigin(0, 0)
      .setDepth(draw.depth);
  }

  private showInset(inset: Inset | null): void {
    if (!inset) {
      if (this.mini) this.cameras.remove(this.mini);
      this.mini = null;
      return;
    }
    this.mini ??= this.cameras.add(0, 0, 1, 1).setOrigin(0, 0).setScroll(0, 0);
    this.mini.setViewport(inset.left, inset.top, inset.width, inset.height).setZoom(inset.zoom);
  }

  /** B146.13: the tiles the figures are drawn on, read back from the canvas's own objects. */
  private report(): void {
    const tiles: Record<string, string> = {};
    for (const [id, image] of this.figures) {
      tiles[id] = `${Math.round(image.x / TILE)},${Math.round((image.y + TILE) / TILE)}`;
    }
    this.publish({ tiles });
  }
}
