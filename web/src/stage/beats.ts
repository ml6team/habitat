// Design note 145 §2e (B145.22): a run cut into beats, pure. The same log gives the same beats
// in the same order; a beat the log does not hold is absent, never empty. Every word is a
// template over the vocabulary and the record's own names: no environment is named here.
import type { Envelope, Payload } from "../domain/types";
import {
  BEAT_ORDER,
  type Beat,
  type BeatCard,
  type BeatKind,
  type BeatsFrom,
  type ChangedRow,
  DECISION_WORDS,
  LAYER_OF_ID,
  type LayerName,
  OUTCOME,
  RECOMMENDATION_WORDS,
  VERDICT_OF_DECISION,
  VERDICT_WORDS,
  type Vocabulary,
  words,
} from "../floor/contract";

type Of<T extends Payload["type"]> = Extract<Payload, { type: T }>;
type Pair = Of<"ComparisonBlockPlayed">["pairs"][number];

/** The record's names: agents and departments by id, from `RunStarted`. */
export interface Names {
  readonly agents: ReadonlyMap<string, string>;
  readonly departments: ReadonlyMap<string, string>;
}

export function namesOf(log: readonly Envelope[]): Names {
  const agents = new Map<string, string>();
  const departments = new Map<string, string>();
  for (const { payload } of log) {
    if (payload.type !== "RunStarted") continue;
    for (const a of payload.agents) agents.set(a.id, a.name);
    // A department by its title, as the floor's sentence names it (its short title, not its long
    // name), its name where it has none.
    for (const d of payload.departments) departments.set(d.id, d.title ?? d.name);
  }
  return { agents, departments };
}

const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const asText = (value: unknown): string | null => (typeof value === "string" ? value : null);
const asRecord = (value: unknown): Readonly<Record<string, unknown>> =>
  value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};

/** The agent and department a comparison registered (`registration.spec`), if it names them. */
export function registeredAgent(log: readonly Envelope[]): {
  readonly agent: string | null;
  readonly department: string | null;
} {
  for (const { payload } of log) {
    if (payload.type !== "ComparisonRegistered") continue;
    const spec = asRecord(payload.registration.spec);
    return { agent: asText(spec.agent), department: asText(spec.department) };
  }
  for (const { payload } of log) {
    if (payload.type === "ComparisonLayerStarted") {
      return { agent: payload.agent, department: payload.department };
    }
  }
  return { agent: null, department: null };
}

/** Episodes whose grade is not a verdict: ungradable, or completed and never graded. A pair
 * that holds one adds no token to the scoreboard (B145.35). */
export function unverifiedEpisodes(log: readonly Envelope[]): ReadonlySet<string> {
  const graded = new Map<string, string>();
  const completed = new Set<string>();
  for (const { payload } of log) {
    if (payload.type === "EpisodeGraded") graded.set(payload.episode_id, payload.outcome);
    if (payload.type === "EpisodeCompleted" && payload.episode_id) {
      completed.add(payload.episode_id);
    }
  }
  const found = new Set<string>();
  for (const [episode, outcome] of graded) if (outcome === "ungradable") found.add(episode);
  for (const episode of completed) if (!graded.has(episode)) found.add(episode);
  return found;
}

export type PairToken = "win" | "loss" | null;

/** A decided pair: a win when only the new version passed, a loss when only the old one did,
 * no token otherwise or when either episode has no verified outcome (contract, B145.25). */
export function tokenOf(pair: Pair, unverified: ReadonlySet<string>): PairToken {
  if (unverified.has(pair.candidate_episode) || unverified.has(pair.condition_episode)) {
    return null;
  }
  if (pair.candidate_passed && !pair.condition_passed) return "win";
  if (pair.condition_passed && !pair.candidate_passed) return "loss";
  return null;
}

// --- The cards' words ------------------------------------------------------------------------

