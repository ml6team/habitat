// Design note 147 §6 (B147.1, B147.19 to B147.21): Decisions in a browser, on the replay of
// the fixture export. A live control is the replay with its run said to be live, requests built
// from the typed shape and its requests API taking answers, as the map's own scenario does
// (B146.17). The export holds no verification map, so the two maps' change is the recorded
// response. Binds web/features/147-decisions.feature.
import { expect, type Page, test } from "@playwright/test";
import {
  copy,
  opened,
  type RequestRow,
  type RequestsView,
  type RunInfo,
  recorded,
  requestRow,
  serve,
  type VerificationChange,
} from "./workbench";

const HANDED = requestRow({ seq: 53, note: "Release the payment batch" });
const CHANGE = requestRow({
  seq: 60,
  reason: "supervised_gate",
  route: "gate",
  layer: "context",
  subject: { id: "d-1", kind: "decision" },
});
const LIVE_RUN: RunInfo = { events: 1, head: "", mode: "live", run: null, running: true };

/** A live control: its requests, and an answer route that closes the request it is sent for. */
async function live(page: Page, rows: RequestRow[]) {
  const state = { rows: [...rows] };
  const posted: { url: string; body: unknown; token: string | undefined }[] = [];
  const served = await serve(page, {
    run: LIVE_RUN,
    requests: (): RequestsView => ({ enabled: true, run: "the-run", requests: state.rows }),
  });
  await page.route("**/api/requests/*/answer", async (route) => {
    const url = new URL(route.request().url()).pathname;
    const seq = Number(url.split("/").at(-2));
    posted.push({
      url,
      body: route.request().postDataJSON(),
      token: route.request().headers()["x-habitat-person"],
    });
    state.rows = state.rows.map((row) =>
      row.seq === seq
        ? {
            ...row,
            state: "answered",
            answer: "review",
            verdict: "ok",
            answered_by: "human",
            answerer: "Sam Example",
            closed_at: "2026-11-19T14:30:00Z",
            closed_seq: 99,
          }
        : row,
    );
    await route.fulfill({ json: { ok: true } });
  });
  return { posted, served };
}

test("B147.19 each open request is a card; an answer removes it and adds a row to Decided before", async ({
  page,
}) => {
  const { posted } = await live(page, [HANDED, CHANGE]);
  await opened(page, "/decisions");
  await expect(page.getByTestId("headline")).toHaveText("Two things wait for the person.");
  const cards = page.getByTestId("request");
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0).getByRole("heading")).toHaveText("Release the payment batch");
  await expect(cards.nth(0)).toContainText("Dev, Airline · waiting since");
  await expect(cards.nth(0).getByRole("button")).toHaveText(["Approve", "Refuse"]);
  await expect(cards.nth(0).getByRole("link", { name: "Open the case" })).toHaveAttribute(
    "href",
    "/cases?run=the-run&case=case-1",
  );
  await expect(cards.nth(1).getByRole("heading")).toHaveText(
    "Adopt the change to Dev's instructions?",
  );
  await expect(cards.nth(1).getByRole("button")).toHaveText(["Adopt", "Refuse"]);
  await expect(cards.nth(1).getByRole("link", { name: "See the cases" })).toBeVisible();
  await expect(page.getByTestId("decided")).toContainText("Nothing has been decided yet.");

  // The token is asked for once; until it is given no answer can be sent.
  const approve = cards.nth(0).getByRole("button", { name: "Approve" });
  await expect(approve).toBeDisabled();
  await expect(page.getByLabel(/decisions token/)).toHaveCount(1);
  await page.getByLabel(/decisions token/).fill("a-token");
  await approve.click();
  await expect.poll(() => posted.length).toBe(1);
  // The answer is the map's: the same endpoint, body and header.
  expect(posted[0]).toEqual({
    url: "/api/requests/53/answer",
    body: { run: "the-run", answer: { kind: "review", verdict: "ok", note: "" } },
    token: "a-token",
  });

  await expect(cards).toHaveCount(1);
  await expect(page.getByTestId("headline")).toHaveText("One thing waits for the person.");
  const decided = page.getByTestId("decided").locator("tbody tr");
  await expect(decided).toHaveCount(1);
  await expect(decided.first()).toContainText("Release the payment batch");
  await expect(decided.first()).toContainText("The person");
  await expect(decided.first()).toContainText("Approved");
  // A person is a role, never a name, whatever the record holds.
  await expect(page.getByTestId("workbench")).not.toContainText("Sam");

  // The token is not asked for again in this session.
  await expect(page.getByLabel(/decisions token/)).toHaveCount(0);
  await cards.first().getByRole("button", { name: "Refuse" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]).toEqual({
    url: "/api/requests/60/answer",
    body: { run: "the-run", answer: { kind: "decline", reason: "" } },
    token: "a-token",
  });
  await expect(page.getByTestId("headline")).toHaveText("Nothing waits for the person.");
});

