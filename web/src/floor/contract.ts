// Design note 145, step 0: the contract the note's four tracks share. Types and constant
// tables only; the logic lives with its track (`floor/agent-now.ts`, `stage/beats.ts`,
// `stage/timing.ts`, `habitat_core.verification`). Everything here is general: no name of an
// example environment may appear in it (B145.36).
import type { Envelope } from "../domain/types";

// --- One state per agent (§2a) --------------------------------------------------------------

/** The seven states in priority order: an agent is in the first that holds (B145.8). */
export const AGENT_NOW_ORDER = [
  "at_your_door",
  "sealed",
  "on_trial",
  "studied",
  "working",
  "set_aside",
  "free",
] as const;
export type AgentNowState = (typeof AGENT_NOW_ORDER)[number];

/** The five learning places, the same in every deployment (§2f). */
export const LEARNING_PLACES = [
  "library",
  "workshop",
  "sealed_room",
  "your_desk",
  "break_room",
] as const;
export type LearningPlace = (typeof LEARNING_PLACES)[number];

/** A learning loop as one clockwise lap of the floor (§2e): desk, library, workshop, sealed
 * room, your door, desk. The break room is off the lap. */
export const LAP: readonly (LearningPlace | "desk")[] = [
  "desk",
  "library",
  "workshop",
  "sealed_room",
  "your_desk",
  "desk",
];

/** A layout's facility kinds (`habitat_core.town.FacilityKind`); the last two are new in
 * note 145 and absent from layouts recorded before it (B145.14). */
export type PlaceFacility = "meeting" | "review_desk" | "coffee" | "library" | "sealed_room";

/** Which facility of a layout each learning place is (§2b): the meeting room is the workshop
 * and the coffee corner the break room, by sign and art. */
export const FACILITY_OF: Readonly<Record<LearningPlace, PlaceFacility>> = {
  library: "library",
  workshop: "meeting",
  sealed_room: "sealed_room",
  your_desk: "review_desk",
  break_room: "coffee",
};

/** Where each state stands (§2a's table). `at_your_door` is outside the review desk, `free`
 * its own desk, dimmed. A layout without the place seats the agent at its desk, with its
 * words unchanged (B145.14). */
export const PLACE_OF_STATE: Readonly<Record<AgentNowState, LearningPlace | "desk">> = {
  at_your_door: "your_desk",
  sealed: "sealed_room",
  on_trial: "workshop",
  studied: "library",
  working: "desk",
  set_aside: "break_room",
  free: "desk",
};

/** The word beside each state's colour, for rails and legends; the full sentence is
 * `AgentNow.words`. */
export const STATE_WORDS: Readonly<Record<AgentNowState, string>> = {
  at_your_door: "Waiting for you",
  sealed: "Being graded under seal",
  on_trial: "On trial",
  studied: "Being studied",
  working: "Working",
  set_aside: "Set aside",
  free: "At its desk",
};

export interface AgentNow {
  readonly agent: string;
  /** The department it serves; none for an agent the log never places. */
  readonly department: string | null;
  readonly state: AgentNowState;
  readonly place: LearningPlace | "desk";
  /** The one sentence every view shows for the agent (B145.11), after the vocabulary. */
  readonly words: string;
  /** B145.9: whether it has a case in progress, whatever its state, for the rail's work. */
  readonly working: boolean;
  // What the words are made from; each present only in the states that use it.
  /** `at_your_door`: what waits, in words, and the request's sequence number. */
  readonly what?: string;
  readonly request?: number;
  /** `on_trial`, `studied`: the candidate's id (none before one is written) and its layer. */
  readonly candidate?: string | null;
  readonly layer?: LayerName;
  /** `on_trial`: the block as shown, from 1, of how many the cap allows. */
  readonly block?: number;
  readonly blocks?: number;
  /** `set_aside`: why, in the record's words. */
  readonly reason?: string;
}

/** Track B, `floor/agent-now.ts`. Pure: the same applied prefix of a log gives the same map,
 * exactly one entry per agent of the run (B145.8, B145.15). */
export type AgentNowOf = (
  log: readonly Envelope[],
  vocabulary: Vocabulary,
) => ReadonlyMap<string, AgentNow>;

/** Track B, `floor/agent-now.ts`. The floor's one sentence (§2c), at most `STAGE.captionWords`
 * words on the stage; `focus` limits it to one department and says so (B145.45). */
export type FloorSentenceOf = (
  log: readonly Envelope[],
  now: ReadonlyMap<string, AgentNow>,
  vocabulary: Vocabulary,
  focus?: Focus,
) => string;

