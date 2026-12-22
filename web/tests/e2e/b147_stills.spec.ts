// Design note 147, step 7: stills of each workbench page as the replay of the fixture export
// serves it, at a laptop's size and at the widest the pages hold, into
// test-results/capture/workbench/ (gitignored). One more still of Decisions shows what the
// export lacks: requests decided before and the change between two verification maps.
// Regenerate with `node_modules/.bin/playwright test b147_stills --project=workbench` from
// web/, after `make web-build`.
import { mkdirSync } from "node:fs";
import { type Page, test } from "@playwright/test";
import {
  type CaseTrace,
  caseAddress,
  opened,
  type RequestsView,
  recorded,
  requestRow,
  serve,
  type VerificationChange,
} from "./workbench";

// The case whose second step has recorded spans.
const TRACED = caseAddress("/trace", recorded<CaseTrace>("case-trace"));

/** What waits and what was decided, for the second still of Decisions: the replay's own log
 * holds requests that wait and none that was answered. Built from the typed shape. */
const REQUESTS: RequestsView = {
  enabled: false,
  run: null,
  requests: [
    requestRow({ seq: 53, note: "Cancel the whole reservation?" }),
    requestRow({
      seq: 60,
      reason: "supervised_gate",
      route: "gate",
      layer: "harness",
      subject: { id: "d-1", kind: "decision" },
    }),
    requestRow({
      seq: 40,
      state: "answered",
      answer: "review",
      verdict: "ok",
      answered_by: "human",
      closed_at: "2026-11-19T11:40:00Z",
      closed_seq: 45,
      note: "Rebook a cancelled flight",
    }),
    requestRow({
      seq: 30,
      state: "answered",
      reason: "guard_hold",
      layer: "context",
      answer: "decline",
      answered_by: "human",
      closed_at: "2026-11-18T16:05:00Z",
      closed_seq: 35,
    }),
  ],
};

const OUT = "test-results/capture/workbench";
const SIZES = [
  { name: "1440", width: 1440, height: 900 },
  { name: "1920", width: 1920, height: 1080 },
] as const;
const STILLS = [
  ["01-experiment", "/"],
  ["02-cases", "/cases"],
  ["03-trace", `${TRACED}&step=1`],
  ["04-trace-whole-case", TRACED],
  ["05-agent", "/agent"],
  ["06-decisions", "/decisions"],
] as const;

async function still(
  page: Page,
  size: (typeof SIZES)[number],
  name: string,
  path: string,
): Promise<void> {
  await opened(page, path);
  await page.screenshot({
    path: `${OUT}/${size.name}/${name}.png`,
    animations: "disabled",
    caret: "hide",
  });
  // The whole page, as far as it scrolls.
  const sheet = page.locator(".wb-sheet");
  const high = await sheet.evaluate((node) => node.scrollHeight + 52);
  if (high > size.height) {
    await page.setViewportSize({ width: size.width, height: Math.min(high, 6000) });
    await page.screenshot({
      path: `${OUT}/${size.name}/${name}-whole.png`,
      animations: "disabled",
      caret: "hide",
    });
    await page.setViewportSize({ width: size.width, height: size.height });
  }
}

test("stills of each workbench page", async ({ page }) => {
  for (const size of SIZES) {
    mkdirSync(`${OUT}/${size.name}`, { recursive: true });
    await page.setViewportSize({ width: size.width, height: size.height });
    for (const [name, path] of STILLS) await still(page, size, name, path);
  }
  await serve(page, {
    requests: REQUESTS,
    verification: recorded<VerificationChange>("verification"),
  });
  for (const size of SIZES) {
    await page.setViewportSize({ width: size.width, height: size.height });
    await still(page, size, "07-decisions-decided-and-maps", "/decisions");
  }
});
