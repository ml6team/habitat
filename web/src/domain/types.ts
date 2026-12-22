// Domain types, all generated from the control API's OpenAPI document (src/api/schema.ts).
import type { components } from "../api/schema";

type Schemas = components["schemas"];

export type Envelope = Schemas["Envelope"];
export type Payload = Envelope["payload"];
export type PayloadType = Payload["type"];
export type RunState = Schemas["RunState"];
export type AgentView = Schemas["AgentView"];
export type DepartmentView = Schemas["DepartmentView"];
export type Tile = Schemas["Tile"];
export type TownLayout = Schemas["TownLayout"];
export type Room = Schemas["Room"];

// Graded episodes and their archives (design notes 016 and 018).
export type EpisodeRow = Schemas["EpisodeRow"];
export type EpisodesPage = Schemas["EpisodesPage"];
export type EpisodeArchive = Schemas["EpisodeArchive"];
export type EpisodeRecord = Schemas["EpisodeRecord"];
export type GradeReport = Schemas["GradeReport"];
export type CallLogEntry = Schemas["CallLogEntry"];
export type StateChange = Schemas["StateChange"];
export type Check = Schemas["Check"];
export type TamperAlarm = Schemas["TamperAlarm"];
export type Turn = EpisodeRecord["transcript"][number];
export type Side = Schemas["ToolCall"]["side"];
export type Outcome = GradeReport["outcome"];

// The registry projection and artefact content (design notes 020, 021 and 024).
export type Registry = Schemas["Registry"];
export type ArtefactNode = Schemas["ArtefactNode"];
export type CandidateRow = Schemas["CandidateRow"];
export type CandidateStatus = CandidateRow["status"];
export type EvaluationRow = Schemas["EvaluationRow"];
export type DecisionRow = Schemas["DecisionRow"];
export type HistoryRow = Schemas["HistoryRow"];
export type ActiveRow = Schemas["ActiveRow"];
export type MeasurementRow = Schemas["MeasurementRow"];
export type ExperimentInfo = Schemas["ExperimentInfo"];
export type PairedSummary = Schemas["PairedSummary"];
export type ArmSummary = Schemas["ArmSummary"];
export type SealedEvidence = Schemas["SealedEvidence"];
export type DepartmentSummary = Schemas["DepartmentSummary"];
export type Reason = Schemas["Reason"];
export type TaskScore = Schemas["TaskScore"];
// Design note 136 §5: served with its parents in the run that registered it; older callers and
// fixtures name none.
export type StoredArtefact = Omit<Schemas["ServedArtefact"], "parents"> & {
  readonly parents?: readonly string[];
};
export type Actor = Schemas["Actor"];
export type Layer = CandidateRow["layer"];
export type GateOutcome = DecisionRow["outcome"];

// Registry events: replayed by the town's reducer without changing the run state.
export type CandidateProposed = Schemas["CandidateProposed"];
export type CandidateEvaluated = Schemas["CandidateEvaluated"];
export type GateDecided = Schemas["GateDecided"];
export type ArtefactPromoted = Schemas["ArtefactPromoted"];
export type PromotionDeclined = Schemas["PromotionDeclined"];
export type RolledBack = Schemas["RolledBack"];
export type ExperimentStarted = Schemas["ExperimentStarted"];
export type SealedMeasured = Schemas["SealedMeasured"];

// Plugins (design notes 051 to 053).
export type PluginRegistry = Schemas["PluginRegistry"];
export type PluginRow = Schemas["PluginRow"];
export type PluginTestRow = Schemas["PluginTestRow"];
export type ApprovalRow = Schemas["ApprovalRow"];

// The environment layer (design notes 026 to 029).
export type EnvironmentsView = Schemas["EnvironmentsView"];
export type VariantRow = Schemas["VariantRow"];
export type VariantStatus = VariantRow["status"];
export type RoundRow = Schemas["RoundRow"];
export type AdoptionRow = Schemas["AdoptionRow"];
export type TouchRow = Schemas["TouchRow"];
export type Touch = Schemas["Touch"];

// The office floor (design notes 030 to 035).
export type DayView = Schemas["DayView"];
export type Facility = Schemas["Facility"];
export type AgentBundle = Schemas["AgentBundle"];
export type PlanBlock = Schemas["PlanBlock"];
export type Memory = Schemas["Memory"];
export type UsageTotals = Schemas["UsageTotals"];
export type FloorView = Schemas["FloorView"];
export type AgentFloor = Schemas["AgentFloor"];
export type DepartmentFloor = Schemas["DepartmentFloor"];
export type CaseRow = Schemas["CaseRow"];
export type OutcomeRow = Schemas["OutcomeRow"];
export type HandoffRow = Schemas["HandoffRow"];
export type EventRow = Schemas["EventRow"];
export type PlanRow = Schemas["PlanRow"];
export type DepartmentRef = Schemas["DepartmentRef"];
export type RunMeta = Schemas["RunMeta"];
export type RunInfo = Schemas["RunInfo"];
export type LiveInfo = Schemas["LiveInfo"];
export type EventsPage = Schemas["EventsPage"];

