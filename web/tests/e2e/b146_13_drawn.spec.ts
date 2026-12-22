// Design note 146 (B146.13): the tile a figure is drawn on equals its tile in the scene.
// Binds the last scenario of web/features/146-scene.feature.
import { expect, test } from "@playwright/test";
import { drawnTiles, mirroredTiles } from "./map";

test("B146.13 the canvas draws every figure on the scene's tile", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(String(error)));
  await page.goto("/map");
  const drawn = await drawnTiles(page);
  const scene = await mirroredTiles(page);
  expect(Object.keys(scene).length).toBeGreaterThan(0);
  expect(drawn).toEqual(scene);
  // The canvas says what it shows to a reader who cannot see it.
  await expect(page.getByRole("img")).toHaveAccessibleName(/^The floor of .+: .+\.$/);
  expect(errors).toEqual([]);
});

test("B146.13 the canvas keeps whole pixels and fills its box at both sizes", async ({ page }) => {
  for (const size of [
    { width: 1440, height: 900 },
    { width: 1920, height: 1080 },
  ]) {
    await page.setViewportSize(size);
    await page.goto("/map");
    await drawnTiles(page);
    const canvas = await page.locator(".map-canvas canvas").boundingBox();
    expect(canvas?.width).toBe(size.width);
    const scrolls = await page.evaluate(
      () =>
        document.documentElement.scrollHeight > window.innerHeight ||
        document.documentElement.scrollWidth > window.innerWidth,
    );
    expect(scrolls).toBe(false);
  }
});
