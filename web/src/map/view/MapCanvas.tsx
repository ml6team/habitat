"use client";

// The canvas the floor is painted on (design note 146). It hands the Phaser adapter what the
// pure functions derived and keeps the canvas the size of its box.
import { useEffect, useRef, useState } from "react";
import type { AtlasMeta } from "../atlas";
import { ATLAS_IMAGE } from "../atlas";
import type { FloorFrame } from "../phaser/FloorScene";
import type { FloorHandle } from "../phaser/mount";

export interface MapCanvasProps {
  readonly atlas: AtlasMeta;
  readonly frame: FloorFrame;
  /** What the canvas shows, in words, for a reader who cannot see it. */
  readonly label: string;
}

export function MapCanvas({ atlas, frame, label }: MapCanvasProps) {
  const host = useRef<HTMLDivElement>(null);
  const handle = useRef<FloorHandle | null>(null);
  const [mounted, setMounted] = useState(0);

  useEffect(() => {
    const element = host.current;
    if (!element) return;
    let gone = false;
    // Phaser needs a window: it is loaded in the browser only.
    void import("../phaser/mount").then(({ mountFloor }) => {
      if (gone) return;
      handle.current = mountFloor(element, ATLAS_IMAGE, atlas);
      setMounted((n) => n + 1);
    });
    const observer = new ResizeObserver(() => {
      handle.current?.resize();
      setMounted((n) => n + 1);
    });
    observer.observe(element);
    return () => {
      gone = true;
      observer.disconnect();
      handle.current?.destroy();
      handle.current = null;
    };
  }, [atlas]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: `mounted` repaints after the canvas exists or changes size
  useEffect(() => {
    handle.current?.show(frame);
  }, [frame, mounted]);

  return <div ref={host} className="map-canvas" role="img" aria-label={label} />;
}
