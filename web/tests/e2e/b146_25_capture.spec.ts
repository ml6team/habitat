// Design note 146, step 7 (B146.25): the room's replay opened for a capture is driven by the
// frame number, never by the wall clock. Binds web/features/146-capture.feature.
import { expect, type Page, test } from "@playwright/test";

const ROOM = { width: 1920, height: 1080 };
const FPS = 10;
const FRAMES = 60;

async function openForCapture(page: Page): Promise<void> {
  await page.setViewportSize(ROOM);
  await page.goto("/stage?capture=1&seconds=40");
  await expect(page.getByTestId("map")).toHaveAttribute("data-clock", "0.000");
  await page.waitForFunction(
    () => document.querySelector<HTMLElement>(".map-canvas")?.dataset.walking !== undefined,
    undefined,
    { timeout: 30_000 },
  );
  await page.evaluate(() => document.fonts.ready);
  // The words over the floor are compared by their boxes, the floor by its pixels.
  await page.addStyleTag({ content: ".over { visibility: hidden !important; }" });
}

/** Every frame's floor pixels, words with their boxes, and whether somebody walks. */
async function render(page: Page) {
  const frames: { floor: Buffer; words: string[]; walking: string | null }[] = [];
  for (let frame = 0; frame < FRAMES; frame++) {
    const second = frame / FPS;
    await page.evaluate((t) => {
      (window as unknown as { __mapSeek: (s: number) => void }).__mapSeek(t);
    }, second);
    await expect(page.getByTestId("map")).toHaveAttribute("data-clock", second.toFixed(3));
    await page.evaluate(
      () =>
        new Promise<void>((resolve) =>
          requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
        ),
    );
    frames.push({
      floor: await page.locator(".floor").screenshot(),
      words: await page.evaluate(() =>
        [...document.querySelectorAll(".page *")]
          .filter((node) => node.children.length === 0 && (node.textContent ?? "").trim() !== "")
          .map((node) => {
            const r = node.getBoundingClientRect();
            return [node.textContent, r.left, r.top, r.width, r.height].join("|");
          }),
      ),
      walking: await page.locator(".map-canvas").getAttribute("data-walking"),
    });
  }
  return frames;
}

test("B146.25 a capture is driven by the frame number, and renders the same frames twice", async ({
  page,
}) => {
  test.setTimeout(180_000);
  await openForCapture(page);
  // It does not start by itself, and it says how long it is.
  const map = page.getByTestId("map");
  expect(Number(await map.getAttribute("data-total"))).toBeGreaterThanOrEqual(40);
  await page.waitForTimeout(800);
  await expect(map).toHaveAttribute("data-clock", "0.000");

  const first = await render(page);
  // Somebody is on the way in some frame, and standing still in another.
  expect(first.some((f) => f.walking === "1")).toBe(true);
  expect(first.some((f) => f.walking === "0")).toBe(true);

  await openForCapture(page);
  const second = await render(page);
  for (const [index, frame] of first.entries()) {
    expect(second[index]?.words, `frame ${index}`).toEqual(frame.words);
    expect(second[index]?.floor.equals(frame.floor), `frame ${index}`).toBe(true);
  }
});
