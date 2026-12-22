import type { Page } from "@playwright/test";

/** Every figure's tile as the page says it in words: the scene the map derived. */
export async function mirroredTiles(page: Page): Promise<Record<string, string>> {
  return (
    page
      // An agent in the sealed booth is in the scene and is not drawn.
      .locator("[data-testid=figures] [data-figure]:not([data-pose=inside])")
      .evaluateAll((rows) =>
        Object.fromEntries(
          rows.map((row) => [
            row.getAttribute("data-figure") ?? "",
            row.getAttribute("data-tile") ?? "",
          ]),
        ),
      )
  );
}

/** Every figure's tile as the canvas reports it drew them. */
export async function drawnTiles(page: Page): Promise<Record<string, string>> {
  await page.waitForFunction(
    () => {
      const host = document.querySelector<HTMLElement>(".map-canvas");
      // Once nobody walks: the tiles reported are then the scene's.
      return host?.dataset.drawn !== undefined && host.dataset.walking !== "1";
    },
    undefined,
    { timeout: 30_000 },
  );
  // The page's type is its own font file: wait until it is in use.
  await page.evaluate(() => document.fonts.ready);
  return page
    .locator(".map-canvas")
    .evaluate((host) => JSON.parse((host as HTMLElement).dataset.drawn ?? "{}"));
}
