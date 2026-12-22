// Design note 146 §6 (B146.13, B146.19): figures walk while a replay plays, and only then.
// Binds the last scenario of web/features/146-motion.feature.
import { expect, type Page, test } from "@playwright/test";
import { drawnTiles, mirroredTiles } from "./map";

function walking(page: Page) {
  return page.locator(".map-canvas");
}

test("B146.19 nobody walks while the clock stands still", async ({ page }) => {
  // Opened at its end, held at a second, and moved to a moment: every figure is on its tile.
  for (const path of ["/map", "/stage?t=12", "/stage?t=31.5"]) {
    await page.goto(path);
    expect(await drawnTiles(page)).toEqual(await mirroredTiles(page));
    await expect(walking(page)).toHaveAttribute("data-walking", "0");
  }
  await page.goto("/map");
  await drawnTiles(page);
  await page
    .getByTestId("moments")
    .getByRole("button", { name: "Active lab", exact: true })
    .click();
  await page.waitForTimeout(600);
  await expect(walking(page)).toHaveAttribute("data-walking", "0");
  expect(await drawnTiles(page)).toEqual(await mirroredTiles(page));
});

test("B146.13 a figure walks when a logged event moves it, and the tiles settle", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/map");
  await drawnTiles(page);
  await page.getByTestId("moments").getByRole("button", { name: /^Play/ }).click();
  // Somebody is on the way within the first moments of the replay.
  await expect(walking(page)).toHaveAttribute("data-walking", "1", { timeout: 30_000 });
  // Paused, the clock stands still: nobody walks, and the canvas's tiles are the scene's.
  await page
    .getByTestId("moments")
    .getByRole("button", { name: /^Pause/ })
    .click();
  await expect(walking(page)).toHaveAttribute("data-walking", "0");
  expect(await drawnTiles(page)).toEqual(await mirroredTiles(page));
  expect(errors).toEqual([]);
});
