// Design note 146 §2 and §5 (B146.4, B146.15, B146.16): cases and the board, from the event
// log. A case is one piece of work on its way through a process; the board is the last cases
// handed, or, once a trial has started, the old way and the new way over the same cases. Pure.
import type { Envelope } from "../domain/types";
import { foldNow, openRequests } from "../floor/agent-now";
import { type CaseOutcome, OUTCOME, type OutcomeMark } from "../floor/contract";
import { unverifiedEpisodes } from "../stage/beats";
import type { MapEnvironment, MapProcess } from "./environment";

export type StepStatus = "queued" | "working" | "done";

export interface CaseStep {
  /** Its step in the case's process; none when the case belongs to no process. */
  readonly index: number | null;
  readonly department: string;
  readonly agent: string | null;
  readonly episode: string | null;
  readonly status: StepStatus;
  /** Set once the step is done: verified by a grade, or not verified (B146.4). */
  readonly outcome: CaseOutcome | null;
  /** Whether the step passed the case on, as its record says; none until it is done. */
  readonly handedOff: boolean | null;
}

export interface MapCase {
  readonly id: string;
  /** The case's key in its run as the workbench's projections name it (design note 150 §1):
   * `<journey id>#<seq of its JourneyStarted>` for a journey, else the case's own id. */
  readonly key: string;
  /** The process it goes through, by id; none when the environment has none for it. */
  readonly process: string | null;
  readonly steps: readonly CaseStep[];
  readonly finished: boolean;
  /** A finished case's outcome; "handed to a person" while a person is asked about it. */
  readonly outcome: CaseOutcome | null;
  /** Where the case is now. */
  readonly at: {
    readonly department: string | null;
    readonly agent: string | null;
    readonly person: string | null;
  };
  /** The open request to a person about it, by its sequence number. */
  readonly request: number | null;
  /** The sequence number of its latest event. */
  readonly moved: number;
  /** A case played for a trial: the old way and the new way get it in the lab. */
  readonly trial: boolean;
}

interface Building {
  id: string;
  key?: string;
  process: MapProcess | null;
  steps: (CaseStep & { task: string })[];
  request: number | null;
  moved: number;
  trial: boolean;
  /** A journey's own outcome, once the log says it ended. */
  verdict?: CaseOutcome | null;
}

/** A journey under way: its case, its planned visits, and which of them are queued. */
interface Journey {
  readonly found: Building;
  readonly visits: readonly { readonly company: string; readonly task: string }[];
  readonly queued: Set<number>;
}

/** A process's case as its record names it: `<process>:<number>/<step>`, the step counted over
 * the process's agent steps. */
export const STEP_OF_PROCESS = /^(.+):([^:/]+)\/(\d+)$/;

function agentSteps(process: MapProcess): number[] {
  return process.steps.flatMap((step, index) => (step.person ? [] : [index]));
}

function gradeOutcome(grade: string): CaseOutcome {
  if (grade === "pass") return "verified_right";
  if (grade === "ungradable") return "not_verified";
  return "verified_wrong";
}