export const BEAT_NAMES: Readonly<Record<BeatKind, string>> = {
  baseline: "The baseline",
  studied: "Studied",
  change_written: "A change is written",
  on_trial: "On trial",
  tally: "The tally",
  verdict: "The verdict",
  under_seal: "Under seal",
  at_your_door: "At your door",
  decision: "The decision",
  what_changed: "What changed for people",
};

const REQUEST_WHAT: Readonly<Record<string, string>> = {
  supervised_gate: "{agent}'s {layer}{change} waits for a {person}",
  guard_hold: "{agent}'s {layer}{change} waits for a {person}",
  promotion_review: "{agent}'s adopted {layer}{change} waits for a {person}",
};

/** What a request to a person asks, in the vocabulary's words and never an id (§2f: no domain
 * content in motion): "{agent}'s context {change} waits for a {person}". The ids stay in the evidence
 * a paused beat opens. */
export function askedWords(
  agent: string,
  layer: string | null,
  reason: string,
  vocabulary: Vocabulary,
): string {
  return words(REQUEST_WHAT[reason] ?? REQUEST_WHAT.supervised_gate ?? "", vocabulary, {
    agent,
    layer: layer ? `${layer} ` : "",
  });
}

/** The reasons whose request is a beat: a person deciding on the learning. Requests about a
 * single case (a hand-over, a sampled episode) are the desk's traffic on the floor. */
const DECIDING = new Set(Object.keys(REQUEST_WHAT));

const PERSON_OF_ACTOR: Readonly<Record<string, string>> = {
  human: "a {person}",
  simulated_person: "a simulated {person}",
};

/** The card's text, rendered through the vocabulary; the stage shows it and times its hold. */
export function cardWords(
  card: BeatCard,
  vocabulary: Vocabulary,
  agent: string,
  /** The request's layer, for "At your door". */
  layer: string | null = null,
): string {
  const v = (template: string, values: Record<string, string | number> = {}) =>
    words(template, vocabulary, { agent, ...values });
  switch (card.kind) {
    case "baseline":
      return card.of > 0
        ? v("{agent} resolves {rate}% of {cases}", {
            rate: Math.round((100 * card.resolved) / card.of),
          })
        : v("{agent} before learning");
    case "studied":
      return [v("The lab runner reads {agent}'s failed {cases}"), ...card.lines].join("\n");
    case "change_written":
      return [
        v("A new {layer} for {agent}", { layer: card.layer }),
        card.summary,
        ...(card.before === null ? [] : [`Before: ${card.before}`]),
        ...(card.after === null ? [] : [`After: ${card.after}`]),
      ].join("\n");
    case "on_trial":
      return v("Old and new version on the same {cases}: block {block} of {blocks}", {
        block: card.block,
        blocks: card.blocks,
      });
    case "tally":
      return "";
    case "verdict":
      return VERDICT_WORDS[card.verdict];
    case "under_seal":
      return v("Graded where no learner can look");
    case "at_your_door":
      return askedWords(agent, layer, card.reason, vocabulary);
    case "decision":
      return card.adopted ? v("Adopted by {by}", { by: v(card.by) }) : v("Refused");
    case "what_changed":
      return [
        v("What changed for people"),
        ...(card.rows.length === 0
          ? [v("No check changed")]
          : card.rows.map(
              (row) =>
                `${row.title ?? capital(DECISION_WORDS[row.kind])}: ${RECOMMENDATION_WORDS[row.before]}, now ${RECOMMENDATION_WORDS[row.after]}`,
            )),
      ].join("\n");
  }
}

/** Words for the timing: a card's whitespace-separated words. */
export function wordCount(text: string): number {
  return text.split(/\s+/).filter((word) => word !== "").length;
}

// --- The cut ---------------------------------------------------------------------------------

