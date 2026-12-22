import { defineConfig } from "@playwright/test";
import { SIZES } from "./tests/capture/sizes";
import { STAGE_BROWSER_ARGS, STAGE_SIZE } from "./tests/capture/stage-frames";

// `habitat capture` / `make capture` and `make stage-video` (design note 146, step 7): stills
// and video of a replay's map. HABITAT_CAPTURE_LOG names the log (default: the back office's
// sample run), from the repository root; the built export in web/out is served by
// `habitat replay`. HABITAT_E2E_PORT_OFFSET moves the port, as in playwright.config.ts.
const PORT = 8152 + Number(process.env.HABITAT_E2E_PORT_OFFSET ?? 0);
const LOG = process.env.HABITAT_CAPTURE_LOG ?? "fixtures/back-office/events.jsonl";
// The declaration the replay serves, so the floor is the organisation's
// (`habitat replay --workspace`); none, the run's own departments and agents.
const WORKSPACE =
  process.env.HABITAT_CAPTURE_WORKSPACE ??
  (process.env.HABITAT_CAPTURE_LOG ? undefined : "fixtures/back-office");
const DECLARED = WORKSPACE ? ` --workspace ${WORKSPACE}` : "";

export default defineConfig({
  testDir: "tests/capture",
  outputDir: "test-results/capture/runner",
  timeout: 300_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { channel: "chrome", baseURL: `http://127.0.0.1:${PORT}` },
  projects: [
    ...SIZES.map((size) => ({
      name: size.name,
      testIgnore: /stage-video\.spec\.ts$/,
      use: { viewport: { width: size.width, height: size.height } },
    })),
    {
      // `make stage-video`: the room's replay at 1920 by 1080, its clock driven by the frame
      // number, never by wall time.
      name: "stage-video",
      testMatch: /stage-video\.spec\.ts$/,
      use: { viewport: STAGE_SIZE, launchOptions: { args: STAGE_BROWSER_ARGS } },
    },
  ],
  webServer: {
    command: `uv run --project apps/control habitat replay ${LOG}${DECLARED} --web-dir web/out --port ${PORT}`,
    cwd: "..",
    url: `http://127.0.0.1:${PORT}/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
