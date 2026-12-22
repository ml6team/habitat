// Starts Phaser in a DOM element and returns a handle that accepts frames (design note 146 §8).
// The tiles it has drawn are published on the element (`data-drawn`), read-only, once nobody
// walks (`data-walking`) (B146.13).
import * as Phaser from "phaser";
import type { AtlasMeta } from "../atlas";
import { type Drawn, type FloorFrame, FloorScene } from "./FloorScene";

export interface FloorHandle {
  show(frame: FloorFrame): void;
  /** The canvas takes its host's size; call when the host's size changed. */
  resize(): void;
  destroy(): void;
}

/** The ground outside the wall, where no tile is painted. */
const GROUND = "#8fb573";

export function mountFloor(host: HTMLElement, image: string, meta: AtlasMeta): FloorHandle {
  // While somebody walks the tiles last reported stand, and the host says so.
  const publish = (drawn: Drawn) => {
    host.dataset.walking = drawn.tiles === null ? "1" : "0";
    if (drawn.tiles !== null) host.dataset.drawn = JSON.stringify(drawn.tiles);
  };
  const scene = new FloorScene(image, meta, publish);
  const game = new Phaser.Game({
    type: Phaser.AUTO,
    parent: host,
    width: Math.max(1, host.clientWidth),
    height: Math.max(1, host.clientHeight),
    backgroundColor: GROUND,
    banner: false,
    pixelArt: true,
    scale: { mode: Phaser.Scale.NONE },
    scene,
  });
  return {
    show: (frame) => scene.show(frame),
    resize: () => game.scale.resize(Math.max(1, host.clientWidth), Math.max(1, host.clientHeight)),
    destroy: () => game.destroy(true),
  };
}
