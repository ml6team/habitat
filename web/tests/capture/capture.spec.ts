// `habitat capture` (design note 146, B146.24): stills of the map at the project's size, the
// close-up, the whole floor and one per key moment, each with nobody on the way; then a short
// video of the room's replay. Against a replay only; output in test-results/capture/<size>/
// (gitignored).
import { mkdirSync } from "node:fs";
import { expect, type Page, test } from "@playwright/test";
import { SIZES, slug } from "./sizes";

const OUT = process.env.HABITAT_CAPTURE_OUT ?? "test-results/capture";
/** How long the short video's replay takes, in seconds. */
const VIDEO_SECONDS = Number(process.env.HABITAT_CAPTURE_SECONDS ?? 30);

function size(name: string) {
  const found = SIZES.find((s) => s.name === name);
  if (found === undefined) throw new Error(`no capture size ${name}`);
  return found;
}

/** The map is drawn, in its own type, and nobody is on the way. */
async function settled(page: Page): Promise<void> {
  await page.waitForFunction(
    () => {
      const host = document.querySelector<HTMLElement>(".map-canvas");
      return host?.dataset.drawn !== undefined && host.dataset.walking !== "1";
    },
    undefined,
    { timeout: 60_000 },
  );
  await page.evaluate(() => document.fonts.ready);
  // The camera glides to where it looks; a still is taken once it is there.
  await page.waitForTimeout(900);
}

test("stills of the map", async ({ page }, info) => {
  const folder = `${OUT}/${info.project.name}`;
  mkdirSync(folder, { recursive: true });
  const still = (name: string) =>
    page.screenshot({ path: `${folder}/${name}.png`, animations: "disabled", caret: "hide" });

  await page.goto("/map");
  await settled(page);
  await still("01-close-up");
  await page.goto("/map?view=whole");
  await settled(page);
  await still("02-whole-floor");

  // One still per key moment: a moment is a button, and the replay holds on it.
  await page.goto("/map");
  await settled(page);
  const moments = page.getByTestId("moments").locator("li button");
  const names = await moments.allInnerTexts();
  for (const [index, name] of names.entries()) {
    await moments.nth(index).click();
    await settled(page);
    await expect(page.locator(".map-canvas")).toHaveAttribute("data-walking", "0");
    await still(`${String(index + 3).padStart(2, "0")}-${slug(name)}`);
  }
});

test("a short video of the room's replay", async ({ browser, baseURL }, info) => {
  const { width, height } = size(info.project.name);
  const dir = `${OUT}/${info.project.name}/video`;
  const context = await browser.newContext({
    ...(baseURL === undefined ? {} : { baseURL }),
    viewport: { width, height },
    recordVideo: { dir, size: { width, height } },
  });
  const page = await context.newPage();
  await page.goto(`/stage?seconds=${VIDEO_SECONDS}`);
  await page.locator(".map-canvas canvas").waitFor({ timeout: 30_000 });
  // The replay starts by itself and may be lengthened to fit its holds: wait until its end.
  await page.waitForTimeout((VIDEO_SECONDS + 4) * 1000);
  await context.close();
});
