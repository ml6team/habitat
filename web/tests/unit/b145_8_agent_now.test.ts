import { describe, expect, it } from "vitest";
import type { Envelope } from "../../src/domain/types";
import {
  agentNow,
  EMPTY_NOW,
  floorSentence,
  foldNow,
  nowOf,
  sentenceOf,
  stepNow,
} from "../../src/floor/agent-now";
import {
  AGENT_NOW_ORDER,
  type AgentNowState,
  DEFAULT_VOCABULARY,
  PLACE_OF_STATE,
  vocabularyOf,
} from "../../src/floor/contract";

type Payload = Record<string, unknown> & { readonly type: string };

/** A log from payloads, in order; only the fields the fold reads are given. */
function logOf(payloads: readonly Payload[]): Envelope[] {
  return payloads.map(
    (payload, seq) =>
      ({
        seq,
        run: "r",
        at: `2026-11-16T09:${String(seq % 60).padStart(2, "0")}:00Z`,
        actor: { kind: payload.type === "RequestAcknowledged" ? "human" : "system", id: "t" },
        payload,
        prev: "",
        hash: "",
      }) as unknown as Envelope,
  );
}

const AGENTS = ["ana", "bo", "cy"] as const;
const started: Payload = {
  type: "RunStarted",
  run_id: "r",
  workspace: "w",
  profile: "p",
  seed: 0,
  departments: [
    { id: "north", name: "North", domain: "n" },
    { id: "south", name: "South", domain: "s" },
  ],
  agents: [
    { id: "ana", name: "Ana", badges: ["north"] },
    { id: "bo", name: "Bo", badges: ["south"] },
    { id: "cy", name: "Cy", badges: ["north"] },
  ],
  layout: { width: 1, height: 1, rooms: [], facilities: [] },
};
const registered: Payload = {
  type: "ComparisonRegistered",
  experiment: "trial-ana",
  seed: 0,
  digest: "d",
  registration: { spec: { agent: "ana" } },
};

const request = (agent: string): Payload => ({
  type: "PersonRequested",
  route: "gate",
  loop: "in",
  purpose: "decision",
  reason: "supervised_gate",
  subject: { kind: "decision", id: "1" },
  answerers: ["human"],
  agent,
  department: "north",
  note: "",
});
const episode = (agent: string, id: string): Payload => ({
  type: "EpisodeStarted",
  agent,
  department: agent === "bo" ? "south" : "north",
  task_id: id,
  split: "train",
  seed: 0,
  episode_id: id,
});
const completed = (agent: string, id: string): Payload => ({
  type: "EpisodeCompleted",
  agent,
  department: agent === "bo" ? "south" : "north",
  task_id: id,
  passed: true,
  reward_basis: ["DB"],
  episode_id: id,
});
const seal = (agent: string): Payload => ({
  type: "SealedMeasurementStarted",
  agent,
  purpose: "gate",
  departments: ["north"],
});
const unseal = (agent: string): Payload => ({
  type: "SealedMeasurementEnded",
  agent,
  outcome: "measured",
});
const layerStarted = (agent: string): Payload => ({
  type: "ComparisonLayerStarted",
  layer: "prompt",
  agent,
  department: "north",
  lab_runner: "claude-code",
});
const frozen: Payload = {
  type: "CandidateFrozen",
  layer: "prompt",
  candidate: { context: "sha256:new" },
  spend: {},
};
const block = (n: number): Payload => ({
  type: "ComparisonBlockStarted",
  block: n,
  blocks: 20,
  tasks: 10,
  layers: ["prompt"],
});
const played = (n: number, wins: number, losses: number): Payload => ({
  type: "ComparisonBlockPlayed",
  block: n,
  spend: {},
  pairs: [
    ...Array.from({ length: wins }, () => ({ candidate_passed: true, condition_passed: false })),
    ...Array.from({ length: losses }, () => ({ candidate_passed: false, condition_passed: true })),
    { candidate_passed: true, condition_passed: true },
  ],
});
const memory = (agent: string, status: string, text: string): Payload => ({
  type: "MemoryUpdated",
  loop: 1,
  agents: [{ agent, store: "south", status, status_text: text }],
});

/** A seeded draw, so a failing log can be found again. */
function draws(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    return state / 2 ** 32;
  };
}

/** A random log over the events the states read, for three agents; requests are answered by
 * their sequence number. */
