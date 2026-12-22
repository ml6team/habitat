// Design note 147 §1, §7, §8 (B147.1, B147.2, B147.3, B147.23): what holds on every workbench
// page, on the replay of the fixture export as it is and with what the fixture lacks answered
// by the scenario. Binds web/features/147-frame.feature.
import { expect, type Page, test } from "@playwright/test";
import {
  type AgentDetail,
  type CaseDetail,
  type CasesPage,
  type CaseTrace,
  copy,
  type ExperimentView,
  opened,
  type RequestsView,
  recorded,
  requestRow,
  type SessionTrace,
  serve,
  type VerificationChange,
} from "./workbench";

const experiment0 = recorded<ExperimentView>("experiment");
const cases0 = recorded<CasesPage>("cases");
const case0 = recorded<CaseDetail>("case");
const caseTrace0 = recorded<CaseTrace>("case-trace");
const session0 = recorded<SessionTrace>("session-trace");
const agent0 = recorded<AgentDetail>("agent");

/** Requests the fixture's log lacks: a change that waits for a decision, one answered by a
 * person the record names, one withdrawn. */
const REQUESTS: RequestsView = {
  enabled: false,
  run: null,
  requests: [
    requestRow({ seq: 53, note: "Release the payment batch" }),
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
      answerer: "Sam Example",
      closed_at: "2026-11-19T11:40:00Z",
      closed_seq: 45,
      note: "Refund on a returned order",
    }),
    requestRow({ seq: 41, state: "withdrawn", closed_at: "2026-11-19T12:00:00Z", closed_seq: 46 }),
  ],
};

const TRACE = `/trace?run=${encodeURIComponent(caseTrace0.run)}&case=${encodeURIComponent(caseTrace0.case)}`;
const PAGES = [
  "/",
  "/cases",
  `/cases?run=${encodeURIComponent(case0.row.run)}&case=${encodeURIComponent(case0.row.case)}`,
  TRACE,
  `${TRACE}&step=1`,
  "/agent",
  "/decisions",
] as const;

test("B147.1 in a replay every control of every page only reads, and no action is offered", async ({
  page,
}) => {
  test.setTimeout(180_000);
  // The replay as it is: its log holds requests that wait.
  const served = await serve(page);
  const links = new Set<string>();
  for (const path of PAGES) {
    await opened(page, path);
    // No action on a waiting request, and nothing to type an answer or a token into.
    await expect(
      page.getByTestId("workbench").getByRole("button", { name: /approve|refuse|adopt/i }),
    ).toHaveCount(0);
    await expect(page.locator(".wb-sheet input, .wb-sheet textarea, .wb-sheet form")).toHaveCount(
      0,
    );
    // Everything that opens or folds: each call, each folded turn, each list.
    for (let pass = 0; pass < 3; pass += 1) {
      for (const summary of await page.locator(".wb-sheet summary:visible").all()) {
        if (await summary.evaluate((node) => (node.parentElement as HTMLDetailsElement).open))
          continue;
        await summary.click();
      }
    }
    // Every other button on the page.
    for (const button of await page.locator(".wb-sheet button:visible").all()) await button.click();
    for (const href of await page
      .locator(".wb a[href]")
      .evaluateAll((nodes) => nodes.map((n) => n.getAttribute("href") ?? "")))
      links.add(href);
  }
  // Every link the pages offer is followed once.
  expect(links.size).toBeGreaterThan(20);
  for (const href of links) {
    await page.goto(href);
    await page.locator("[data-testid=workbench], [data-testid=map], .map-note").first().waitFor();
  }
  // Each filter and each tab, by a click.
  await opened(page, "/cases");
  for (const chip of await page.locator(".wb-filters a").all()) await chip.click();
  await opened(page, TRACE);
  for (const tab of await page.locator("[data-testid=tabs] a").all()) await tab.click();

  const methods = new Set(served.requests.map((request) => request.method()));
  expect([...methods]).toEqual(["GET"]);
});

/** The page's text as a reader gets it: what is shown and what is read aloud. */
async function textOf(page: Page): Promise<string> {
  return page.getByTestId("workbench").evaluate((root) => {
    const labels = [...root.querySelectorAll("[aria-label], [title]")].map(
      (node) => `${node.getAttribute("aria-label") ?? ""} ${node.getAttribute("title") ?? ""}`,
    );
    return `${(root as HTMLElement).innerText}\n${root.textContent}\n${labels.join("\n")}`;
  });
}