interface Draft {
  readonly kind: BeatKind;
  readonly start: number;
  /** The event it ends at, or null: "the next beat" (the event before the next beat starts). */
  readonly end: number | null;
  readonly agent: string | null;
  readonly department: string | null;
  readonly card: BeatCard;
  /** The request's layer, for the words of "At your door". */
  readonly layer?: string | null;
}

function firstLines(
  log: readonly Envelope[],
  agent: string | null,
  from: number,
  to: number,
  vocabulary: Vocabulary,
): { episode: string | null; lines: string[] } {
  // One failed case the learner read: the agent's first failed episode while it was studied,
  // else its last failed episode before; up to three lines of the record.
  const graded = log.filter(
    (e): e is Envelope & { payload: Of<"EpisodeGraded"> } =>
      e.payload.type === "EpisodeGraded" &&
      e.payload.outcome === "fail" &&
      (agent === null || e.payload.agent === agent),
  );
  const found =
    graded.find((e) => e.seq >= from && e.seq <= to) ??
    graded.filter((e) => e.seq < from).at(-1) ??
    null;
  if (found === null) return { episode: null, lines: [] };
  const failed = found.payload.checks.find((check) => !check.passed);
  const lines = [
    `${capital(vocabulary.case)} ${found.payload.task_id}`,
    capital(OUTCOME.verified_wrong.word),
    ...(failed === undefined ? [] : [failed.detail || failed.name.replace(/_/g, " ")]),
  ].slice(0, 3);
  return { episode: found.payload.episode_id, lines };
}

function firstSentence(note: string): string {
  const trimmed = note.trim();
  const end = trimmed.search(/[.!?](\s|$)/);
  return end === -1 ? trimmed : trimmed.slice(0, end + 1);
}

function candidateOf(payload: Of<"CandidateFrozen">): string | null {
  const found = payload.candidate;
  if (found === null) return null;
  switch (payload.layer) {
    case "prompt":
      return found.context || null;
    case "harness":
      return found.harness ?? null;
    case "model":
      return found.option ?? null;
    case "environment":
      return found.curriculum.join(",") || null;
  }
}

function namesRequest(payload: Payload, request: number): boolean {
  switch (payload.type) {
    case "ArtefactPromoted":
    case "PromotionDeclined":
    case "RolledBack":
    case "PluginApproved":
    case "EpisodeReviewed":
    case "RequestAcknowledged":
    case "RequestWithdrawn":
      return payload.request === request;
    default:
      return false;
  }
}