function randomLog(seed: number, length = 60): Envelope[] {
  const next = draws(seed);
  const pick = <T>(xs: readonly T[]): T => xs[Math.floor(next() * xs.length)] as T;
  const payloads: Payload[] = [started, registered];
  const openEpisodes: [string, string][] = [];
  const openRequests: number[] = [];
  let blockNo = 0;
  for (let i = 0; i < length; i++) {
    const agent = pick(AGENTS);
    const roll = next();
    if (roll < 0.2) {
      const id = `e${i}`;
      openEpisodes.push([agent, id]);
      payloads.push(episode(agent, id));
    } else if (roll < 0.35 && openEpisodes.length > 0) {
      const [a, id] = openEpisodes.splice(Math.floor(next() * openEpisodes.length), 1)[0] as [
        string,
        string,
      ];
      payloads.push(completed(a, id));
    } else if (roll < 0.45) {
      openRequests.push(payloads.length);
      payloads.push(request(agent));
    } else if (roll < 0.52 && openRequests.length > 0) {
      payloads.push({
        type: "RequestAcknowledged",
        request: openRequests.shift(),
        verdict: "ok",
      });
    } else if (roll < 0.6) payloads.push(seal(agent));
    else if (roll < 0.66) payloads.push(unseal(agent));
    else if (roll < 0.72) payloads.push(layerStarted(agent));
    else if (roll < 0.76) payloads.push(frozen);
    else if (roll < 0.82) payloads.push(block(blockNo));
    else if (roll < 0.88) {
      payloads.push(played(blockNo, Math.floor(next() * 3), Math.floor(next() * 3)));
      blockNo += 1;
    } else if (roll < 0.94) payloads.push(memory(agent, pick(["open", "done"]), "settled"));
  }
  return logOf(payloads);
}

/** An oracle written apart from the fold: which states hold for an agent at the end of a log. */
function holding(log: readonly Envelope[], agent: string): Set<AgentNowState> {
  const requests = new Map<number, string>();
  let sealed = false;
  let studied = false;
  let trial = false;
  const episodes = new Set<string>();
  let aside = false;
  for (const { seq, payload: raw } of log) {
    const p = raw as unknown as Payload;
    if (p.type === "PersonRequested" && p.agent === agent) requests.set(seq, agent);
    if (p.type === "RequestAcknowledged") requests.delete(p.request as number);
    if (p.type === "SealedMeasurementStarted" && p.agent === agent) sealed = true;
    if (p.type === "SealedMeasurementEnded" && p.agent === agent) sealed = false;
    if (p.type === "ComparisonLayerStarted" && p.agent === agent) studied = true;
    if (p.type === "CandidateFrozen") studied = false;
    if (p.type === "ComparisonBlockStarted" && agent === "ana") trial = true;
    // Note 145 §2a: on trial from the first block until the arm stops or the run is claimed,
    // between blocks too (round 4; the generator's comparisons have one layer).
    if (p.type === "ComparisonArmStopped" || p.type === "ComparisonClaimed") trial = false;
    if (p.type === "EpisodeStarted" && p.agent === agent) episodes.add(p.episode_id as string);
    if (p.type === "EpisodeCompleted") episodes.delete(p.episode_id as string);
    if (p.type === "MemoryUpdated") {
      const found = (p.agents as { agent: string; status: string }[]).find(
        (m) => m.agent === agent,
      );
      aside = found !== undefined && found.status !== "open";
    }
  }
  const out = new Set<AgentNowState>(["free"]);
  if (requests.size > 0) out.add("at_your_door");
  if (sealed) out.add("sealed");
  if (trial) out.add("on_trial");
  if (studied) out.add("studied");
  if (episodes.size > 0) out.add("working");
  if (aside) out.add("set_aside");
  return out;
}

describe("B145.8 one state per agent, the first that holds", () => {
  it("gives every agent of the run exactly one state, the first in the note's order that holds", () => {
    for (let seed = 1; seed <= 200; seed++) {
      const log = randomLog(seed);
      const now = agentNow(log, DEFAULT_VOCABULARY);
      expect([...now.keys()].sort()).toEqual([...AGENTS]);
      for (const agent of AGENTS) {
        const found = now.get(agent);
        const holds = holding(log, agent);
        const first = AGENT_NOW_ORDER.find((s) => holds.has(s));
        expect(found?.state, `seed ${seed}, ${agent}`).toBe(first);
        expect(found?.place).toBe(PLACE_OF_STATE[found?.state ?? "free"]);
        expect(found?.words.length).toBeGreaterThan(0);
      }
    }
  });

  it("gives the same states for the same log", () => {
    for (let seed = 1; seed <= 50; seed++) {
      const log = randomLog(seed);
      expect(agentNow(log, DEFAULT_VOCABULARY)).toEqual(agentNow([...log], DEFAULT_VOCABULARY));
    }
  });

  it("says each state in the note's words, after the vocabulary", () => {
    const vocabulary = vocabularyOf({ case: "invoice" });
    const log = logOf([
      started,
      registered,
      layerStarted("ana"),
      episode("bo", "e1"),
      memory("cy", "done", "settled in learning loop 1"),
    ]);
    const now = agentNow(log, vocabulary);
    expect(now.get("ana")?.words).toBe("The lab runner is writing its context change");
    expect(now.get("bo")?.words).toBe("Working on an invoice");
    expect(now.get("cy")?.words).toBe("Set aside: settled in learning loop 1");
    const trial = agentNow(
      logOf([started, registered, frozen, block(0), played(0, 2, 1), block(1)]),
      vocabulary,
    );
    expect(trial.get("ana")?.words).toBe("On trial: the new context, block 2 of 20");
    expect(trial.get("ana")?.candidate).toBe("sha256:new");
    const sealed = agentNow(logOf([started, seal("cy")]), vocabulary);
    expect(sealed.get("cy")?.words).toBe("Being graded under seal");
    expect(sealed.get("ana")?.words).toBe("At its desk");
  });
});

