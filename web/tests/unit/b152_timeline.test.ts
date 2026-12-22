// Design note 152 (B152.3 to B152.10): the experiment's timeline as pure functions: its
// segments, its marks and their sentences, the schedule that paces play by event, where a time
// stands, previous and next, the bar's geometry and the words for where it is. Binds
// web/features/152-replay.feature. Read on the workbench fixture's experiment: a baseline
// condition and four learning loops of the commerce demo.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import type { Envelope } from "../../src/domain/types";
import {
  advance,
  BAR_GAP,
  BAR_MIN,
  barOf,
  behindMinutes,
  holdOf,
  markAfter,
  markBefore,
  placeAt,
  type RunOfExperiment,
  startOf,
  type TimelineNames,
  timeAtX,
  timelineOf,
  whereWords,
} from "../../src/map/timeline";

const FIXTURE = join(__dirname, "..", "fixtures", "workbench");
const RUNS = join(FIXTURE, "experiment", "runs");

function logOf(run: string): Envelope[] {
  return readFileSync(join(RUNS, run, "events.jsonl"), "utf8")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => JSON.parse(line) as Envelope);
}

interface LoopRow {
  readonly loop: number;
  readonly run: string;
  readonly agent: string;
  readonly verdict: "adopted" | "no_better" | "not_settled";
  readonly running: boolean;
}
const view = JSON.parse(readFileSync(join(FIXTURE, "responses", "experiment.json"), "utf8")) as {
  baseline: { run: string };
  loops: LoopRow[];
};

const RUN_LIST: RunOfExperiment[] = [
  {
    run: view.baseline.run,
    loop: null,
    agent: null,
    verdict: null,
    running: false,
    log: logOf(view.baseline.run),
  },
  ...[...view.loops]
    .sort((a, b) => a.loop - b.loop)
    .map(
      (row): RunOfExperiment => ({
        run: row.run,
        loop: row.loop,
        agent: row.agent,
        verdict: row.verdict,
        running: row.running,
        log: logOf(row.run),
      }),
    ),
];

const NAMES: TimelineNames = {
  agent: (id) => ({ dev: "Dev", fatima: "Fatima" })[id] ?? id.charAt(0).toUpperCase() + id.slice(1),
  department: (id) =>
    ({ airline: "Airline", banking_knowledge: "Bank", retail: "Shop", telecom: "Telco" })[id] ?? id,
  case: "case",
};

const TIMELINE = timelineOf(RUN_LIST, NAMES);

const ms = (e: Envelope) => Date.parse(e.at);

describe("B152.4 a segment per run, in order, each loop with its verdict", () => {
  it("names the baseline condition and each loop, with the loops' verdicts", () => {
    expect(TIMELINE.segments.map((s) => s.label)).toEqual([
      "Baseline",
      "Loop 1",
      "Loop 2",
      "Loop 3",
      "Loop 4",
    ]);
    expect(TIMELINE.segments.map((s) => s.kind)).toEqual([
      "baseline",
      "loop",
      "loop",
      "loop",
      "loop",
    ]);
    expect(TIMELINE.segments.map((s) => s.verdict)).toEqual([
      null,
      "adopted",
      "adopted",
      "adopted",
      "no_better",
    ]);
    expect(TIMELINE.segments[0]?.name).toBe("The baseline condition");
    expect(TIMELINE.segments[1]?.name).toBe("Learning loop 1: Dev, the Airline");
    expect(TIMELINE.segments[2]?.name).toBe("Learning loop 2: Fatima, the Bank");
  });

  it("measures each segment in its run's wall time", () => {
    RUN_LIST.forEach((run, index) => {
      const first = run.log[0];
      const last = run.log.at(-1);
      if (!first || !last) throw new Error("empty fixture run");
      expect(TIMELINE.segments[index]?.minutes).toBeCloseTo((ms(last) - ms(first)) / 60000, 6);
    });
  });

  it("names a run that recorded the chain's stop the final checkpoint, with no verdict", () => {
    const last = RUN_LIST[4];
    if (!last) throw new Error("no fourth loop");
    const tail = last.log.at(-1) as Envelope;
    const stopped: Envelope = {
      ...tail,
      seq: tail.seq + 1,
      payload: {
        type: "ChainStopped",
        loop: 5,
        reason: "deadline",
        text: "the chain stops for the deadline",
        loops: 4,
        minutes_left: 10,
      } as unknown as Envelope["payload"],
    };
    const withStop = timelineOf(
      [
        ...RUN_LIST,
        {
          run: "exp-stop",
          loop: 5,
          agent: null,
          verdict: "not_settled",
          running: false,
          log: [...last.log, stopped],
        },
      ],
      NAMES,
    );
    const checkpoint = withStop.segments.at(-1);
    expect(checkpoint).toMatchObject({
      kind: "checkpoint",
      label: "Final checkpoint",
      name: "The final checkpoint",
      verdict: null,
    });
  });

  it("names a run resumed after its chain's stop a learning loop again (B159.47)", () => {
    const last = RUN_LIST[4];
    if (!last) throw new Error("no fourth loop");
    const tail = last.log.at(-1) as Envelope;
    const stopped: Envelope = {
      ...tail,
      seq: tail.seq + 1,
      payload: {
        type: "ChainStopped",
        loop: 5,
        reason: "deadline",
        text: "the chain stops for the deadline",
        loops: 4,
        minutes_left: 10,
      } as unknown as Envelope["payload"],
    };
    const resumed: Envelope = {
      ...tail,
      seq: tail.seq + 2,
      payload: {
        type: "ChainResumed",
        loop: 5,
        until: "2026-12-12T06:00:00Z",
        text: "the chain goes on: learning loop 5 fits under the deadline",
      } as unknown as Envelope["payload"],
    };
    const withResume = timelineOf(
      [
        ...RUN_LIST,
        {
          run: "exp-stop",
          loop: 5,
          agent: null,
          verdict: "not_settled",
          running: true,
          log: [...last.log, stopped, resumed],
        },
      ],
      NAMES,
    );
    expect(withResume.segments.at(-1)).toMatchObject({ kind: "loop", label: "Loop 5" });
  });
});