test("B147.2 no run id, event count, profile, digest or layer id is on a page, nor a person's name", async ({
  page,
}) => {
  const agent = copy(agent0);
  agent.now = { state: "on_trial", run: experiment0.loops[0]?.run ?? "", case: caseTrace0.case };
  const runInfo = await (await page.request.get("/api/run")).json();
  // The replay's own requests: what each is about, and the tasks their notes name.
  const own = (await (await page.request.get("/api/requests")).json()) as RequestsView;
  const ids = [
    // Every run named in the responses, and the replay's own.
    ...experiment0.loops.map((loop) => loop.run),
    experiment0.baseline?.run ?? "",
    runInfo.run?.run_id ?? "",
    // The experiment's name, cases, episodes and spans: addresses, never text.
    experiment0.experiment,
    ...cases0.cases.map((row) => row.case),
    ...case0.steps.map((step) => step.episode ?? ""),
    ...session0.turns.flatMap((turn) => turn.calls.map((call) => call.span)),
    ...own.requests.map((row) => row.subject.id),
    ...own.requests.flatMap((row) => /\btask \S+/.exec(row.note)?.[0] ?? []),
    // The profile's name, and the head's digest.
    runInfo.run?.profile ?? "",
    runInfo.head ?? "",
  ].filter((id) => id !== "");
  expect(ids.length).toBeGreaterThan(20);

  // The replay as it is, then with what its log lacks: a change that waits, an answer by a
  // person the record names, and an agent in the active lab.
  for (const answers of [{}, { requests: REQUESTS, agent }]) {
    await page.unrouteAll();
    await serve(page, answers);
    for (const path of PAGES) {
      await opened(page, path);
      const text = await textOf(page);
      for (const id of ids) expect(text, `${path} shows ${id}`).not.toContain(id);
      // An event count, a digest, a layer's id, and the words the workbench never says. A
      // digest is hexadecimal with a letter in it: a number of twelve digits in what a
      // customer's order holds (a tracking number) is not one.
      expect(text, path).not.toMatch(/\b\d+ events?\b/i);
      expect(text, path).not.toMatch(/sha256:|\b(?=\d*[a-f])[0-9a-f]{12,}\b/);
      expect(text, path).not.toMatch(/\b(prompt|harness)\b/i);
      expect(text, path).not.toMatch(/\btrial\b/i);
      expect(text, path).not.toMatch(/\bround \d/i);
      // A person is the environment's word for the role; nobody's own name.
      expect(text, path).not.toContain("Sam");
    }
  }
  // A loop row reads "Learning loop n"; the person reads as the role.
  await opened(page, "/");
  await expect(page.getByTestId("loop").first().locator(".wb-rn")).toHaveText(
    /^Learning loop \d+$/,
  );
  await opened(page, "/decisions");
  await expect(page.getByTestId("headline")).toHaveText("Two things wait for the person.");
  await expect(page.getByTestId("decided")).toContainText("The person");
  await opened(page, "/agent?agent=dev");
  await expect(page.getByTestId("now")).toContainText("In the active lab");
});

test("B147.3 a sample or synthetic run's honesty label is on every page, in words", async ({
  page,
}) => {
  for (const label of [
    "Sample run. Its verdicts are made up.",
    "Synthetic run. Its verdicts are made up.",
  ]) {
    const experiment = copy(experiment0);
    experiment.honesty = { mode: "replay", label };
    await page.unrouteAll();
    await serve(page, { experiment, requests: REQUESTS });
    for (const path of PAGES) {
      await opened(page, path);
      await expect(page.getByTestId("honesty"), path).toHaveText(label);
      await expect(page.getByTestId("honesty"), path).toBeInViewport();
    }
  }
  // A recorded run has none.
  await page.unrouteAll();
  await opened(page, "/");
  await expect(page.getByTestId("honesty")).toHaveCount(0);
});

interface Found {
  readonly small: string[];
  readonly cut: string[];
  readonly overlaps: string[];
  readonly scrollsSideways: boolean;
}

/** Every piece of text on the page: its size, whether it is cut, and whether it lies over
 * another piece. */
