// One state per agent, from the log (design note 145 §2a, B145.8 to B145.11): what is happening
// to each agent now, the first of seven states that holds, in the note's order. Every view that
// says what an agent is doing (the floor's tag, the agents rail, the Agent view, Results and the
// Overview) reads its words here, so they cannot disagree. A fold over the envelopes: the live
// page steps it one event at a time, a replay folds the prefix up to its cursor, and the two are
// the same (B145.15). Pure.

import { departmentTitle } from "../domain/titles";
import type { Envelope } from "../domain/types";
import {
  AGENT_NOW_ORDER,
  type AgentNow,
  type AgentNowOf,
  type AgentNowState,
  type FloorSentenceOf,
  type Focus,
  LAYER_OF_ID,
  type LayerName,
  PLACE_OF_STATE,
  STAGE,
  STATE_WORDS,
  type Vocabulary,
  words,
} from "./contract";

type Payload = Envelope["payload"];

interface OpenRequest {
  readonly seq: number;
  readonly agent: string;
  readonly department: string | null;
  readonly reason: string;
  readonly note: string;
}

interface Trial {
  readonly block: number;
  readonly blocks: number;
  readonly layers: readonly string[];
  readonly label: string | null;
  /** Its latest block was played and the next has not started: still on trial (round 4). */
  readonly played?: boolean;
}

interface Study {
  readonly layer: string;
  readonly labRunner: boolean;
}

/** The fold's state: everything `agentNow` needs, kept per agent. */
export interface NowFold {
  /** Agents in the order the log first names them, with the department it last placed them. */
  readonly agents: ReadonlyMap<string, string | null>;
  readonly requests: ReadonlyMap<number, OpenRequest>;
  readonly sealed: ReadonlyMap<string, readonly string[]>;
  readonly trials: ReadonlyMap<string, Trial>;
  readonly studies: ReadonlyMap<string, Study>;
  /** Open episodes: episode (or agent and task) to agent. */
  readonly episodes: ReadonlyMap<string, string>;
  readonly setAside: ReadonlyMap<string, string>;
  /** The run's learning subject: a comparison's or a layer experiment's agent and its name. */
  readonly experiment: string | null;
  readonly subject: string | null;
  /** The next agent a scenarios experiment's memory names, for a loop's diagnosis. */
  readonly next: string | null;
  /** The latest candidate each layer froze, by layer id, for the trial's words. */
  readonly candidates: ReadonlyMap<string, string | null>;
  readonly wins: number;
  readonly losses: number;
  /** The departments' titles as the run records them. */
  readonly titles: ReadonlyMap<string, string>;
  /** Whether the run named its agents (`RunStarted.agents`): then an episode played by someone
   * else (a person playing a visit) adds no agent. */
  readonly roster: boolean;
}

export const EMPTY_NOW: NowFold = {
  agents: new Map(),
  requests: new Map(),
  sealed: new Map(),
  trials: new Map(),
  studies: new Map(),
  episodes: new Map(),
  setAside: new Map(),
  experiment: null,
  subject: null,
  next: null,
  candidates: new Map(),
  wins: 0,
  losses: 0,
  titles: new Map(),
  roster: false,
};

function withEntry<K, V>(map: ReadonlyMap<K, V>, key: K, value: V): Map<K, V> {
  return new Map(map).set(key, value);
}

function without<K, V>(map: ReadonlyMap<K, V>, key: K): Map<K, V> {
  const next = new Map(map);
  next.delete(key);
  return next;
}

/** The agent named, placed in `department` when the event says where it works. */
function named(fold: NowFold, agent: string | null | undefined, department?: string | null) {
  if (!agent) return fold.agents;
  const known = fold.agents.get(agent);
  if (known !== undefined && (department === undefined || department === null)) return fold.agents;
  return withEntry(fold.agents, agent, department ?? known ?? null);
}

/** The request an event answers or withdraws (`habitat_core.requests.named_request`). */
function answered(payload: Payload): number | null {
  switch (payload.type) {
    case "ArtefactPromoted":
    case "PromotionDeclined":
    case "RolledBack":
    case "PluginApproved":
    case "EpisodeReviewed":
      return payload.request ?? null;
    case "RequestAcknowledged":
    case "RequestWithdrawn":
      return payload.request;
    default:
      return null;
  }
}