// --- Layers (§2f) ---------------------------------------------------------------------------

export const LAYERS = ["model", "context", "harness", "environment"] as const;
export type LayerName = (typeof LAYERS)[number];

/** A spec's or an event's layer id as the page reads it: `prompt` reads context. */
export const LAYER_OF_ID: Readonly<Record<string, LayerName>> = {
  model: "model",
  prompt: "context",
  context: "context",
  harness: "harness",
  environment: "environment",
};

// --- Vocabulary (§2f, "Names come from data") -----------------------------------------------

/** The nouns a caption, card, rail or sign may use. A deployment may rename the case, the
 * source, the person and the department's level name; the agent, the system and the change
 * keep theirs. Templates name them in braces: "{agent} resolves 41% of {cases}". */
export interface Vocabulary {
  readonly case: string;
  readonly cases: string;
  readonly source: string;
  readonly person: string;
  readonly department: string;
  readonly agent: string;
  readonly system: string;
  readonly change: string;
}

/** What an environment declares (`vocabulary: {case: order, source: customer}`): any of the
 * nouns it may rename. A plural it does not give is the singular with an "s". */
export type DeclaredVocabulary = Partial<
  Pick<Vocabulary, "case" | "cases" | "source" | "person" | "department">
>;

export const DEFAULT_VOCABULARY: Vocabulary = {
  case: "case",
  cases: "cases",
  source: "source",
  person: "person",
  department: "department",
  agent: "agent",
  system: "system",
  change: "change",
};

/** The vocabulary in effect: the declared words over the defaults (B145.33). */
export function vocabularyOf(declared: DeclaredVocabulary | null | undefined): Vocabulary {
  const given = declared ?? {};
  const single = given.case ?? DEFAULT_VOCABULARY.case;
  return {
    ...DEFAULT_VOCABULARY,
    ...given,
    case: single,
    cases: given.cases ?? (given.case === undefined ? DEFAULT_VOCABULARY.cases : `${single}s`),
  };
}

/** A template with its braces filled: a vocabulary noun, else a value; an unknown name stays
 * as written, so a missing value shows. */
export function words(
  template: string,
  vocabulary: Vocabulary,
  values: Readonly<Record<string, string | number>> = {},
): string {
  const nouns: Readonly<Record<string, string>> = { ...vocabulary };
  return template.replace(/\{(\w+)\}/g, (whole, name: string) => {
    const found = values[name] ?? nouns[name];
    return found === undefined ? whole : String(found);
  });
}

// --- A case's outcome (§2f) -----------------------------------------------------------------

export const CASE_OUTCOMES = [
  "verified_right",
  "verified_wrong",
  "not_verified",
  "handed_to_person",
] as const;
export type CaseOutcome = (typeof CASE_OUTCOMES)[number];
export type OutcomeMark = "tick" | "cross" | "hollow_circle" | "moving_file";

/** Each outcome's shape and word, never colour alone. "Not verified" is its own outcome: it
 * is never counted as right, and the scoreboard's counts exclude it (B145.35). */
export const OUTCOME: Readonly<
  Record<CaseOutcome, { readonly mark: OutcomeMark; readonly word: string }>
> = {
  verified_right: { mark: "tick", word: "verified right" },
  verified_wrong: { mark: "cross", word: "verified wrong" },
  not_verified: { mark: "hollow_circle", word: "not verified" },
  handed_to_person: { mark: "moving_file", word: "handed to a person" },
};

// --- Departments and their functions (§2f) --------------------------------------------------

/** The fixed set of twelve, as of 17 Nov 2026 (design note 146 §1): a department that declares
 * none, or one outside the set, shows no prop (B146.22). The function sets the prop and nothing
 * else. */
export const BUSINESS_FUNCTIONS = [
  "sales",
  "marketing",
  "customer_service",
  "finance",
  "operations",
  "manufacturing",
  "logistics_procurement",
  "management",
  "it",
  "legal_compliance",
  "research_engineering",
  "software_development",
] as const;
export type BusinessFunction = (typeof BUSINESS_FUNCTIONS)[number];

export const FUNCTION_WORDS: Readonly<Record<BusinessFunction, string>> = {
  sales: "sales",
  marketing: "marketing",
  customer_service: "customer service",
  finance: "finance",
  operations: "operations",
  manufacturing: "manufacturing",
  logistics_procurement: "logistics and procurement",
  management: "management",
  it: "IT",
  legal_compliance: "legal and compliance",
  research_engineering: "research and engineering",
  software_development: "software development",
};