test("B147.20 a plugin's approval and an alarm are listed and have no action", async ({ page }) => {
  const plugin = requestRow({
    seq: 70,
    reason: "plugin_approval",
    route: "plugins",
    agent: null,
    department: null,
    subject: { id: "p-1", kind: "plugin" },
  });
  const alarm = requestRow({
    seq: 71,
    reason: "alarm",
    route: "alarms",
    agent: null,
    department: null,
    subject: { id: "a-1", kind: "alarm" },
  });
  await live(page, [plugin, alarm]);
  await opened(page, "/decisions");
  await expect(page.getByTestId("headline")).toHaveText("Two things wait for the person.");
  const cards = page.getByTestId("request");
  await expect(cards).toHaveCount(2);
  await expect(cards.getByRole("button")).toHaveCount(0);
  await expect(cards.nth(0)).toContainText("on the command line, not here");
  await expect(cards.nth(1)).toContainText("on the command line, not here");
  // Nothing here can be answered, so no token is asked for.
  await expect(page.getByLabel(/decisions token/)).toHaveCount(0);
});

test("B147.1 in a replay a waiting request is shown and no action is offered", async ({ page }) => {
  // The replay's own log holds requests that were never answered.
  const served = await serve(page);
  const own = (await (await page.request.get("/api/requests")).json()) as RequestsView;
  const open = own.requests.filter((row) => row.state === "open");
  expect(own.enabled).toBe(false);
  expect(open.length).toBeGreaterThan(0);
  await opened(page, "/decisions");
  await expect(page.getByTestId("request")).toHaveCount(open.length);
  // Previous and Next go between learning loops (note 153 §1); neither is an action.
  await expect(
    page.getByTestId("workbench").locator("button:not([data-testid^='loop-'])"),
  ).toHaveCount(0);
  await expect(page.locator("input")).toHaveCount(0);
  await expect(page.getByTestId("no-answers")).toHaveText(
    "This is a replay: nothing can be answered here.",
  );
  expect(new Set(served.requests.map((request) => request.method()))).toEqual(new Set(["GET"]));
});

test("B147.21 where a person is needed: one row per kind of step, a changed one marked", async ({
  page,
}) => {
  // The projection's answer with the two maps made; one row's check made to differ, as no
  // row's does in the fixture.
  const change = copy(recorded<VerificationChange>("verification"));
  const moved = change.rows[1];
  if (!moved) throw new Error("the recorded verification change has under two rows");
  moved.check_baseline = "person";
  moved.check_now = "judge";
  moved.changed = true;
  await serve(page, { verification: change });
  await opened(page, "/decisions");
  const table = page.getByTestId("needed");
  await expect(table.getByRole("heading")).toHaveText("Where a person is needed");
  await expect(table.locator("thead th")).toHaveText([
    "Kind of step",
    "Checked at the baseline condition by",
    "Checked now by",
  ]);
  const rows = table.locator("tbody tr");
  await expect(rows).toHaveCount(change.rows.length);
  expect(
    await rows.evaluateAll((nodes) => nodes.map((n) => n.getAttribute("data-changed"))),
  ).toEqual(change.rows.map((row) => String(row.changed)));
  const changed = change.rows.findIndex((row) => row.changed);
  await expect(rows.nth(changed)).toContainText("Changed");
  await expect(rows.nth(changed).locator("td").nth(1)).toHaveText("a person");
  await expect(rows.nth(changed).locator("td").nth(2)).toContainText("a judge");
  await expect(table).toContainText(
    "From the cases so far: the cheapest check that would have caught each kind's failures.",
  );

  // An experiment with no verification map, as the replay's own is: the table is absent.
  await page.unrouteAll();
  await opened(page, "/decisions");
  await page.locator('[data-testid="decided"]').waitFor();
  await expect(page.getByTestId("needed")).toHaveCount(0);
});
