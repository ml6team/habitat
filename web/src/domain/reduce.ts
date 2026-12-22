// The run state as a fold over envelopes. Mirrors habitat_core.state.apply exactly, so the
// browser and Python agree on every prefix of a log (design notes 001 and 008, B008.5).

import { workspaceName } from "./names";
import type {
  AgentView,
  DepartmentRef,
  DepartmentView,
  Envelope,
  Payload,
  RunState,
} from "./types";

const GENESIS_HASH = "0".repeat(64);

export interface ReplayError {
  readonly seq: number;
  readonly message: string;
}

export interface Replay {
  readonly state: RunState;
  readonly error: ReplayError | null;
  readonly applied: number;
  /** How each room presents itself, in organisation order, from `RunStarted` (note 030). */
  readonly departments: readonly DepartmentRef[];
  /** The day's walking speed, from `DayStarted`, so walks take the time they stand for. */
  readonly walkTilesPerMinute: number;
  /** The department of each agent's open episode, from `EpisodeStarted` to `EpisodeCompleted`:
   * where an agent the log never placed is working (note 035, amendment of 21 Oct 2026). */
  readonly workingIn: Readonly<Record<string, string>>;
}

export const DEFAULT_WALK_TILES_PER_MINUTE = 8;

export function genesis(): RunState {
  return {
    run: null,
    layout: null,
    clock: 0,
    agents: [],
    departments: [],
    artefacts: 0,
    constitution_version: 0,
    last_seq: -1,
    head: GENESIS_HASH,
    day: null,
    handoffs: 0,
  };
}

export function initialReplay(): Replay {
  return {
    state: genesis(),
    error: null,
    applied: 0,
    departments: [],
    walkTilesPerMinute: DEFAULT_WALK_TILES_PER_MINUTE,
    workingIn: {},
  };
}

function workingAfter(
  workingIn: Readonly<Record<string, string>>,
  payload: Envelope["payload"],
): Readonly<Record<string, string>> {
  if (payload.type === "EpisodeStarted") {
    return { ...workingIn, [payload.agent]: payload.department };
  }
  if (payload.type === "EpisodeCompleted" && payload.agent in workingIn) {
    const { [payload.agent]: _, ...rest } = workingIn;
    return rest;
  }
  return workingIn;
}

const byId = <T extends { id: string }>(a: T, b: T): number =>
  a.id < b.id ? -1 : a.id > b.id ? 1 : 0;

function updateAgent(
  state: RunState,
  id: string,
  change: (agent: AgentView) => AgentView,
): RunState {
  return {
    ...state,
    agents: state.agents.map((agent) => (agent.id === id ? change(agent) : agent)),
  };
}

function updateDepartment(
  state: RunState,
  id: string,
  change: (department: DepartmentView) => DepartmentView,
): RunState {
  return {
    ...state,
    departments: state.departments.map((department) =>
      department.id === id ? change(department) : department,
    ),
  };
}

