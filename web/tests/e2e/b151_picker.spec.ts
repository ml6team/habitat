// Design note 151 §2 (B151.8, B151.9): picking an experiment in the top bar, in a browser.
// Binds web/features/151-picker.feature. The replay serves one experiment; a second is answered
// here from the recorded responses (tests/e2e/workbench.ts).
import { expect, test } from "@playwright/test";
import {
  type CasesPage,
  casesAnswer,
  copy,
  type ExperimentsView,
  type ExperimentView,
  opened,
  recorded,
  serve,
} from "./workbench";

const one = recorded<ExperimentsView>("experiments");
const shown = one.experiments[0];
const OTHER = "layers-commerce-memory-workstation";
const OTHER_TITLE = "Layers commerce memory workstation";

test("B151.9 with one experiment the title is plain text, with nothing to open", async ({
  page,
}) => {
  await opened(page, "/");
  const name = page.getByTestId("experiment-name");
  await expect(name).toHaveText(shown?.title ?? "");
  expect(await name.evaluate((node) => node.tagName)).toBe("SPAN");
  await expect(page.locator(".bar button")).toHaveCount(0);
});

test("B151.8 with two experiments the title opens the list, and picking one keeps the view", async ({
  page,
}) => {
  if (shown === undefined) throw new Error("the fixture lists no experiment");
  const two: ExperimentsView = {
    default: shown.experiment,
    experiments: [
      {
        experiment: OTHER,
        title: OTHER_TITLE,
        loops: 3,
        running: true,
        last: "2026-10-26T22:24:55Z",
      },
      shown,
    ],
  };
  const view = recorded<ExperimentView>("experiment");
  await serve(page, {
    experiments: two,
    experiment: (url) => {
      const name = decodeURIComponent(url.pathname.split("/").pop() ?? "");
      const found = copy(view);
      return name === OTHER ? { ...found, experiment: OTHER, title: OTHER_TITLE } : found;
    },
    cases: casesAnswer(recorded<CasesPage>("cases")),
  });
  await opened(page, "/cases?filter=wrong");
  const name = page.getByTestId("experiment-name");
  await expect(name).toHaveText(shown.title);
  await expect(name).toHaveAttribute("aria-expanded", "false");

  await name.click();
  await expect(name).toHaveAttribute("aria-expanded", "true");
  const rows = page.getByTestId("experiments").locator("li a");
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0)).toContainText(OTHER_TITLE);
  await expect(rows.nth(0)).toContainText("3 learning loops");
  await expect(rows.nth(0)).toContainText("changed 26 Oct");
  await expect(rows.nth(0)).toContainText("running");
  await expect(rows.nth(1)).toHaveAttribute("aria-current", "true");
  await expect(rows.nth(1)).not.toContainText("running");

  await rows.nth(0).click();
  await expect(page.getByTestId("experiments")).toHaveCount(0);
  const address = new URL(page.url());
  expect(address.pathname).toBe("/cases");
  expect(address.searchParams.get("experiment")).toBe(OTHER);
  expect(address.searchParams.get("filter")).toBe("wrong");
  await expect(page.getByTestId("workbench")).toHaveAttribute("data-view", "cases");
  await expect(name).toHaveText(OTHER_TITLE);
  const links = await page
    .locator(".bar nav a")
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("href") ?? ""));
  expect(links.every((link) => link.includes(`experiment=${OTHER}`))).toBe(true);

  await name.click();
  await expect(page.getByTestId("experiments")).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("experiments")).toHaveCount(0);
  await expect(name).toBeFocused();
});