describe("B145.9 a request to a person wins, and the episode still counts", () => {
  it("is at your door with its episode in progress, working for the rail", () => {
    const log = logOf([started, episode("bo", "e1"), request("bo")]);
    const bo = agentNow(log, DEFAULT_VOCABULARY).get("bo");
    expect(bo?.state).toBe("at_your_door");
    expect(bo?.place).toBe("your_desk");
    expect(bo?.working).toBe(true);
    expect(bo?.request).toBe(2);
    expect(bo?.words).toBe("Waiting for you: a gate decision");
  });

  it("returns to its work once the request is answered", () => {
    const log = logOf([
      started,
      episode("bo", "e1"),
      request("bo"),
      { type: "RequestAcknowledged", request: 2, verdict: "ok" },
    ]);
    expect(agentNow(log, DEFAULT_VOCABULARY).get("bo")?.state).toBe("working");
  });
});

describe("B145.12 the floor's one sentence", () => {
  it("names the experiment, the agent, the block and the tally, then what waits", () => {
    const log = logOf([started, registered, frozen, block(0), played(0, 3, 1), block(1)]);
    const now = agentNow(log, DEFAULT_VOCABULARY);
    expect(floorSentence(log, now, DEFAULT_VOCABULARY)).toBe(
      "trial-ana, Ana in North: block 2 of 20 on trial, 3 wins and 1 loss so far. Nothing waits for you.",
    );
    const waiting = logOf([started, request("bo"), request("cy")]);
    expect(floorSentence(waiting, agentNow(waiting, DEFAULT_VOCABULARY), DEFAULT_VOCABULARY)).toBe(
      "3 agents, 0 working. 2 things wait for you.",
    );
  });
});

describe("B145.15 a replay at any cursor equals what the live page showed then", () => {
  it("folds a prefix to the states the live fold held after that event", () => {
    for (let seed = 1; seed <= 40; seed++) {
      const log = randomLog(seed, 40);
      let live = EMPTY_NOW;
      log.forEach((envelope, index) => {
        live = stepNow(live, envelope);
        const replayed = foldNow(log.slice(0, index + 1));
        expect(nowOf(replayed, DEFAULT_VOCABULARY)).toEqual(nowOf(live, DEFAULT_VOCABULARY));
        expect(sentenceOf(replayed, nowOf(replayed, DEFAULT_VOCABULARY), DEFAULT_VOCABULARY)).toBe(
          sentenceOf(live, nowOf(live, DEFAULT_VOCABULARY), DEFAULT_VOCABULARY),
        );
      });
    }
  });
});

describe("B145.8 the run's agents are the ones it names", () => {
  it("adds no agent for an episode someone else plays, once the run has named its agents", () => {
    const log = logOf([started, episode("human", "e9")]);
    expect([...agentNow(log, DEFAULT_VOCABULARY).keys()].sort()).toEqual([...AGENTS]);
    const unnamed = logOf([episode("ana", "e1")]);
    expect([...agentNow(unnamed, DEFAULT_VOCABULARY).keys()]).toEqual(["ana"]);
  });
});

describe("B145.8 a claim ends a comparison's trial and its study", () => {
  it("leaves the trial when a budget cut the block before it was played", () => {
    const claimed = { type: "ComparisonClaimed", claims: [] };
    const cut = logOf([started, registered, frozen, block(0), claimed]);
    expect(agentNow(cut, DEFAULT_VOCABULARY).get("ana")?.state).toBe("free");
    const unfrozen = logOf([started, registered, layerStarted("ana"), claimed]);
    expect(agentNow(unfrozen, DEFAULT_VOCABULARY).get("ana")?.state).toBe("free");
  });
});
