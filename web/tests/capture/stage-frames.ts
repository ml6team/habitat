// The room's replay, rendered from a frame number (design note 146, B146.25). The map opens
// for a capture (`/stage?capture=1`), where no wall clock moves it; each frame sets its clock
// to `frame / fps` seconds, waits until the page shows that second, and takes JPEG stills until
// two in a row agree. A figure on its way is where that second puts it, and the camera moves by
// the time between two frames, so the same run, length and frame rate give the same stills,
// which `make stage-video` pipes to an encoder and lists, one SHA-256 per frame, in
// `frames.sha256`: two renders are compared by that list.
import { createHash } from "node:crypto";
import { expect, type Page } from "@playwright/test";

export const STAGE_SIZE = { width: 1920, height: 1080 } as const;

/** The browser a render runs in draws in software, in one colour profile, without partial
 * repaints: the GPU's compositing of the floor's canvas under the page's words is not the same
 * from one render to the next, and these flags make it so. */
export const STAGE_BROWSER_ARGS = [
  "--disable-gpu",
  "--force-color-profile=srgb",
  "--disable-partial-raster",
  "--disable-lcd-text",
];

export interface StageRender {
  readonly seconds: number;
  readonly fps: number;
}

/** Opens the room's replay held for a capture and returns its timed length in seconds. */
export async function openForCapture(page: Page, render: StageRender): Promise<number> {
  await page.setViewportSize(STAGE_SIZE);
  await page.goto(`/stage?capture=1&seconds=${render.seconds}`);
  const map = page.getByTestId("map");
  await expect(map).toHaveAttribute("data-clock", "0.000", { timeout: 60_000 });
  // Phaser draws the floor once it has loaded; a frame is never taken before.
  await page.locator(".map-canvas canvas").waitFor({ timeout: 30_000 });
  await page.waitForFunction(
    () => document.querySelector<HTMLElement>(".map-canvas")?.dataset.walking !== undefined,
    undefined,
    { timeout: 30_000 },
  );
  await page.evaluate(() => document.fonts.ready);
  return Number(await map.getAttribute("data-total"));
}

/** Renders frame `frame`: the clock at `frame / fps`, two paints later. */
export async function renderFrame(page: Page, frame: number, fps: number): Promise<Buffer> {
  const seconds = frame / fps;
  await page.evaluate((t) => {
    (window as unknown as { __mapSeek: (s: number) => void }).__mapSeek(t);
  }, seconds);
  await expect(page.getByTestId("map")).toHaveAttribute("data-clock", seconds.toFixed(3));
  // The floor draws on its own frame loop: a still counts once two stills, two paints apart,
  // agree, so a busy machine that paints late cannot change a frame.
  let before: Buffer | null = null;
  for (let attempt = 0; attempt < SETTLE_ATTEMPTS; attempt += 1) {
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    const still = await page.screenshot(STILL);
    if (before?.equals(still)) return still;
    before = still;
  }
  throw new Error(`frame ${frame} did not settle`);
}

const STILL = { type: "jpeg", quality: 92, animations: "disabled", caret: "hide" } as const;
const SETTLE_ATTEMPTS = 20;

export function frameHash(still: Buffer): string {
  return createHash("sha256").update(still).digest("hex");
}

/** How many frames a render of `seconds` at `fps` holds: the last one at the replay's end. */
export function frameCount(seconds: number, fps: number): number {
  return Math.round(seconds * fps) + 1;
}