/** B145.22: the run's beats, in order. Pure. */
export const beatsFrom: BeatsFrom = (log, vocabulary) => {
  const names = namesOf(log);
  const registered = registeredAgent(log);
  const comparison = log.some((e) => e.payload.type === "ComparisonRegistered");
  const unverified = unverifiedEpisodes(log);
  const played = new Map<number, Of<"ComparisonBlockPlayed">>();
  const blocksOf = new Map<number, number>();
  let cap: number | null = null;
  let blockSize: number | null = null;
  const pairs: Pair[] = [];
  for (const { payload } of log) {
    if (payload.type === "ComparisonBlockPlayed") {
      played.set(payload.block, payload);
      pairs.push(...payload.pairs);
    }
    if (payload.type === "ComparisonBlockStarted") blocksOf.set(payload.block, payload.blocks);
    if (payload.type === "ComparisonRegistered") {
      const rule = asRecord(payload.registration.rule);
      cap = typeof rule.cap === "number" ? rule.cap : null;
      blockSize = typeof rule.block === "number" ? rule.block : null;
    }
  }
  const capBlocks = cap !== null && blockSize !== null ? Math.ceil(cap / blockSize) : null;
  const drafts: Draft[] = [];
  const decidedGate = { seen: false };
  const agentOf = (id: string | null | undefined) => id ?? registered.agent;

  for (const [index, envelope] of log.entries()) {
    const { payload, seq } = envelope;
    const later = log.slice(index + 1);
    switch (payload.type) {
      case "ComparisonRegistered": {
        const verified = pairs.filter(
          (p) => !unverified.has(p.condition_episode) && !unverified.has(p.candidate_episode),
        );
        drafts.push({
          kind: "baseline",
          start: seq,
          end: null,
          agent: registered.agent,
          department: registered.department,
          card: {
            kind: "baseline",
            resolved: verified.filter((p) => p.condition_passed).length,
            of: verified.length,
          },
        });
        break;
      }
      case "ComparisonLayerStarted": {
        const frozen = later.find(
          (e) => e.payload.type === "CandidateFrozen" && e.payload.layer === payload.layer,
        );
        const end = frozen?.seq ?? log.at(-1)?.seq ?? seq;
        drafts.push({
          kind: "studied",
          start: seq,
          end,
          agent: payload.agent,
          department: payload.department,
          card: { kind: "studied", ...firstLines(log, payload.agent, seq, end, vocabulary) },
        });
        break;
      }
      case "CandidateFrozen":
      case "CandidateProposed": {
        if (payload.type === "CandidateProposed" && comparison) break;
        const layer: LayerName =
          LAYER_OF_ID[payload.layer] ?? (payload.layer === "improver" ? "harness" : "context");
        const frozen = payload.type === "CandidateFrozen";
        drafts.push({
          kind: "change_written",
          start: seq,
          end: null,
          agent: frozen ? registered.agent : payload.agent,
          department: registered.department,
          card: {
            kind: "change_written",
            layer,
            candidate: frozen ? candidateOf(payload) : payload.candidate,
            summary:
              frozen && payload.note.trim() !== ""
                ? firstSentence(payload.note)
                : frozen && payload.candidate === null
                  ? words("No new {layer} was written", vocabulary, { layer })
                  : words("A new {layer}, written from failed {cases}", vocabulary, { layer }),
            before: null,
            after: null,
          },
        });
        break;
      }
      case "ComparisonBlockStarted": {
        const done = played.get(payload.block);
        const end = later.find(
          (e) => e.payload.type === "ComparisonBlockPlayed" && e.payload.block === payload.block,
        );
        const shown =
          done?.pairs.find((p) => p.candidate_passed !== p.condition_passed) ?? done?.pairs[0];
        drafts.push({
          kind: "on_trial",
          start: seq,
          end: end?.seq ?? log.at(-1)?.seq ?? seq,
          agent: registered.agent,
          department: registered.department,
          card: {
            kind: "on_trial",
            block: payload.block + 1,
            blocks: payload.blocks,
            oldEpisode: shown?.condition_episode ?? null,
            newEpisode: shown?.candidate_episode ?? null,
          },
        });
        break;
      }
      case "ComparisonBlockPlayed": {
        const tokens = payload.pairs.map((p) => tokenOf(p, unverified));
        drafts.push({
          kind: "tally",
          start: seq,
          end: seq,
          agent: registered.agent,
          department: registered.department,
          card: {
            kind: "tally",
            block: payload.block + 1,
            blocks: blocksOf.get(payload.block) ?? capBlocks ?? payload.block + 1,
            wins: tokens.filter((t) => t === "win").length,
            losses: tokens.filter((t) => t === "loss").length,
          },
        });
        break;
      }
      case "ComparisonArmStopped": {
        const claimed = later.find((e) => e.payload.type === "ComparisonClaimed");
        drafts.push({
          kind: "verdict",
          start: seq,
          end: claimed?.seq ?? seq,
          agent: registered.agent,
          department: registered.department,
          card: {
            kind: "verdict",
            verdict: VERDICT_OF_DECISION[payload.decision],
            wins: payload.wins,
            losses: payload.losses,
            tasks: payload.tasks,
          },
        });
        break;
      }
      case "SealedMeasurementStarted": {
        const ended = later.find(
          (e) => e.payload.type === "SealedMeasurementEnded" && e.payload.agent === payload.agent,
        );
        drafts.push({
          kind: "under_seal",
          start: seq,
          end: ended?.seq ?? log.at(-1)?.seq ?? seq,
          agent: payload.agent,
          department: payload.departments[0] ?? registered.department,
          card: {
            kind: "under_seal",
            departments: payload.departments.map((d) => names.departments.get(d) ?? d),
          },
        });
        break;
      }
      case "GateDecided":
        decidedGate.seen = true;
        break;
      case "PersonRequested": {
        if (!DECIDING.has(payload.reason)) break;
        if (registered.agent !== null && payload.agent && payload.agent !== registered.agent) {
          break;
        }
        const answered = later.find((e) => namesRequest(e.payload, seq));
        drafts.push({
          kind: "at_your_door",
          start: seq,
          end: answered?.seq ?? log.at(-1)?.seq ?? seq,
          agent: agentOf(payload.agent),
          department: payload.department ?? registered.department,
          layer: payload.layer ? (LAYER_OF_ID[payload.layer] ?? payload.layer) : null,
          card: {
            kind: "at_your_door",
            request: seq,
            reason: payload.reason,
            subject: { kind: payload.subject.kind, id: payload.subject.id },
          },
        });
        break;
      }
      case "ArtefactPromoted":
      case "PromotionDeclined": {
        if (!decidedGate.seen || payload.request === null || payload.request === undefined) break;
        drafts.push({
          kind: "decision",
          start: seq,
          end: seq,
          agent: payload.agent,
          department: registered.department,
          card: {
            kind: "decision",
            adopted: payload.type === "ArtefactPromoted",
            by: PERSON_OF_ACTOR[envelope.actor.kind] ?? "a {person}",
          },
        });
        break;
      }
      default:
        break;
    }
  }
  return finish(drafts, log, names, vocabulary);
};