/** Up to this many agents every one is drawn; beyond it, the department being learned is
 * drawn in full and every other as its room, sign and counts (B145.37). */
export const DRAW_EVERY_AGENT_UP_TO = 12;

/** The focus on one department, and on a team inside it, as an address (B145.44, B145.48):
 * `?department=<id>` and `&team=<id>`. */
export const FOCUS_DEPARTMENT_PARAM = "department";
export const FOCUS_TEAM_PARAM = "team";
export interface Focus {
  readonly department: string | null;
  readonly team: string | null;
}
export const WHOLE_FLOOR: Focus = { department: null, team: null };

// --- Decisions and the verification map (§3) ------------------------------------------------

export const DECISION_KINDS = [
  "read",
  "reversible_write",
  "irreversible_write",
  "hand_over",
  "final_reply",
] as const;
export type DecisionKind = (typeof DECISION_KINDS)[number];

export const DECISION_WORDS: Readonly<Record<DecisionKind, string>> = {
  read: "a read",
  reversible_write: "a reversible write",
  irreversible_write: "an irreversible write",
  hand_over: "a hand-over",
  final_reply: "a final reply",
};

/** The tiers, cheapest first (§3a). */
export const VERIFICATION_TIERS = ["none", "programmatic", "judge", "person"] as const;
export type VerificationTier = (typeof VERIFICATION_TIERS)[number];
export type CheckTier = Exclude<VerificationTier, "none">;
export type Recommendation = VerificationTier | "person_not_enough_evidence";

export const TIER_WORDS: Readonly<Record<VerificationTier, string>> = {
  none: "nothing",
  programmatic: "a programmatic check",
  judge: "a judge",
  person: "a person",
};

export const RECOMMENDATION_WORDS: Readonly<Record<Recommendation, string>> = {
  ...TIER_WORDS,
  person_not_enough_evidence: "a person, not enough evidence",
};

/** Of a row's failures, what one tier flagged. A tier the record does not hold has
 * `measured: false` and no counts: it reads "not measured", never zero. */
export interface TierShare {
  readonly tier: CheckTier;
  readonly measured: boolean;
  readonly flagged?: number | null;
  readonly failures?: number | null;
  /** The upper bound of the failures it missed, as a share of the row's decisions. */
  readonly missed_upper?: number | null;
  /** Track C's request (16 Nov 2026): failures the record cannot attribute to this tier. */
  readonly unattributed?: number | null;
}

/** One department and decision: a tool (with the title its environment gives it), a
 * hand-over or a final reply. Mirrors `habitat_core.verification_types.VerificationRow`. */
export interface VerificationRow {
  readonly department: string;
  readonly kind: DecisionKind;
  readonly tool?: string | null;
  readonly title?: string | null;
  readonly risk: string;
  readonly tolerance: number;
  readonly decisions: number;
  readonly failures: number;
  readonly failure_upper?: number | null;
  readonly tiers: readonly TierShare[];
  readonly recommendation: Recommendation;
  /** Track C's request (16 Nov 2026): decisions the grader found missing, and failures it could
   * not place at a decision. */
  readonly missing?: number | null;
  readonly unlocated?: number | null;
}

/** `<run>/verification-map.json` (`habitat_core.verification_types.VerificationMap`). */
export interface VerificationMap {
  readonly version: 0;
  readonly run: string;
  readonly experiment?: string | null;
  readonly confidence: number;
  readonly episodes: number;
  readonly policy_digest: string;
  readonly episodes_digest: string;
  readonly synthetic?: boolean;
  readonly rows: readonly VerificationRow[];
}

/** A row whose recommendation differs between two maps of one experiment (B145.21, and the
 * stage's last beat). */
export interface ChangedRow {
  readonly department: string;
  readonly kind: DecisionKind;
  readonly tool: string | null;
  readonly title: string | null;
  readonly before: Recommendation;
  readonly after: Recommendation;
}

// --- The stage: beats and their timing (§2e) ------------------------------------------------

/** The ten beats in the order a run tells them. */
export const BEAT_ORDER = [
  "baseline",
  "studied",
  "change_written",
  "on_trial",
  "tally",
  "verdict",
  "under_seal",
  "at_your_door",
  "decision",
  "what_changed",
] as const;
export type BeatKind = (typeof BEAT_ORDER)[number];

