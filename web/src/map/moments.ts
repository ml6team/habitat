// Design note 146 §6 (B146.5, B146.19): a replay's key moments. `beatsFrom(log)` stays the
// source of the cuts; here each gets a plain name, one sentence of at most 14 words, and the
// zone it happens in. A replay stops where the sentence changes and runs fast between. Pure:
// the clock is passed in, never read.
import type { Envelope } from "../domain/types";
import { article } from "../floor/agent-now";
import { type Beat, type BeatSlot, STAGE, type Vocabulary } from "../floor/contract";
import { beatsFrom } from "../stage/beats";
import { eventsThrough, positionAt, timeBeats } from "../stage/timing";
import type { MapEnvironment } from "./environment";
import { personName } from "./route";

export type MomentKind =
  | "baseline"
  | "fails"
  | "change"
  | "trial"
  | "verdict"
  | "decides"
  | "changed";

/** A key moment: a chip in the row under the sentence. */
export interface Moment {
  readonly kind: MomentKind;
  readonly name: string;
  /** The learning loop it belongs to, from 1. */
  readonly loop: number;
  /** The sequence number of the event it starts at. */
  readonly start: number;
}

/** Where a replay stops: an event at which the sentence changes. A moment has one stop or more
 * (the verdict, then the grading under seal; the ask, then the answer). */
export interface Stop {
  /** Its moment, as an index into the story's moments. */
  readonly moment: number;
  readonly start: number;
  readonly sentence: string;
  /** The zone it happens in: where the camera goes. */
  readonly zone: string | null;
}

export interface Story {
  readonly moments: readonly Moment[];
  readonly stops: readonly Stop[];
}

const MOMENT_OF: Readonly<Record<Beat["kind"], MomentKind | null>> = {
  baseline: "baseline",
  studied: "fails",
  change_written: "change",
  on_trial: "trial",
  tally: null,
  verdict: "verdict",
  under_seal: "verdict",
  at_your_door: "decides",
  decision: "decides",
  what_changed: "changed",
};