function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

function registeredAgent(registration: Readonly<Record<string, unknown>>): string | null {
  const spec = registration.spec;
  if (spec === null || typeof spec !== "object" || Array.isArray(spec)) return null;
  return text((spec as Readonly<Record<string, unknown>>).agent);
}

/** A candidate's id as a config names it: its context, harness or model option. */
function candidateId(config: unknown): string | null {
  if (config === null || typeof config !== "object") return null;
  const c = config as Readonly<Record<string, unknown>>;
  return text(c.context) ?? text(c.harness) ?? text(c.option);
}

/** The seat a run names for the human desk (`AgentRef` id `human`): a person, not an agent. */
export const HUMAN_DESK = "human";

/** One event folded in. */
export function stepNow(fold: NowFold, envelope: Envelope): NowFold {
  const p = envelope.payload;
  switch (p.type) {
    case "RunStarted": {
      let agents = fold.agents;
      // §2f: a person is drawn apart from agents: the human desk's seat is not one of them.
      for (const a of p.agents.filter((found) => found.id !== HUMAN_DESK)) {
        const home = a.badges.find((b) => p.departments.some((d) => d.id === b)) ?? null;
        if (!agents.has(a.id)) agents = withEntry(agents, a.id, home);
      }
      const titles = new Map(fold.titles);
      for (const d of p.departments) titles.set(d.id, d.title ?? d.name);
      return { ...fold, agents, titles, roster: fold.roster || p.agents.length > 0 };
    }
    case "PersonRequested": {
      if (!p.agent) return fold;
      const request: OpenRequest = {
        seq: envelope.seq,
        agent: p.agent,
        department: p.department ?? null,
        reason: p.reason,
        note: p.note ?? "",
      };
      return {
        ...fold,
        agents: named(fold, p.agent, p.department),
        requests: withEntry(fold.requests, envelope.seq, request),
      };
    }
    case "SealedMeasurementStarted":
      return {
        ...fold,
        agents: named(fold, p.agent),
        sealed: withEntry(fold.sealed, p.agent, p.departments),
      };
    case "SealedMeasurementEnded":
      return { ...fold, sealed: without(fold.sealed, p.agent) };
    case "ComparisonRegistered": {
      const agent = registeredAgent(p.registration);
      return { ...fold, agents: named(fold, agent), experiment: p.experiment, subject: agent };
    }
    case "LabPlanned":
      return {
        ...fold,
        agents: named(fold, p.agent),
        experiment: p.experiment,
        subject: p.agent,
      };
    case "ComparisonLayerStarted":
      return {
        ...fold,
        agents: named(fold, p.agent, p.department),
        studies: withEntry(fold.studies, p.agent, {
          layer: p.layer,
          labRunner: Boolean(p.lab_runner),
        }),
      };
    case "CandidateFrozen": {
      const studies = new Map(
        [...fold.studies].filter(([, study]) => study.layer !== p.layer),
      ) as ReadonlyMap<string, Study>;
      return {
        ...fold,
        studies,
        candidates: withEntry(fold.candidates, p.layer, candidateId(p.candidate)),
      };
    }
    case "ComparisonBlockStarted": {
      if (fold.subject === null) return fold;
      return {
        ...fold,
        trials: withEntry(fold.trials, fold.subject, {
          block: p.block,
          blocks: p.blocks,
          layers: p.layers,
          label: null,
        }),
      };
    }
    case "ComparisonBlockPlayed": {
      let wins = fold.wins;
      let losses = fold.losses;
      for (const pair of p.pairs) {
        if (pair.candidate_passed && !pair.condition_passed) wins += 1;
        else if (pair.condition_passed && !pair.candidate_passed) losses += 1;
      }
      // A candidate stays on trial between blocks, until its arm stops or the comparison is
      // claimed (note 145 §2a: it is being measured); the block it played is named.
      const trials = new Map(
        [...fold.trials].map(([agent, trial]) => [
          agent,
          trial.block === p.block && trial.label === null ? { ...trial, played: true } : trial,
        ]),
      );
      return { ...fold, trials, wins, losses };
    }
    case "ComparisonArmStopped": {
      const trials = new Map<string, Trial>();
      for (const [agent, trial] of fold.trials) {
        const layers = trial.layers.filter((l) => l !== p.layer);
        if (layers.length > 0 || trial.label !== null) trials.set(agent, { ...trial, layers });
      }
      return { ...fold, trials };
    }
    case "ComparisonClaimed": {
      // A claim ends the comparison, whether or not every block it started was played (a
      // budget can cut a block before its episodes) and every layer froze a candidate.
      return {
        ...fold,
        trials: new Map([...fold.trials].filter(([, t]) => t.label !== null)),
        studies: new Map(),
      };
    }
    case "MemoryUpdated": {
      const setAside = new Map<string, string>();
      for (const memory of p.agents) {
        if (memory.status !== "open")
          setAside.set(memory.agent, memory.status_text || memory.status);
      }
      let agents = fold.agents;
      for (const memory of p.agents)
        agents = withEntry(agents, memory.agent, agents.get(memory.agent) ?? memory.store);
      return { ...fold, agents, setAside, next: p.next ?? null };
    }
    case "LoopPlanned":
    case "PhaseDiagnosed": {
      const agent = fold.next ?? fold.subject;
      if (agent === null) return fold;
      const layer = p.type === "LoopPlanned" ? (p.phase ?? "prompt") : p.layer;
      return {
        ...fold,
        agents: named(fold, agent),
        studies: withEntry(fold.studies, agent, { layer, labRunner: true }),
      };
    }
    case "AttemptProposed": {
      return { ...fold, studies: new Map() };
    }
    case "LabStepStarted": {
      const agent = p.agent ?? null;
      // Its step's start ends the diagnosis that led to it.
      const studies = agent === null ? new Map<string, Study>() : without(fold.studies, agent);
      if (agent === null || p.items <= 0) return { ...fold, studies };
      return {
        ...fold,
        agents: named(fold, agent),
        studies,
        trials: withEntry(fold.trials, agent, {
          block: 0,
          blocks: 0,
          layers: [p.layer],
          label: p.label,
        }),
      };
    }
    case "LabStepped": {
      const trials = new Map([...fold.trials].filter(([, t]) => t.label === null));
      return { ...fold, trials };
    }
    case "EpisodeStarted": {
      const key = p.episode_id ?? `${p.agent}\u0000${p.task_id}`;
      const counted = !fold.roster || fold.agents.has(p.agent);
      return {
        ...fold,
        agents: counted ? named(fold, p.agent, p.department) : fold.agents,
        episodes: withEntry(fold.episodes, key, p.agent),
      };
    }
    case "EpisodeCompleted":
    case "EpisodeAborted": {
      const key = p.episode_id ?? `${p.agent}\u0000${p.task_id}`;
      return { ...fold, episodes: without(fold.episodes, key) };
    }
    default: {
      const request = answered(p);
      if (request === null || !fold.requests.has(request)) return fold;
      return { ...fold, requests: without(fold.requests, request) };
    }
  }
}

