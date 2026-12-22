import { defineConfig } from "@playwright/test";

// Design note 146: the map's scenarios, against `habitat replay` serving the built export and a
// recorded run. Design note 147: the workbench's scenarios (`b147_*`), against `habitat replay`
// of the fixture export, which serves every projection of note 150 §6 (tests/e2e/workbench.ts).
// HABITAT_E2E_PORT_OFFSET moves every port, so two checkouts can run at once.
const OFFSET = Number(process.env.HABITAT_E2E_PORT_OFFSET ?? 0);
// The back office: two departments, a team of two, a person's step, no requester.
export const BACK_OFFICE_PORT = 8148 + OFFSET;
// A recorded trial that ended "no better", served bare: no workspace, so no organisation.
export const NO_BETTER_PORT = 8149 + OFFSET;
// The back office's run with a change to one process's steps recorded at its end (B146.18).
export const PROCESS_CHANGE_PORT = 8150 + OFFSET;
// The commerce demo, two journeys played; and the library front desk, one department (B146.8).
export const COMMERCE_PORT = 8153 + OFFSET;
export const LIBRARY_PORT = 8154 + OFFSET;
// The workbench's experiment: an export of a baseline run and four learning loops, with the
// commerce demo's workspace for its organisation and its tools' titles.
export const WORKBENCH_PORT = 8155 + OFFSET;

// `habitat replay` from the repository root; given a workspace it serves the organisation too.
function replay(log: string, port: number, workspace?: string) {
  const declared = workspace ? ` --workspace ${workspace}` : "";
  return {
    command: `uv run --project apps/control habitat replay ${log} --web-dir web/out --port ${port}${declared}`,
    cwd: "..",
    url: `http://127.0.0.1:${port}/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
  };
}

export default defineConfig({
  testDir: "tests/e2e",
  // Its own folder, so a run does not clear the stills in test-results/capture.
  outputDir: "test-results/e2e",
  timeout: 60_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: {
    channel: "chrome",
    viewport: { width: 1440, height: 900 },
  },
  projects: [
    {
      name: "map",
      testMatch: [/b146_.*\.spec\.ts$/],
      use: { baseURL: `http://127.0.0.1:${BACK_OFFICE_PORT}` },
    },
    {
      name: "workbench",
      testMatch: [
        /b147_.*\.spec\.ts$/,
        /b151_.*\.spec\.ts$/,
        /b152_.*\.spec\.ts$/,
        /b153_.*\.spec\.ts$/,
      ],
      use: { baseURL: `http://127.0.0.1:${WORKBENCH_PORT}` },
    },
  ],
  webServer: [
    replay("fixtures/back-office/events.jsonl", BACK_OFFICE_PORT, "fixtures/back-office"),
    replay("web/tests/fixtures/stage-run/futility/events.jsonl", NO_BETTER_PORT),
    replay(
      "web/tests/fixtures/process-change-run/events.jsonl",
      PROCESS_CHANGE_PORT,
      "fixtures/back-office",
    ),
    replay("web/tests/fixtures/journey-run/events.jsonl", COMMERCE_PORT, "examples/commerce-demo"),
    replay("web/tests/fixtures/library-run/events.jsonl", LIBRARY_PORT, "fixtures/library-desk"),
    replay("web/tests/fixtures/workbench/experiment", WORKBENCH_PORT, "examples/commerce-demo"),
  ],
});