describe("B152.3 the marks and their sentences", () => {
  it("marks every failed case, every change written and every step's verdict", () => {
    RUN_LIST.forEach((run, index) => {
      const own = TIMELINE.marks.filter((m) => m.segment === index);
      const fails = run.log.filter(
        (e) => e.payload.type === "EpisodeGraded" && e.payload.outcome === "fail",
      ).length;
      const written = run.log.filter((e) => e.payload.type === "CandidateProposed").length;
      expect(own.filter((m) => m.kind === "fails")).toHaveLength(fails);
      expect(own.filter((m) => m.kind === "written")).toHaveLength(written);
    });
    // Each adopting loop has an adopted mark.
    for (const index of [1, 2, 3]) {
      expect(
        TIMELINE.marks.some((m) => m.segment === index && m.kind === "adopted"),
        `loop ${index}`,
      ).toBe(true);
    }
    expect(TIMELINE.marks.some((m) => m.segment === 4 && m.kind === "adopted")).toBe(false);
  });

  it("says each mark in words, with no run id, digest or layer id", () => {
    const runs = RUN_LIST.map((r) => r.run);
    for (const mark of TIMELINE.marks) {
      expect(mark.sentence).toMatch(/^[A-Z].*\.$/);
      expect(mark.sentence).not.toMatch(/sha256|\bprompt\b|exp-|baseline-|_/);
      for (const run of runs) expect(mark.sentence).not.toContain(run);
    }
    const fail = TIMELINE.marks.find((m) => m.kind === "fails");
    expect(fail?.sentence).toMatch(/^\w+ got a case wrong at the \w+\.$/);
  });
});

describe("B152.5 play is paced by event, and a mark holds its readable length at 1x", () => {
  it("holds a mark at least 4 seconds and a second per three words", () => {
    expect(holdOf("A short one.")).toBe(4);
    const long = Array.from({ length: 30 }, () => "word").join(" ");
    expect(holdOf(long)).toBe(10);
  });

  it("gives every event its time, a mark's hold before the next event", () => {
    let last = 0;
    TIMELINE.times.forEach((times) => {
      for (const t of times) {
        expect(t).toBeGreaterThan(last);
        last = t;
      }
    });
    expect(TIMELINE.total).toBeGreaterThanOrEqual(last);
    for (const mark of TIMELINE.marks) {
      const times = TIMELINE.times[mark.segment] ?? [];
      expect(times[mark.event]).toBe(mark.at);
      const after = times[mark.event + 1] ?? TIMELINE.times[mark.segment + 1]?.[0];
      if (after !== undefined)
        expect(after - mark.at).toBeGreaterThanOrEqual(holdOf(mark.sentence));
    }
  });

  it("advances n times faster at n times the speed, never past the end", () => {
    expect(advance(TIMELINE, 10, 0.5, 1)).toBeCloseTo(10.5);
    for (const speed of [2, 4, 8])
      expect(advance(TIMELINE, 10, 0.5, speed)).toBeCloseTo(10 + 0.5 * speed);
    expect(advance(TIMELINE, TIMELINE.total - 1, 5, 8)).toBe(TIMELINE.total);
  });
});