async function measured(page: Page): Promise<Found> {
  return page.evaluate(() => {
    const root = document.querySelector<HTMLElement>(".wb");
    const sheet = document.querySelector<HTMLElement>(".wb-sheet");
    if (!root || !sheet) throw new Error("no workbench page");
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const pieces: { text: string; rects: DOMRect[] }[] = [];
    const small: string[] = [];
    const cut: string[] = [];
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = (node.textContent ?? "").trim();
      const parent = node.parentElement;
      if (text === "" || !parent || parent.closest(".sr")) continue;
      // Folded away (inside a closed fold, outside its own line): not on the page.
      if (!parent.checkVisibility()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      // What a box that scrolls or hides its overflow does not show is not on the page.
      const clips: DOMRect[] = [];
      for (let box: HTMLElement | null = parent; box; box = box.parentElement) {
        const style = getComputedStyle(box);
        if (style.overflowY !== "visible" || style.overflowX !== "visible")
          clips.push(box.getBoundingClientRect());
        if (box === root) break;
      }
      const rects = [...range.getClientRects()]
        .map((r) => {
          const left = Math.max(r.left, ...clips.map((c) => c.left));
          const top = Math.max(r.top, ...clips.map((c) => c.top));
          const right = Math.min(r.right, ...clips.map((c) => c.right));
          const bottom = Math.min(r.bottom, ...clips.map((c) => c.bottom));
          return new DOMRect(left, top, right - left, bottom - top);
        })
        .filter((r) => r.width > 0.5 && r.height > 0.5);
      // Folded away: not on the page.
      if (rects.length === 0) continue;
      const size = Number.parseFloat(getComputedStyle(parent).fontSize);
      if (size < 14) small.push(`${size}px: ${text.slice(0, 40)}`);
      // Cut: beyond the page's width, or beyond a box that hides what overflows it.
      for (const rect of rects) {
        if (rect.right > window.innerWidth + 1 || rect.left < -1) cut.push(text.slice(0, 40));
      }
      for (let box: HTMLElement | null = parent; box && box !== root; box = box.parentElement) {
        const style = getComputedStyle(box);
        const hides = style.overflowX === "hidden" || style.overflowX === "clip";
        if (hides && box.scrollWidth > box.clientWidth + 1) cut.push(text.slice(0, 40));
      }
      pieces.push({ text, rects });
    }
    const overlaps: string[] = [];
    for (let a = 0; a < pieces.length; a += 1) {
      for (let b = a + 1; b < pieces.length; b += 1) {
        const one = pieces[a];
        const other = pieces[b];
        if (!one || !other) continue;
        const over = one.rects.some((r) =>
          other.rects.some(
            (s) =>
              Math.min(r.right, s.right) - Math.max(r.left, s.left) > 1.5 &&
              Math.min(r.bottom, s.bottom) - Math.max(r.top, s.top) > 3,
          ),
        );
        if (over) overlaps.push(`${one.text.slice(0, 30)} | ${other.text.slice(0, 30)}`);
      }
    }
    return { small, cut, overlaps, scrollsSideways: sheet.scrollWidth > sheet.clientWidth + 1 };
  });
}

test("B147.23 from 1280 to 1920 wide no text overlaps or is cut, and none is under 14 px", async ({
  page,
}) => {
  test.setTimeout(300_000);
  const agent = copy(agent0);
  agent.asks = [{ role: "controller", actions: ["refund"], above: 100, unit: "EUR" }];
  agent.now = { state: "working", run: caseTrace0.run, case: caseTrace0.case };
  const experiment = copy(experiment0);
  experiment.honesty = { mode: "replay", label: "Sample run. Its verdicts are made up." };
  experiment.people = { asked_baseline: 5, asked_now: 3, changed: ["Cancel an order"] };
  const verification = recorded<VerificationChange>("verification");
  // The replay as it is, then with the most a page holds: a label, a declared control, a
  // live state, requests decided before, what changed for people, the verification change.
  const arrangements = [
    ["the replay", {}],
    ["the fullest", { requests: REQUESTS, agent, experiment, verification }],
  ] as const;
  for (const [name, answers] of arrangements) {
    await page.unrouteAll();
    await serve(page, answers);
    for (const width of [1280, 1440, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      for (const path of PAGES) {
        await opened(page, path);
        // With a call of each kind opened, and the customer's turn unfolded.
        if (path.includes("step=")) {
          // Note 151: the calls as recorded are folded under the session's lines.
          await page.getByTestId("recorded").locator("summary").first().click();
          await page.locator('[data-speaker="customer"] details > summary').first().click();
          await page.locator('[data-call][data-kind="tool"] > summary').first().click();
          await page
            .locator('[data-speaker="agent"] [data-call][data-kind="model"] > summary')
            .first()
            .click();
        }
        if (path === "/agent") {
          // Note 153 §3: /agent is the landing page; an agent's card is one click on.
          await opened(page, "/agent?agent=dev");
          await page.locator('[data-line="Tools"] summary').click();
        }
        const found = await measured(page);
        expect(found.small, `${path} at ${width}, ${name}`).toEqual([]);
        expect(found.cut, `${path} at ${width}, ${name}`).toEqual([]);
        expect(found.overlaps, `${path} at ${width}, ${name}`).toEqual([]);
        expect(found.scrollsSideways, `${path} at ${width}, ${name}`).toBe(false);
      }
    }
  }
});