export function casesOf(log: readonly Envelope[], environment: MapEnvironment): readonly MapCase[] {
  const cases = new Map<string, Building>();
  const byTask = new Map<string, Building>();
  const grades = new Map<string, CaseOutcome>();
  let blockOpen = false;
  // A journey under way (note 127): a customer's agent visiting departments in turn. Its
  // visits are one case; the customer's own agent's episode, the journey played, is no step.
  const journeys = new Map<string, Journey>();
  const ownTasks = new Set<string>();

  /** The visit of an open journey a queued task is, if any: the first one planned at that
   * department with that task and not yet queued. */
  const visitOf = (task: string, department: string): Building | null => {
    for (const journey of journeys.values()) {
      const at = journey.visits.findIndex(
        (v, index) => v.company === department && v.task === task && !journey.queued.has(index),
      );
      if (at === -1) continue;
      journey.queued.add(at);
      const found = journey.found;
      found.steps.push({
        task,
        // A journey's process has one step per visit, in the journey's order.
        index: found.process && at < found.process.steps.length ? at : null,
        department,
        agent: null,
        episode: null,
        status: "queued",
        outcome: null,
        handedOff: null,
      });
      return found;
    }
    return null;
  };

  const place = (task: string, department: string): { found: Building; index: number | null } => {
    const match = STEP_OF_PROCESS.exec(task);
    const declared = match ? environment.processes.find((p) => p.id === match[1]) : undefined;
    if (match && declared) {
      const id = `${declared.id}:${match[2]}`;
      const found = cases.get(id) ?? {
        id,
        process: declared,
        steps: [],
        request: null,
        moved: 0,
        trial: false,
      };
      cases.set(id, found);
      return { found, index: agentSteps(declared)[Number(match[3])] ?? null };
    }
    // A task of no declared process: a case of its own, in its department's own work.
    const own =
      environment.processes.find(
        (p) => p.steps.length === 1 && p.steps[0]?.department === department,
      ) ?? null;
    const found = cases.get(task) ?? {
      id: task,
      process: own,
      steps: [],
      request: null,
      moved: 0,
      trial: false,
    };
    cases.set(task, found);
    return { found, index: own ? 0 : null };
  };

  const stepOf = (task: string, department: string, seq: number) => {
    const known = byTask.get(task);
    const { found, index } = known ? { found: known, index: null } : place(task, department);
    byTask.set(task, found);
    let step = found.steps.find((s) => s.task === task);
    if (!step) {
      step = {
        task,
        index,
        department,
        agent: null,
        episode: null,
        status: "queued",
        outcome: null,
        handedOff: null,
      };
      found.steps.push(step);
    }
    found.moved = seq;
    return { found, step };
  };
  const update = (found: Building, task: string, change: Partial<CaseStep>) => {
    found.steps = found.steps.map((s) => (s.task === task ? { ...s, ...change } : s));
  };

  for (const { seq, payload } of log) {
    switch (payload.type) {
      case "ComparisonBlockStarted":
        blockOpen = true;
        break;
      case "ComparisonBlockPlayed":
        blockOpen = false;
        break;
      case "JourneyStarted": {
        const found: Building = {
          id: `${payload.journey}:${seq}`,
          key: `${payload.journey}#${seq}`,
          process: environment.processes.find((p) => p.id === payload.template) ?? null,
          steps: [],
          request: null,
          moved: seq,
          trial: blockOpen,
          verdict: null,
        };
        cases.set(found.id, found);
        journeys.set(payload.journey, {
          found,
          visits: payload.steps.map((step) => ({
            company: typeof step.company === "string" ? step.company : "",
            task: typeof step.task === "string" ? step.task : "",
          })),
          queued: new Set(),
        });
        ownTasks.add(payload.journey);
        break;
      }
      case "JourneyCompleted": {
        const journey = journeys.get(payload.journey);
        if (!journey) break;
        journey.found.verdict = gradeOutcome(payload.outcome);
        journey.found.moved = seq;
        journeys.delete(payload.journey);
        break;
      }
      case "TaskQueued": {
        const task = payload.case ?? payload.task_id;
        if (ownTasks.has(task)) break;
        const visit = visitOf(task, payload.department);
        if (visit) {
          byTask.set(task, visit);
          visit.moved = seq;
          break;
        }
        const { found } = stepOf(task, payload.department, seq);
        if (blockOpen) found.trial = true;
        break;
      }
      case "EpisodeStarted": {
        const task = payload.case ?? payload.task_id;
        if (ownTasks.has(task)) break;
        const { found } = stepOf(task, payload.department, seq);
        if (blockOpen) found.trial = true;
        update(found, task, {
          status: "working",
          agent: payload.agent,
          episode: payload.episode_id ?? null,
        });
        break;
      }
      case "EpisodeGraded":
        grades.set(payload.episode_id, gradeOutcome(payload.outcome));
        break;
      case "EpisodeCompleted": {
        const task = payload.case ?? payload.task_id;
        if (ownTasks.has(task)) break;
        const { found } = stepOf(task, payload.department, seq);
        update(found, task, {
          status: "done",
          agent: payload.agent,
          episode: payload.episode_id ?? null,
          handedOff: payload.handed_off ?? null,
        });
        break;
      }
      case "CaseHandedOff": {
        const found = byTask.get(payload.case ?? payload.task_id);
        if (found) found.moved = seq;
        break;
      }
      case "PersonRequested": {
        if (payload.subject.kind !== "case") break;
        const found = byTask.get(payload.subject.id) ?? cases.get(payload.subject.id);
        if (!found) break;
        found.request = seq;
        found.moved = seq;
        break;
      }
      default:
        break;
    }
  }

  const open = new Set(openRequests(foldNow(log)).map((r) => r.seq));
  const person = environment.people[0]?.id ?? null;
  return [...cases.values()].map((built): MapCase => {
    const steps: CaseStep[] = built.steps.map(({ task: _task, ...step }) => ({
      ...step,
      // A step that is done and was never graded is not verified, whatever it reported.
      outcome:
        step.status === "done"
          ? ((step.episode ? grades.get(step.episode) : undefined) ?? "not_verified")
          : null,
    }));
    const last = steps.at(-1);
    const request = built.request !== null && open.has(built.request) ? built.request : null;
    const lastOfProcess = built.process ? agentSteps(built.process).at(-1) : undefined;
    const ended =
      last?.status === "done" &&
      (built.process === null ||
        last.index === null ||
        last.index === lastOfProcess ||
        last.handedOff === false);
    // A journey is finished when the log says so, with the journey's own outcome: a pass only
    // when every visit passed.
    const verdict = built.verdict ?? null;
    const finished = request === null && (ended === true || verdict !== null);
    return {
      id: built.id,
      key: built.key ?? built.id,
      process: built.process?.id ?? null,
      steps,
      finished,
      outcome:
        request !== null
          ? "handed_to_person"
          : finished
            ? (verdict ?? last?.outcome ?? null)
            : null,
      at:
        request !== null
          ? { department: null, agent: null, person }
          : {
              department: last?.department ?? null,
              agent: last && last.status !== "queued" ? last.agent : null,
              person: null,
            },
      request,
      moved: built.moved,
      trial: built.trial,
    };
  });
}

