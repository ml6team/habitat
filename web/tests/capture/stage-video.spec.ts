import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, resolve } from "node:path";
import { test } from "@playwright/test";
import { frameCount, frameHash, openForCapture, renderFrame } from "./stage-frames";

// `make stage-video RUN=<run> SECONDS=90` (design note 146, B146.25): the room's replay of one
// run as a 1080-line video. Skipped unless HABITAT_STAGE_SECONDS is set, so `habitat capture`
// does not run it. Writes `<out>/<run>-<seconds>s.webm` and, beside it, `frames.sha256`: a
// SHA-256 per frame, which two renders of one run and length share. HABITAT_STAGE_FRAMES
// renders only the first frames, for a check that does not take the whole video's time.

const SECONDS = Number(process.env.HABITAT_STAGE_SECONDS ?? 0);
const FPS = Number(process.env.HABITAT_STAGE_FPS ?? 25);
const FRAMES = Number(process.env.HABITAT_STAGE_FRAMES ?? 0);
const LOG = process.env.HABITAT_CAPTURE_LOG ?? "run";
const OUT = resolve(process.env.HABITAT_STAGE_OUT ?? "test-results/stage-video");

/** The encoder: HABITAT_FFMPEG, an `ffmpeg` on the path, or the one Playwright installs. */
function encoder(): string | null {
  if (process.env.HABITAT_FFMPEG) return process.env.HABITAT_FFMPEG;
  for (const dir of (process.env.PATH ?? "").split(":")) {
    if (dir !== "" && existsSync(join(dir, "ffmpeg"))) return join(dir, "ffmpeg");
  }
  for (const cache of [
    join(homedir(), "Library", "Caches", "ms-playwright"),
    join(homedir(), ".cache", "ms-playwright"),
  ]) {
    if (!existsSync(cache)) continue;
    for (const dir of readdirSync(cache)
      .filter((d) => d.startsWith("ffmpeg"))
      .sort()
      .reverse()) {
      const found = readdirSync(join(cache, dir)).find((f) => f.startsWith("ffmpeg-"));
      if (found !== undefined) return join(cache, dir, found);
    }
  }
  return null;
}

function runName(log: string): string {
  const file = basename(log);
  return file === "events.jsonl" ? basename(dirname(log)) : file.replace(/\.jsonl$/, "");
}

test("the room's replay as a 1080-line video", async ({ page }) => {
  test.skip(!(SECONDS > 0), "set HABITAT_STAGE_SECONDS (make stage-video)");
  test.setTimeout(0);
  const total = await openForCapture(page, { seconds: SECONDS, fps: FPS });
  const name = `${runName(LOG)}-${SECONDS}s`;
  mkdirSync(OUT, { recursive: true });
  const ffmpeg = encoder();
  const video = join(OUT, `${name}.webm`);
  const child =
    ffmpeg === null
      ? null
      : spawn(
          ffmpeg,
          // Playwright's own encoder reads MJPEG from a pipe and writes VP8 in one thread.
          [
            ...["-loglevel", "error", "-f", "image2pipe", "-framerate", String(FPS)],
            ...["-c:v", "mjpeg", "-i", "pipe:0", "-y", "-an", "-c:v", "vp8"],
            ...["-qmin", "0", "-qmax", "30", "-crf", "8", "-b:v", "8M", "-threads", "1", video],
          ],
          { stdio: ["pipe", "inherit", "inherit"] },
        );
  const hashes: string[] = [];
  const whole = frameCount(total, FPS);
  const count = FRAMES > 0 ? Math.min(FRAMES, whole) : whole;
  for (let frame = 0; frame < count; frame += 1) {
    const still = await renderFrame(page, frame, FPS);
    hashes.push(frameHash(still));
    if (child !== null && !child.stdin.write(still)) {
      await new Promise((done) => child.stdin.once("drain", done));
    }
    if (child === null)
      writeFileSync(join(OUT, `${name}-${String(frame).padStart(5, "0")}.jpg`), still);
  }
  writeFileSync(join(OUT, `${name}.frames.sha256`), `${hashes.join("\n")}\n`);
  if (child !== null) {
    child.stdin.end();
    const code = await new Promise<number | null>((done) => child.on("close", done));
    if (code !== 0) throw new Error(`the encoder ended with ${code}`);
  }
  console.log(
    child === null
      ? `no encoder found: ${count} stills and ${name}.frames.sha256 in ${OUT}`
      : `${video}: ${count} frames at ${FPS} a second; ${name}.frames.sha256 beside it`,
  );
});