function finish(
  drafts: readonly Draft[],
  log: readonly Envelope[],
  names: Names,
  vocabulary: Vocabulary,
): Beat[] {
  const order = (kind: BeatKind) => BEAT_ORDER.indexOf(kind);
  const sorted = [...drafts].sort((a, b) => a.start - b.start || order(a.kind) - order(b.kind));
  const last = log.at(-1)?.seq ?? 0;
  let loop = 1;
  let closed = false;
  return sorted.map((draft, index) => {
    if ((draft.kind === "studied" || draft.kind === "change_written") && closed) {
      loop += 1;
      closed = false;
    }
    if (draft.kind === "verdict" || draft.kind === "decision") closed = true;
    const next = sorted.slice(index + 1).find((d) => d.start > draft.start);
    const end = draft.end ?? (next === undefined ? last : Math.max(draft.start, next.start - 1));
    const agent = draft.agent;
    const name = agent === null ? vocabulary.agent : (names.agents.get(agent) ?? agent);
    return {
      kind: draft.kind,
      start: draft.start,
      end,
      loop,
      agent,
      department: draft.department,
      card: draft.card,
      words: cardWords(draft.card, vocabulary, name, draft.layer ?? null),
    };
  });
}

// --- The tenth beat: what changed for people (§3, B145.21) -----------------------------------

/** The beats with "What changed for people" after the last, when the stage is given two maps'
 * changed rows; the beats unchanged otherwise. Not an event: it starts and ends where the last
 * beat ends. */
export function withWhatChanged(
  beats: readonly Beat[],
  rows: readonly ChangedRow[] | null,
  vocabulary: Vocabulary,
): readonly Beat[] {
  if (rows === null) return beats;
  const last = beats.at(-1);
  const card: BeatCard = { kind: "what_changed", rows };
  return [
    ...beats,
    {
      kind: "what_changed",
      start: last?.end ?? 0,
      end: last?.end ?? 0,
      loop: last?.loop ?? 1,
      agent: last?.agent ?? null,
      department: last?.department ?? null,
      card,
      words: cardWords(card, vocabulary, vocabulary.agent),
    },
  ];
}