/** The whole log folded. */
export function foldNow(log: readonly Envelope[], from: NowFold = EMPTY_NOW): NowFold {
  return log.reduce(stepNow, from);
}

const REQUEST_WHAT: Readonly<Record<string, string>> = {
  handoff: "a handed-over {case}",
  supervised_gate: "a gate decision",
  guard_hold: "a held {case}",
  autonomy_sample: "a sampled {case}",
  promotion_review: "an approval",
  plugin_approval: "a plugin to approve",
  alarm: "an alarm",
};

/** "a" or "an" before a word. */
export function article(word: string): string {
  return /^[aeiou]/i.test(word) ? `an ${word}` : `a ${word}`;
}

function layerOf(id: string): LayerName {
  return LAYER_OF_ID[id] ?? "context";
}

/** The agents' states from a folded log. */
export function nowOf(fold: NowFold, vocabulary: Vocabulary): ReadonlyMap<string, AgentNow> {
  const out = new Map<string, AgentNow>();
  const requests = [...fold.requests.values()].sort((a, b) => a.seq - b.seq);
  const working = new Set(fold.episodes.values());
  for (const [agent, department] of fold.agents) {
    const base = { agent, department, working: working.has(agent) };
    const request = requests.find((r) => r.agent === agent);
    const trial = fold.trials.get(agent);
    const study = fold.studies.get(agent);
    const reason = fold.setAside.get(agent);
    const holds: Readonly<Record<AgentNowState, boolean>> = {
      at_your_door: request !== undefined,
      sealed: fold.sealed.has(agent),
      on_trial: trial !== undefined,
      studied: study !== undefined,
      working: base.working,
      set_aside: reason !== undefined,
      free: true,
    };
    const state = AGENT_NOW_ORDER.find((s) => holds[s]) ?? "free";
    const place = PLACE_OF_STATE[state];
    switch (state) {
      case "at_your_door": {
        const template = REQUEST_WHAT[request?.reason ?? ""] ?? "a request";
        const what = request?.note || words(template, vocabulary);
        out.set(agent, {
          ...base,
          state,
          place,
          what,
          request: request?.seq ?? 0,
          words: `Waiting for you: ${what}`,
        });
        break;
      }
      case "sealed":
        out.set(agent, { ...base, state, place, words: "Being graded under seal" });
        break;
      case "on_trial": {
        const t = trial as Trial;
        const layer = layerOf(t.layers[0] ?? "prompt");
        const candidate = fold.candidates.get(t.layers[0] ?? "") ?? null;
        const what = t.label ?? `the new ${layer}`;
        const blocks =
          t.label === null
            ? `, block ${t.block + 1} of ${t.blocks}${t.played ? " played" : ""}`
            : "";
        out.set(agent, {
          ...base,
          state,
          place,
          layer,
          candidate,
          ...(t.label === null ? { block: t.block + 1, blocks: t.blocks } : {}),
          words: `On trial: ${what}${blocks}`,
        });
        break;
      }
      case "studied": {
        const s = study as Study;
        const layer = layerOf(s.layer);
        const who = s.labRunner ? "The lab runner" : "A learner";
        out.set(agent, {
          ...base,
          state,
          place,
          layer,
          candidate: null,
          words: `${who} is writing its ${layer} ${vocabulary.change}`,
        });
        break;
      }
      case "working":
        out.set(agent, {
          ...base,
          state,
          place,
          words: `Working on ${article(vocabulary.case)}`,
        });
        break;
      case "set_aside":
        out.set(agent, {
          ...base,
          state,
          place,
          reason: reason ?? "",
          words: `Set aside: ${reason ?? ""}`,
        });
        break;
      case "free":
        out.set(agent, { ...base, state, place, words: "At its desk" });
        break;
    }
  }
  return out;
}