// --- The case in focus (note 146 §3) ---------------------------------------------------------

/** What a click picked: a case, an agent or a zone. */
export interface Pick {
  readonly case?: string;
  readonly agent?: string;
  readonly zone?: string;
}

function latest(cases: readonly MapCase[]): MapCase | null {
  return cases.reduce<MapCase | null>(
    (best, c) => (best && best.moved >= c.moved ? best : c),
    null,
  );
}

/** The case in focus: the picked one, else the one that last moved. A case played for a trial
 * is in focus only when nothing else is. */
export function focusOf(cases: readonly MapCase[], pick: Pick | null): MapCase | null {
  const own = cases.filter((c) => !c.trial);
  const pool = own.length > 0 ? own : cases;
  const picked =
    pick?.case !== undefined
      ? (cases.find((c) => c.id === pick.case) ?? null)
      : pick?.agent !== undefined
        ? latest(pool.filter((c) => c.steps.some((s) => s.agent === pick.agent)))
        : pick?.zone !== undefined
          ? latest(
              pool.filter(
                (c) =>
                  (c.at.person !== null && pick.zone === `person:${c.at.person}`) ||
                  c.steps.some((s) => pick.zone === `department:${s.department}`),
              ),
            )
          : null;
  return picked ?? latest(pool);
}

// --- The board (note 146 §5) -----------------------------------------------------------------

export interface BoardCell {
  readonly id: string;
  /** The case's key for the workbench (`MapCase.key`); none for a comparison's task, which is
   * no case of the run's own list. */
  readonly key: string | null;
  readonly outcome: CaseOutcome;
  /** Shape and word, never colour alone. */
  readonly mark: OutcomeMark;
  readonly word: string;
}

export interface TrialRow {
  readonly cells: readonly BoardCell[];
  /** How many of its cases were verified right. */
  readonly right: number;
}

export type Board =
  | {
      readonly kind: "cases";
      /** The last cases handled, newest last. */
      readonly cells: readonly BoardCell[];
      /** How many cases the board holds. */
      readonly size: number;
      readonly counts: {
        readonly right: number;
        readonly wrong: number;
        readonly notVerified: number;
      };
    }
  | {
      readonly kind: "trial";
      /** The old way and the new way over the same cases, in the order they were decided. */
      readonly old: TrialRow;
      readonly fresh: TrialRow;
      readonly decided: number;
      /** How many cases the trial may take: its blocks times the cases of a block. */
      readonly size: number;
      readonly blocks: number;
      readonly perBlock: number;
    };

export const BOARD_SIZE = 20;

function cell(id: string, outcome: CaseOutcome, key: string | null = null): BoardCell {
  return { id, key, outcome, mark: OUTCOME[outcome].mark, word: OUTCOME[outcome].word };
}

function row(cells: readonly BoardCell[]): TrialRow {
  return { cells, right: cells.filter((c) => c.outcome === "verified_right").length };
}

export function boardOf(log: readonly Envelope[], environment: MapEnvironment): Board {
  let started = false;
  let blocks = 0;
  let perBlock = 0;
  let old: BoardCell[] = [];
  let fresh: BoardCell[] = [];
  const unverified = unverifiedEpisodes(log);
  const verdict = (episode: string, passed: boolean): CaseOutcome =>
    unverified.has(episode) ? "not_verified" : passed ? "verified_right" : "verified_wrong";
  for (const { payload } of log) {
    if (payload.type === "ComparisonRegistered") {
      // A new comparison: its rows start empty.
      started = false;
      old = [];
      fresh = [];
    } else if (payload.type === "ComparisonBlockStarted") {
      started = true;
      blocks = payload.blocks;
      perBlock = payload.tasks;
    } else if (payload.type === "ComparisonBlockPlayed") {
      started = true;
      for (const pair of payload.pairs) {
        old.push(cell(pair.task_id, verdict(pair.condition_episode, pair.condition_passed)));
        fresh.push(cell(pair.task_id, verdict(pair.candidate_episode, pair.candidate_passed)));
      }
    }
  }
  if (started) {
    return {
      kind: "trial",
      old: row(old),
      fresh: row(fresh),
      decided: old.length,
      size: Math.max(blocks * perBlock, old.length),
      blocks,
      perBlock,
    };
  }
  const handled = casesOf(log, environment)
    .filter((c) => !c.trial && c.outcome !== null && (c.finished || c.request !== null))
    .sort((a, b) => a.moved - b.moved)
    .slice(-BOARD_SIZE);
  const cells = handled.map((c) => cell(c.id, c.outcome as CaseOutcome, c.key));
  const count = (outcome: CaseOutcome) => cells.filter((c) => c.outcome === outcome).length;
  return {
    kind: "cases",
    cells,
    size: BOARD_SIZE,
    counts: {
      right: count("verified_right"),
      wrong: count("verified_wrong"),
      notVerified: count("not_verified"),
    },
  };
}