function applyPayload(state: RunState, payload: Payload): RunState {
  switch (payload.type) {
    case "RunStarted":
      return {
        ...state,
        run: {
          run_id: payload.run_id,
          workspace: workspaceName(payload.workspace),
          profile: payload.profile,
          seed: payload.seed,
        },
        layout: payload.layout,
        agents: payload.agents
          .map((agent) => ({
            id: agent.id,
            name: agent.name,
            badges: agent.badges,
            tile: null,
            department: null,
            status: "idle" as const,
            path: [],
            task_id: null,
            home: null,
            case: null,
            visit: null,
          }))
          .sort(byId),
        departments: payload.departments
          .map((d) => ({
            id: d.id,
            name: d.name,
            domain: d.domain,
            open: 0,
            completed: 0,
            verified: 0,
            visitors: 0,
          }))
          .sort(byId),
      };
    case "ClockAdvanced":
      return { ...state, clock: payload.minute };
    case "DayStarted": {
      const homes = new Map(payload.agents.map((bundle) => [bundle.agent, bundle.home]));
      return {
        ...state,
        layout: payload.layout,
        day: {
          day: payload.day,
          minute: payload.minute,
          opens: payload.opens,
          closes: payload.closes,
          regime: payload.regime,
          executor: payload.executor,
          ended: false,
        },
        agents: state.agents.map((agent) => {
          const home = homes.get(agent.id);
          return home === undefined ? agent : { ...agent, home };
        }),
      };
    }
    case "DayEnded": {
      const day = state.day;
      return { ...state, day: day ? { ...day, ended: true } : null };
    }
    case "TaskQueued": {
      const visitor = payload.visit ? 1 : 0;
      return updateDepartment(state, payload.department, (d) => ({
        ...d,
        open: d.open + 1,
        visitors: d.visitors + visitor,
      }));
    }
    case "TaskWithdrawn": {
      const visitor = payload.visit ? 1 : 0;
      return updateDepartment(state, payload.department, (d) => ({
        ...d,
        open: d.open - 1,
        visitors: d.visitors - visitor,
      }));
    }
    case "CaseHandedOff":
      return { ...state, handoffs: state.handoffs + 1 };
    case "AgentPlaced":
      return updateAgent(state, payload.agent, (a) => ({
        ...a,
        tile: payload.tile,
        department: payload.department,
        status: "idle",
        path: [],
      }));
    case "AgentMoved":
      return updateAgent(state, payload.agent, (a) => ({
        ...a,
        tile: payload.path[payload.path.length - 1] ?? a.tile,
        department: payload.department,
        status: "walking",
        path: payload.path,
      }));
    case "EpisodeStarted": {
      const working = updateAgent(state, payload.agent, (a) => ({
        ...a,
        status: "working",
        task_id: payload.task_id,
        path: [],
        case: payload.case ?? null,
        visit: payload.visit ?? null,
      }));
      if (!payload.visit) return working;
      return updateDepartment(working, payload.department, (d) => ({
        ...d,
        visitors: d.visitors - 1,
      }));
    }
    case "EpisodeCompleted":
      return updateDepartment(
        updateAgent(state, payload.agent, (a) => ({
          ...a,
          status: "idle",
          task_id: null,
          case: null,
          visit: null,
        })),
        payload.department,
        (d) => ({
          ...d,
          open: d.open - 1,
          completed: d.completed + 1,
          verified: d.verified + (payload.passed ? 1 : 0),
        }),
      );
    case "EpisodeAborted":
      // Design note 138 §2: an aborted episode closes without a verdict.
      return updateDepartment(
        updateAgent(state, payload.agent, (a) => ({
          ...a,
          status: "idle",
          task_id: null,
          case: null,
          visit: null,
        })),
        payload.department,
        (d) => ({ ...d, open: d.open - 1 }),
      );
    case "EpisodeGraded":
      // The verdict lives in the episode projection (note 016); the run state is unchanged.
      return state;
    case "CustomerSurveyed":
    case "EpisodeRecounted":
      // The customer's survey and a backfill's counts are the episode's, read beside its
      // verdict (note 175); the run state is unchanged.
      return state;
    case "ArtefactRegistered":
      return { ...state, artefacts: state.artefacts + 1 };
    case "ConstitutionChanged":
      return { ...state, constitution_version: state.constitution_version + 1 };
    case "CandidateProposed":
    case "CandidateEvaluated":
    case "GateDecided":
    case "ArtefactPromoted":
    case "PromotionDeclined":
    case "RolledBack":
    case "ExperimentStarted":
    case "SealedMeasured":
    case "EnvironmentProposed":
    case "EnvironmentScored":
    case "EnvironmentSearched":
    case "EnvironmentAdopted":
    case "VerifierTouchAttempted":
    case "InputRecorded":
      // The registry and the environment layer are their own projections (notes 020, 024
      // and 029); the town's state is unchanged.
      return state;
    case "PlanMade":
    case "MemoryRecorded":
      // Plans and memories are the floor projection's (note 033); the run state is unchanged.
      return state;
    case "TriageDecided":
    case "AdapterTrained":
      // Owned model training's events (notes 045 to 047), in old logs only since note 121 removed
      // it and its model view; the town is unchanged.
      return state;
    case "PluginProposed":
    case "PluginTested":
    case "PluginRungs":
    case "PluginApproved":
      // Plugins are the harness view's plugins panel's projection (note 053).
      return state;
    case "AdapterProposed":
    case "AdapterApproved":
    case "AdapterRefused":
    case "AdapterRetired":
      // Adapter versions are the decisions page's projection (note 163 §8), in the run
      // `intake`; the town is unchanged.
      return state;
    case "MetaEvaluated":
      // Probe rounds are the recursion view's projection (note 050); the town is unchanged.
      return state;
    case "PersonRequested":
    case "EpisodeReviewed":
    case "RequestAcknowledged":
    case "RequestWithdrawn":
    case "EvaluationScored":
      // Requests to people, their answers and judges' scores are the scorecard's (note 060).
      return state;
    case "LabPlanned":
    case "LabStepped":
    case "LabStopped":
    case "LabMeasured":
    case "LabInterrupted":
    case "LabStepStarted":
    case "PhaseDiagnosed":
    case "LoopPlanned":
    case "AttemptProposed":
    case "ScreenRan":
    case "PhaseFinished":
    case "ScenariosRan":
    case "AgentsRanked":
    case "AgentLoopFinished":
    case "ModelsShortlisted":
    case "ChainStopped":
    case "ChainResumed":
    case "LoopContinued":
    case "CheckStarted":
    case "CheckPlayed":
    case "MemoryUpdated":
    case "BaselineKept":
    case "PlaysRecorded":
    case "VisitsReplayed":
    case "SurveyRecorded":
    case "ObservationRecorded":
    case "ConfirmationRegistered":
    case "ConfirmationRead":
    case "MechanismRegistered":
    case "MechanismPlayed":
    case "MechanismPriced":
    case "MechanismRead":
    case "CandidatesRanked":
    case "ClassNamed":
    case "PinnedSetRecorded":
    case "PartitionsAssigned":
    case "DiagnosisRecorded":
    case "MoveMade":
    case "ExperimentRunStarted":
    case "ExperimentRunEnded":
    case "ReviewRecorded":
    case "StrategyRevised":
    case "PlanRecorded":
    case "ChangeSetRecorded":
    case "ResultRecorded":
    case "MemoryWritten":
    case "ReferenceRecorded":
    case "LoopChecked":
    case "ModelTried":
      // A layer experiment's plan, steps, stops, measurement and interruptions for a person
      // are its scorecard's (notes 098 and 102), as are a phased loop's (notes 138, 141).
      return state;
    case "BaselineVersionAdopted":
    case "ConditionItemRecorded":
    case "ConditionFingerprinted":
    case "ConditionDerived":
    case "ConditionFlagged":
    case "ConditionWaived":
    case "SentinelRecorded":
    case "BlockLooked":
      // Baseline versions and their conditions live in the workspace's baselines log (note 119).
      return state;
    case "ComparisonRegistered":
    case "CandidateFrozen":
    case "ComparisonLayerStarted":
    case "ComparisonBlockStarted":
    case "ComparisonBlockPlayed":
    case "ComparisonArmStopped":
    case "ComparisonClaimed":
    case "HandOverRecorded":
    case "FrontierBatchPlayed":
    case "FrontierArmDropped":
    case "FrontierChosen":
      // A comparison's and a model frontier's records are their reports' (notes 105 and 106).
      return state;
    case "JourneyStarted":
    case "JourneyCompleted":
      // A journey's visits are ordinary episodes, which carry its id and play on the floor as
      // any episode does (note 127); the journey's own record leaves the floor unchanged.
      return state;
    case "ArmTuned":
    case "ConfigurationFrontierRegistered":
    case "ConfigurationBlockPlayed":
    case "ConfigurationStopped":
    case "ConfigurationFrontierClaimed":
    case "EvaluationEnded":
      // The configuration frontier's records are its report's (note 123).
      return state;
    case "PanelAnswered":
    case "PanelSplit":
      // A persona panel's answers are the requests' records, not the floor's (note 122 §3).
      return state;
    case "SealedMeasurementStarted":
    case "SealedMeasurementEnded":
      // A sealed measurement in progress is the live projection's (note 128 §4).
      return state;
    case "ProcessChanged":
      // A change to a process's steps is the map's to show (note 146, B146.18).
      return state;
  }
}