/** How a comparison's arm ended, as the stage says it. A run that ended "No better" or "Not
 * settled" plays to that verdict with the weight of a graduation (B145.26). */
export type Verdict = "graduated" | "futility" | "cap";
export const VERDICT_WORDS: Readonly<Record<Verdict, string>> = {
  graduated: "Graduated",
  futility: "No better",
  cap: "Not settled",
};
/** The log's `ComparisonArmStopped.decision` as a verdict. */
export const VERDICT_OF_DECISION: Readonly<
  Record<"graduated" | "futile" | "inconclusive", Verdict>
> = {
  graduated: "graduated",
  futile: "futility",
  inconclusive: "cap",
};

/** A beat's card as data, never prose: the stage renders it through the vocabulary, and the
 * evidence a paused beat opens (B145.31) is found from its ids. */
export type BeatCard =
  | { readonly kind: "baseline"; readonly resolved: number; readonly of: number }
  | {
      readonly kind: "studied";
      /** One failed case: its episode, and up to three lines of it from the record. */
      readonly episode: string | null;
      readonly lines: readonly string[];
    }
  | {
      readonly kind: "change_written";
      readonly layer: LayerName;
      /** The candidate's artefact id; none when the layer froze nothing. */
      readonly candidate: string | null;
      readonly summary: string;
      readonly before: string | null;
      readonly after: string | null;
    }
  | {
      readonly kind: "on_trial";
      readonly block: number;
      readonly blocks: number;
      /** The same case on both benches: the old and the new version's episodes. */
      readonly oldEpisode: string | null;
      readonly newEpisode: string | null;
    }
  | {
      /** No card is shown for a tally; its counts feed the scoreboard (B145.25). */
      readonly kind: "tally";
      readonly block: number;
      readonly blocks: number;
      readonly wins: number;
      readonly losses: number;
    }
  | {
      readonly kind: "verdict";
      readonly verdict: Verdict;
      readonly wins: number;
      readonly losses: number;
      readonly tasks: number;
    }
  | { readonly kind: "under_seal"; readonly departments: readonly string[] }
  | {
      readonly kind: "at_your_door";
      readonly request: number;
      readonly reason: string;
      readonly subject: { readonly kind: string; readonly id: string };
    }
  | { readonly kind: "decision"; readonly adopted: boolean; readonly by: string }
  | { readonly kind: "what_changed"; readonly rows: readonly ChangedRow[] };

export interface Beat {
  readonly kind: BeatKind;
  /** The sequence number of the event the beat starts at, and of the last event it covers;
   * the stretch up to the next beat's start plays fast (B145.22). */
  readonly start: number;
  readonly end: number;
  /** The learning loop it belongs to, from 1: the stage's lap counter. */
  readonly loop: number;
  readonly agent: string | null;
  readonly department: string | null;
  readonly card: BeatCard;
  /** The card's text after the vocabulary; empty for a tally. */
  readonly words: string;
}

/** Track D, `stage/beats.ts`. Pure: the same log gives the same beats in the same order; a
 * run without a sealed measurement or a request to a person has no such beat (B145.22). */
export type BeatsFrom = (log: readonly Envelope[], vocabulary: Vocabulary) => readonly Beat[];

/** When one beat plays in a timed replay: the fast stretch before it, then its hold. */
export interface BeatSlot {
  /** The beat's index in the list timed. */
  readonly beat: number;
  /** Seconds of compressed replay between the previous beat's hold and this one. */
  readonly fast: number;
  /** The second its hold starts at, and how long it holds. */
  readonly at: number;
  readonly hold: number;
}

/** A timed replay, or a refusal naming the shortest length its beats fit (B145.23). */
export type BeatTiming =
  | { readonly ok: true; readonly total: number; readonly slots: readonly BeatSlot[] }
  | { readonly ok: false; readonly shortest: number };

/** Track D, `stage/timing.ts`. Pure. */
export type TimeBeats = (beats: readonly Beat[], targetSeconds: number) => BeatTiming;

/** The stage's fixed measures (§2e: pacing and legibility). */
export const STAGE = {
  defaultSeconds: 90,
  minSeconds: 30,
  maxSeconds: 300,
  /** A replay's total is within this many seconds of its target. */
  toleranceSeconds: 2,
  /** A beat holds at least this long, and a second per this many words of its card. */
  minHoldSeconds: 4,
  wordsPerSecond: 3,
  captionWords: 14,
  width: 1920,
  height: 1080,
  minTextPx: 28,
  minContrast: 7,
  labelSeconds: 5,
} as const;