// The live floor's visit API (design note 034).
export type CustomerBrief = Schemas["CustomerBrief"];
export type VisitCard = Schemas["VisitCard"];
export type VisitCards = Schemas["VisitCards"];
export type VisitOpened = Schemas["VisitOpened"];
export type VisitStatus = Schemas["VisitStatus"];
export type VisitTurns = Schemas["VisitTurns"];
export type EpisodeTurns = Schemas["EpisodeTurns"];
export type ModelsView = Schemas["ModelsView"];
export type RouteView = Schemas["RouteView"];

export type PayloadOf<T extends PayloadType> = Extract<Payload, { type: T }>;

// Owned model training's events (notes 045 to 047): note 121 removed it; old logs keep them.
export type TriageDecided = Schemas["TriageDecided"];
export type AdapterTrained = Schemas["AdapterTrained"];
// Plugins (note 053).
export type PluginProposed = Schemas["PluginProposed"];
export type PluginTested = Schemas["PluginTested"];
export type PluginApproved = Schemas["PluginApproved"];

// Phase 9: observability, the Overview and Timeline, the races, the calibration (notes 039,
// 055, 056 and 058).
export type TrajectoryRow = Schemas["TrajectoryRow"];
export type TrajectoriesPage = Schemas["TrajectoriesPage"];
export type TelemetryInfo = Schemas["TelemetryInfo"];
export type LangfuseLink = Schemas["LangfuseLink"];
export type Usage = Schemas["Usage"];
export type EpisodeSummary = Schemas["EpisodeSummary"];
export type OverviewView = Schemas["OverviewView"];
export type AgentOverview = Schemas["AgentOverview"];
export type Ring = Schemas["Ring"];
export type SealedNow = Schemas["SealedNow"];
export type Activity = Schemas["Activity"];
export type TimelineView = Schemas["TimelineView"];
export type Lane = Schemas["Lane"];
export type Segment = Schemas["Segment"];
export type Mark = Schemas["Mark"];
export type DayTick = Schemas["DayTick"];
export type FrontierView = Schemas["FrontierView"];
export type FrontierFrame = Schemas["FrontierFrame"];
export type FrontierPoint = Schemas["FrontierPoint"];
export type FrontierAgent = Schemas["FrontierAgent"];
export type LayerRaceView = Schemas["LayerRaceView"];
export type LayerRow = Schemas["LayerRow"];
export type CalibrationReport = Schemas["CalibrationReport"];
export type CalibrationRow = Schemas["CalibrationRow"];
// Design note 098: the layer experiment's scorecard.
export type LabView = Schemas["LabView"];
export type LabReport = Schemas["LabReport"];
export type Rate = Schemas["Rate"];

// A person answers a waiting decision (design note 054).
export type WaitingDecisions = Schemas["WaitingDecisions"];
export type PendingDecision = Schemas["Pending"];
export type DecisionAnswered = Schemas["DecisionAnswered"];
// The improver layer and the meta level (design notes 048 to 050).
export type RecursionView = Schemas["RecursionView"];
export type ConfigRow = Schemas["ConfigRow"];
export type ProducedRow = Schemas["ProducedRow"];
export type TrackRecord = Schemas["TrackRecord"];
export type MetaRoundRow = Schemas["MetaRoundRow"];
export type ProbeRow = Schemas["ProbeRow"];
export type MetaEvidence = Schemas["MetaEvidence"];
export type SeedPair = Schemas["SeedPair"];
export type MetaEvaluated = Schemas["MetaEvaluated"];

// The scorecard and people in the loop (design notes 059 to 063).
export type ScorecardView = Schemas["ScorecardView"];
export type Scorecard = Schemas["Scorecard"];
export type ContextMeasure = Schemas["ContextMeasure"];
export type PeopleSplit = Schemas["PeopleSplit"];
export type Judged = Schemas["Judged"];
export type TokenMeasures = Schemas["TokenMeasures"];
export type SecondsMeasures = Schemas["SecondsMeasures"];
export type RouteLoop = Schemas["RouteLoop"];
export type LayerShare = Schemas["LayerShare"];
export type RequestRow = Schemas["RequestRow"];
export type RequestsView = Schemas["RequestsView"];
export type RequestAnswer = Schemas["RequestAnswer"];
export type ReviewRequest = Schemas["ReviewRequest"];
export type Answered = Schemas["Answered"];
export type PersonRequested = Schemas["PersonRequested"];
export type EpisodeReviewed = Schemas["EpisodeReviewed"];
// Design note 055, amendment of 21 Oct 2026: the Overview's run and baseline cards.
export type RunsView = Schemas["RunsView"];
export type RunCard = Schemas["RunCard"];
export type UnitActivity = Schemas["UnitActivity"];
export type RunArm = Schemas["RunArm"];
export type LayerDecision = Schemas["LayerDecision"];
export type BaselinesView = Schemas["BaselinesView"];
export type BaselineCard = Schemas["BaselineCard"];
export type ConditionCard = Schemas["ConditionCard"];
export type DriftEstimate = Schemas["DriftEstimate"];
// Design note 126: the workspace's environments, units working together.
export type OrganisationView = Schemas["OrganisationView"];
export type EnvironmentDecl = Schemas["EnvironmentDecl"];