// Every event type the contract document holds, as a record so TypeScript refuses to compile
// when the API gains a type the reducer lacks (design note 057, B057.2). Unknown types still
// stop the replay (B008.2, B057.1).
export const KNOWN_TYPES: Readonly<Record<PayloadTypeName, true>> = {
  RunStarted: true,
  ClockAdvanced: true,
  TaskQueued: true,
  AgentPlaced: true,
  AgentMoved: true,
  EpisodeStarted: true,
  EpisodeCompleted: true,
  EpisodeGraded: true,
  CustomerSurveyed: true,
  EpisodeRecounted: true,
  ArtefactRegistered: true,
  ConstitutionChanged: true,
  CandidateProposed: true,
  CandidateEvaluated: true,
  GateDecided: true,
  ArtefactPromoted: true,
  PromotionDeclined: true,
  RolledBack: true,
  ExperimentStarted: true,
  SealedMeasured: true,
  EnvironmentProposed: true,
  EnvironmentScored: true,
  EnvironmentSearched: true,
  EnvironmentAdopted: true,
  VerifierTouchAttempted: true,
  InputRecorded: true,
  DayStarted: true,
  DayEnded: true,
  TaskWithdrawn: true,
  CaseHandedOff: true,
  PlanMade: true,
  MemoryRecorded: true,
  TriageDecided: true,
  AdapterTrained: true,
  PluginProposed: true,
  PluginTested: true,
  PluginRungs: true,
  PluginApproved: true,
  AdapterProposed: true,
  AdapterApproved: true,
  AdapterRefused: true,
  AdapterRetired: true,
  MetaEvaluated: true,
  PersonRequested: true,
  EpisodeReviewed: true,
  RequestAcknowledged: true,
  RequestWithdrawn: true,
  EvaluationScored: true,
  LabPlanned: true,
  LabStepped: true,
  LabStopped: true,
  LabMeasured: true,
  LabInterrupted: true,
  LabStepStarted: true,
  PhaseDiagnosed: true,
  LoopPlanned: true,
  AttemptProposed: true,
  ScreenRan: true,
  PhaseFinished: true,
  ScenariosRan: true,
  AgentsRanked: true,
  AgentLoopFinished: true,
  ModelsShortlisted: true,
  ChainStopped: true,
  ChainResumed: true,
  LoopContinued: true,
  CheckStarted: true,
  CheckPlayed: true,
  MemoryUpdated: true,
  BaselineKept: true,
  PlaysRecorded: true,
  VisitsReplayed: true,
  SurveyRecorded: true,
  ObservationRecorded: true,
  ConfirmationRegistered: true,
  ConfirmationRead: true,
  MechanismRegistered: true,
  MechanismPlayed: true,
  MechanismPriced: true,
  MechanismRead: true,
  CandidatesRanked: true,
  ClassNamed: true,
  PinnedSetRecorded: true,
  PartitionsAssigned: true,
  DiagnosisRecorded: true,
  MoveMade: true,
  ExperimentRunStarted: true,
  ExperimentRunEnded: true,
  ReviewRecorded: true,
  StrategyRevised: true,
  PlanRecorded: true,
  ChangeSetRecorded: true,
  ResultRecorded: true,
  MemoryWritten: true,
  ReferenceRecorded: true,
  LoopChecked: true,
  ModelTried: true,
  ProcessChanged: true,
  EpisodeAborted: true,
  BaselineVersionAdopted: true,
  ConditionItemRecorded: true,
  ConditionFingerprinted: true,
  ConditionDerived: true,
  ConditionFlagged: true,
  ConditionWaived: true,
  SentinelRecorded: true,
  BlockLooked: true,
  ComparisonRegistered: true,
  JourneyStarted: true,
  JourneyCompleted: true,
  CandidateFrozen: true,
  ComparisonLayerStarted: true,
  ComparisonBlockStarted: true,
  ComparisonBlockPlayed: true,
  ComparisonArmStopped: true,
  ComparisonClaimed: true,
  HandOverRecorded: true,
  FrontierBatchPlayed: true,
  FrontierArmDropped: true,
  FrontierChosen: true,
  ArmTuned: true,
  ConfigurationFrontierRegistered: true,
  ConfigurationBlockPlayed: true,
  ConfigurationStopped: true,
  ConfigurationFrontierClaimed: true,
  EvaluationEnded: true,
  PanelAnswered: true,
  PanelSplit: true,
  SealedMeasurementStarted: true,
  SealedMeasurementEnded: true,
};
const KNOWN: ReadonlySet<string> = new Set(Object.keys(KNOWN_TYPES));
type PayloadTypeName = Payload["type"];