describe("B152.8 where a time stands, in order, and in words", () => {
  it("stands nowhere at the start and at the last event at the end", () => {
    expect(placeAt(TIMELINE, 0)).toMatchObject({ segment: 0, applied: 0, mark: -1 });
    const end = placeAt(TIMELINE, TIMELINE.total);
    expect(end.segment).toBe(4);
    expect(end.applied).toBe(RUN_LIST[4]?.log.length);
  });

  it("plays the baseline condition, then each loop in order", () => {
    let segment = 0;
    let applied = 0;
    for (let t = 0; t <= TIMELINE.total; t += 1) {
      const place = placeAt(TIMELINE, t);
      expect(place.segment).toBeGreaterThanOrEqual(segment);
      if (place.segment === segment) expect(place.applied).toBeGreaterThanOrEqual(applied);
      segment = place.segment;
      applied = place.applied;
    }
  });

  it("starts each segment at its first event", () => {
    TIMELINE.segments.forEach((_, index) => {
      const place = placeAt(TIMELINE, startOf(TIMELINE, index));
      expect(place).toMatchObject({ segment: index, applied: 1 });
    });
  });

  it("says the segment, the step and the minutes", () => {
    const mark = TIMELINE.marks.find((m) => m.segment === 1 && m.kind === "written");
    if (!mark) throw new Error("no change written in loop 1");
    const words = whereWords(TIMELINE, RUN_LIST, placeAt(TIMELINE, mark.at));
    expect(words).toMatch(
      /^Learning loop 1: Dev, the Airline · the \w+ step · \d+ of \d+ minutes$/,
    );
    expect(whereWords(TIMELINE, RUN_LIST, placeAt(TIMELINE, 0))).toMatch(
      /^The baseline condition · 0 of 31 minutes$/,
    );
  });

  it("says minutes in, not of, for a segment still running", () => {
    const running = RUN_LIST.map((r, i) => (i === 4 ? { ...r, running: true } : r));
    const live = timelineOf(running, NAMES);
    expect(live.segments[4]?.verdict).toBe("running");
    expect(whereWords(live, running, placeAt(live, live.total))).toMatch(/· \d+ minutes in$/);
  });
});

describe("B152.10 previous and next step the marks", () => {
  it("goes to the next mark, and from a mark back to the one before", () => {
    const [first, second, third] = TIMELINE.marks;
    if (!first || !second || !third) throw new Error("too few marks");
    expect(markAfter(TIMELINE, 0)).toBe(first.at);
    expect(markAfter(TIMELINE, first.at)).toBe(second.at);
    expect(markBefore(TIMELINE, third.at)).toBe(second.at);
    // Before the first mark, previous is the start.
    expect(markBefore(TIMELINE, first.at)).toBe(0);
    expect(markAfter(TIMELINE, TIMELINE.total)).toBeNull();
    expect(placeAt(TIMELINE, second.at).mark).toBe(1);
  });
});

describe("B152.4, B152.6 the bar: segments as wide as their wall time, a seek is a point", () => {
  const WIDTH = 1376;

  it("fills the width, each segment at least 48 px, in order", () => {
    const bar = barOf(TIMELINE, WIDTH, placeAt(TIMELINE, TIMELINE.total));
    const widths = bar.segments.map((s) => s.w);
    expect(widths.every((w) => w >= BAR_MIN)).toBe(true);
    const sum = widths.reduce((a, b) => a + b, 0) + BAR_GAP * (widths.length - 1);
    expect(sum).toBeCloseTo(WIDTH, 6);
    bar.segments.forEach((s, i) => {
      if (i > 0) expect(s.x).toBeGreaterThan(bar.segments[i - 1]?.x ?? 0);
    });
    // Longer runs are wider: the baseline (31 minutes) is narrower than loop 1 (114).
    expect(bar.segments[0]?.w).toBeLessThan(bar.segments[1]?.w ?? 0);
    expect(bar.playhead).toBeCloseTo(WIDTH, 0);
  });

  it("moves the playhead forward as time goes on", () => {
    let last = -1;
    for (let t = 0; t <= TIMELINE.total; t += 5) {
      const x = barOf(TIMELINE, WIDTH, placeAt(TIMELINE, t)).playhead;
      expect(x).toBeGreaterThanOrEqual(last);
      last = x;
    }
  });

  it("seeks to the last event at or before the point clicked", () => {
    const bar = barOf(TIMELINE, WIDTH, placeAt(TIMELINE, 0));
    const loop2 = bar.segments[2];
    if (!loop2) throw new Error("no loop 2");
    const t = timeAtX(TIMELINE, bar, loop2.x + loop2.w / 2);
    const place = placeAt(TIMELINE, t);
    expect(place.segment).toBe(2);
    const log = RUN_LIST[2]?.log ?? [];
    const first = ms(log[0] as Envelope);
    const half = first + ((TIMELINE.segments[2]?.minutes ?? 0) * 60000) / 2;
    const applied = log[place.applied - 1] as Envelope;
    expect(ms(applied)).toBeLessThanOrEqual(half);
    const next = log[place.applied];
    if (next) expect(ms(next)).toBeGreaterThan(half);
  });
});

describe("B152.7 how far behind the head a place is", () => {
  it("is nothing at the head and the minutes since the place's event before it", () => {
    expect(behindMinutes(TIMELINE, RUN_LIST, placeAt(TIMELINE, TIMELINE.total))).toBe(0);
    const behind = behindMinutes(TIMELINE, RUN_LIST, placeAt(TIMELINE, startOf(TIMELINE, 4)));
    expect(behind).toBe(Math.round(TIMELINE.segments[4]?.minutes ?? 0));
  });
});