function capital(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function storyOf(
  log: readonly Envelope[],
  environment: MapEnvironment,
  vocabulary: Vocabulary,
  names: ReadonlyMap<string, string>,
): Story {
  const first = environment.people[0];
  const person = first ? personName(environment, first.id) : `The ${vocabulary.person}`;
  // Inside a sentence "The controller" reads "the controller".
  const asked = person.charAt(0).toLowerCase() + person.slice(1);
  const desk = first ? `person:${first.id}` : null;
  const name = (agent: string | null) =>
    agent ? (names.get(agent) ?? capital(agent)) : "The agent";
  const own = (beat: Beat) => (beat.department ? `department:${beat.department}` : null);

  const NAMES: Readonly<Record<MomentKind, string>> = {
    baseline: "The baseline",
    fails: `${capital(article(vocabulary.case))} fails`,
    change: `${capital(article(vocabulary.change))} is written`,
    trial: "Active lab",
    verdict: "The verdict",
    decides: `${person} decides`,
    changed: "What changed",
  };

  const say = (beat: Beat): { sentence: string; zone: string | null } | null => {
    const who = name(beat.agent);
    const card = beat.card;
    switch (card.kind) {
      case "baseline":
        return {
          sentence:
            card.of > 0
              ? `${who} gets ${card.resolved} of ${card.of} ${vocabulary.cases} right.`
              : `${who} starts on its ${vocabulary.cases}.`,
          zone: own(beat),
        };
      case "studied":
        return {
          sentence: `${who} got ${article(vocabulary.case)} wrong. The lab studies why.`,
          zone: "lab",
        };
      case "change_written":
        return {
          sentence: `${capital(article(vocabulary.change))} is written for ${who} from its failed ${vocabulary.cases}.`,
          zone: "lab",
        };
      case "on_trial":
        return {
          sentence: `Active lab: ${who}'s old and new way get the same fresh ${vocabulary.cases}.`,
          zone: "lab",
        };
      case "tally":
        return null;
      case "verdict":
        return {
          sentence:
            card.verdict === "graduated"
              ? "The verdict: the new way is better."
              : card.verdict === "futility"
                ? "The verdict: no better. The old way stays."
                : `The verdict: not settled. The trial ran out of ${vocabulary.cases}.`,
          zone: "lab",
        };
      case "under_seal":
        return { sentence: `${who} is graded where no learner can look.`, zone: "lab" };
      case "at_your_door":
        return { sentence: `${who} waits for ${asked}.`, zone: desk };
      case "decision":
        return {
          sentence: `${person} ${card.adopted ? "adopted" : "refused"} the new way.`,
          zone: desk,
        };
      case "what_changed":
        return {
          sentence:
            card.rows.length > 0
              ? `What changed: ${card.rows.length} ${card.rows.length === 1 ? "kind" : "kinds"} of decision now need a lighter check.`
              : "What changed: people check the same decisions as before.",
          zone: own(beat),
        };
    }
  };

  const moments: Moment[] = [];
  const stops: Stop[] = [];
  let trialOf = 0;
  for (const beat of beatsFrom(log, vocabulary)) {
    const kind = MOMENT_OF[beat.kind];
    const said = say(beat);
    if (kind === null || said === null) continue;
    // A trial is one moment however many blocks it plays: the blocks between play fast.
    if (kind === "trial") {
      if (trialOf === beat.loop) continue;
      trialOf = beat.loop;
    }
    const last = moments.at(-1);
    if (!last || last.kind !== kind || last.loop !== beat.loop) {
      moments.push({ kind, name: NAMES[kind], loop: beat.loop, start: beat.start });
    }
    stops.push({ moment: moments.length - 1, start: beat.start, ...said });
  }
  return { moments, stops };
}

/** A story timed to a length in seconds: when each stop holds and for how long. */
export interface TimedStory {
  readonly total: number;
  readonly slots: readonly BeatSlot[];
}

/** A stop as the stage's timing reads a beat: it holds on its event for as long as its sentence
 * takes to read (at least 4 seconds, a second per 3 words: B146.19). */
function asBeats(story: Story): Beat[] {
  return story.stops.map(
    (stop): Beat => ({
      kind: "tally",
      start: stop.start,
      end: stop.start,
      loop: 1,
      agent: null,
      department: null,
      card: { kind: "tally", block: 0, blocks: 0, wins: 0, losses: 0 },
      words: stop.sentence,
    }),
  );
}

/** The story at a length; a length too short for its holds is lengthened to the shortest that
 * fits, never cut. */
export function timedStory(story: Story, seconds: number): TimedStory {
  const beats = asBeats(story);
  const wanted = Math.min(Math.max(seconds, STAGE.minSeconds), STAGE.maxSeconds);
  const timed = timeBeats(beats, wanted);
  if (timed.ok) return { total: timed.total, slots: timed.slots };
  const longer = timeBeats(beats, timed.shortest);
  return longer.ok ? { total: longer.total, slots: longer.slots } : { total: 0, slots: [] };
}

/** The second at which a timed replay has first applied `count` of the log's events: when the
 * event that makes it `count` happens on the replay's clock. Found by halving, since the
 * number applied never falls as the clock runs. */
export function secondOfEvents(
  log: readonly Envelope[],
  story: Story,
  timed: TimedStory,
  count: number,
): number {
  if (count <= 0 || positionOf(log, story, timed, 0).applied >= count) return 0;
  let low = 0;
  let high = timed.total;
  for (let i = 0; i < 40 && high - low > 1e-4; i++) {
    const mid = (low + high) / 2;
    if (positionOf(log, story, timed, mid).applied >= count) high = mid;
    else low = mid;
  }
  return high;
}

export interface Position {
  /** The stop lit: the last one reached; -1 before the first. */
  readonly stop: number;
  readonly holding: boolean;
  /** How many of the log's events are applied. */
  readonly applied: number;
  /** The replay has played to its end: the whole log is applied. */
  readonly ended: boolean;
}

/** Where a timed replay stands at second `t`. A stop's hold shows the log through the stop's
 * own event, the last stop's too; after the last hold the whole log is shown. The same log,
 * length and second give the same position (B146.19, B146.20). */
export function positionOf(
  log: readonly Envelope[],
  story: Story,
  timed: TimedStory,
  t: number,
): Position {
  if (story.stops.length === 0) {
    return { stop: -1, holding: false, applied: log.length, ended: true };
  }
  const at = positionAt(
    log,
    asBeats(story),
    { ok: true, total: timed.total, slots: timed.slots },
    t,
  );
  const last = story.stops.length - 1;
  // Until the last hold is over, nothing after the last stop's own event is shown.
  const through = eventsThrough(log, story.stops[last]?.start ?? 0);
  const ended = at.beat === last && !at.holding;
  return {
    stop: at.beat,
    holding: at.holding,
    applied: ended ? at.applied : Math.min(at.applied, through),
    ended,
  };
}