function isEnvelope(
  value: unknown,
): value is { seq: number; hash: string; payload: { type: unknown } } {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  const payload = candidate.payload as Record<string, unknown> | undefined;
  return (
    typeof candidate.seq === "number" &&
    typeof candidate.hash === "string" &&
    typeof payload === "object" &&
    payload !== null &&
    "type" in payload
  );
}

/** One step of the replay. After an error the replay stops advancing (B008.2). */
export function reduce(replay: Replay, envelope: Envelope): Replay {
  if (replay.error !== null) return replay;
  const value: unknown = envelope;
  if (!isEnvelope(value)) {
    return {
      ...replay,
      error: {
        seq: replay.state.last_seq + 1,
        message: "received a message that is not an envelope",
      },
    };
  }
  if (!KNOWN.has(String(value.payload.type))) {
    return {
      ...replay,
      error: { seq: value.seq, message: `unknown event type ${String(value.payload.type)}` },
    };
  }
  const state = applyPayload(replay.state, envelope.payload);
  const payload = envelope.payload;
  return {
    state: { ...state, last_seq: envelope.seq, head: envelope.hash },
    error: null,
    applied: replay.applied + 1,
    departments: payload.type === "RunStarted" ? payload.departments : replay.departments,
    walkTilesPerMinute:
      payload.type === "DayStarted" ? payload.walk_tiles_per_minute : replay.walkTilesPerMinute,
    workingIn: workingAfter(replay.workingIn, payload),
  };
}

export function fold(envelopes: readonly Envelope[]): Replay {
  return envelopes.reduce(reduce, initialReplay());
}