/** B145.8: every agent of the run and its one state; the same log, the same states. */
export const agentNow: AgentNowOf = (log, vocabulary) => nowOf(foldNow(log), vocabulary);

/** The open requests to a person, oldest first, as the desk rail reads them. */
export function openRequests(fold: NowFold): readonly OpenRequest[] {
  return [...fold.requests.values()].sort((a, b) => a.seq - b.seq);
}

function waiting(count: number): string {
  if (count === 0) return "Nothing waits for you.";
  return count === 1 ? "One thing waits for you." : `${count} things wait for you.`;
}

function counted(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

function inFocus(now: AgentNow, focus: Focus | undefined): boolean {
  return !focus?.department || now.department === focus.department;
}

/** The floor's one sentence (§2c, B145.45): the learning in progress, then what waits for the
 * person; a focus limits it to one department and says so. */
export function sentenceOf(
  fold: NowFold,
  now: ReadonlyMap<string, AgentNow>,
  vocabulary: Vocabulary,
  focus?: Focus,
): string {
  const shown = [...now.values()].filter((n) => inFocus(n, focus));
  const requests = openRequests(fold).filter(
    (r) =>
      !focus?.department || (r.department ?? now.get(r.agent)?.department) === focus.department,
  );
  const title = (id: string) => fold.titles.get(id) ?? departmentTitle(id);
  const prefix = focus?.department ? `${title(focus.department)} only: ` : "";
  const learning =
    shown.find((n) => n.state === "on_trial") ??
    shown.find((n) => n.state === "studied") ??
    shown.find((n) => n.state === "sealed") ??
    shown.find((n) => n.agent === fold.subject) ??
    null;
  const name = (agent: string) => agent.charAt(0).toUpperCase() + agent.slice(1);
  let head: string;
  if (learning !== null && (fold.experiment !== null || learning.state !== "free")) {
    const where = learning.department ? ` in ${title(learning.department)}` : "";
    const who = `${fold.experiment ? `${fold.experiment}, ` : ""}${name(learning.agent)}${where}`;
    const doing =
      learning.state === "on_trial" && learning.block !== undefined
        ? `block ${learning.block} of ${learning.blocks} on trial, ${counted(fold.wins, "win", "wins")} and ${counted(fold.losses, "loss", "losses")} so far`
        : learning.state === "on_trial"
          ? learning.words.replace(/^On trial: /, "on trial: ")
          : learning.state === "studied"
            ? learning.words.charAt(0).toLowerCase() + learning.words.slice(1)
            : learning.state === "sealed"
              ? "being graded under seal"
              : learning.words.charAt(0).toLowerCase() + learning.words.slice(1);
    head = `${who}: ${doing}.`;
  } else {
    const busy = shown.filter((n) => n.working).length;
    const agents = `${shown.length} ${shown.length === 1 ? vocabulary.agent : `${vocabulary.agent}s`}`;
    head = `${agents}, ${busy} working.`;
  }
  return `${prefix}${head} ${waiting(requests.length)}`;
}

/** The stage's one sentence (§2e, Track D): the floor's sentence for a room that reads it from
 * the back, at most `STAGE.captionWords` words: who is learning and what is happening to it,
 * without the experiment's name or the desk's count (the scoreboard and the desk say those). */
export function stageSentenceOf(
  fold: NowFold,
  now: ReadonlyMap<string, AgentNow>,
  vocabulary: Vocabulary,
  focus?: Focus,
): string {
  const title = (id: string) => fold.titles.get(id) ?? departmentTitle(id);
  const shown = [...now.values()].filter((n) => inFocus(n, focus));
  const learning =
    shown.find((n) => n.agent === fold.subject) ??
    shown.find((n) => n.state === "on_trial" || n.state === "studied" || n.state === "sealed") ??
    null;
  if (learning === null) return sentenceOf(fold, now, vocabulary, focus);
  const name = learning.agent.charAt(0).toUpperCase() + learning.agent.slice(1);
  const who = learning.department ? `${name} in ${title(learning.department)}` : name;
  const doing: Record<AgentNowState, string> = {
    at_your_door: "waiting for you to decide",
    sealed: "being graded under seal",
    on_trial:
      learning.block !== undefined
        ? `block ${learning.block} of ${learning.blocks} on trial, ${counted(fold.wins, "win", "wins")}, ${counted(fold.losses, "loss", "losses")}`
        : "on trial",
    studied: "the lab runner is writing a change",
    working: words("working on {cases}", vocabulary),
    set_aside: "set aside",
    free:
      fold.wins + fold.losses > 0
        ? `${counted(fold.wins, "win", "wins")} and ${counted(fold.losses, "loss", "losses")}, at its desk`
        : "at its desk",
  };
  // A focus says so (B145.45): "Accounts only: ...".
  const prefix = focus?.department ? `${title(focus.department)} only: ` : "";
  const sentence = `${prefix}${who}: ${doing[learning.state]}.`;
  const limit = STAGE.captionWords;
  return sentence.split(/\s+/).length <= limit
    ? sentence
    : `${prefix}${who}: ${STATE_WORDS[learning.state].toLowerCase()}.`;
}

/** The stage's sentence from the log (`FloorSentenceOf`). */
export const stageSentence: FloorSentenceOf = (log, now, vocabulary, focus) =>
  stageSentenceOf(foldNow(log), now, vocabulary, focus);

/** B145.12: the floor's one sentence from the log. */
export const floorSentence: FloorSentenceOf = (log, now, vocabulary, focus) =>
  sentenceOf(foldNow(log), now, vocabulary, focus);
