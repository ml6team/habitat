"""A synthetic world for experiments over the environment's processes (design note 143).

Every number it reports is synthetic and its runs say so. Each scenario's journey is laid out
over the commerce demo's stores; a visit passes with the chance its responsible agent's
pieces give it on the logit scale. An intervention carries an effect at the agent's own
failures and a side effect at its other visits, so a test or a page fixture can make a loop
adopt, adopt nothing, or break a journey that passed (and have the break withdraw it). The
screen's answers follow the same effects, one hash draw per ask.
"""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from habitat_core.change_screen import START_ASKS
from habitat_core.classes import HARNESS_KINDS, KIND_WORDS, base_task
from habitat_core.dataset import ClassCounts, Diagnosis, Lever, QueryRefused, Symptom, record_of
from habitat_core.domain import Message, ToolCall, ToolResult, Turn
from habitat_core.draws import uniform
from habitat_core.episodes import Usage
from habitat_core.events import AgentLoopFinished, ChainStopped, Log, MemoryUpdated, ScenariosRan
from habitat_core.harness_asks import (
    AgentUse,
    LabAnswer,
    PlanAnswer,
    ReviewAnswer,
    TrackAnswer,
)
from habitat_core.harness_contract import contract_digest, contract_problem
from habitat_core.harness_loop import (
    LEVER_LAYER,
    ClassTasks,
    Counted,
    LoopState,
    TaskCases,
    fixed_next,
    short,
)
from habitat_core.harness_records import ChangeLines, ImprovementPlan, MemoryEntry, PlannedChange
from habitat_core.lab_types import (
    ActionClass,
    AgentPieces,
    Analysis,
    ChangeSurface,
    DiagnosedCluster,
    JourneyRecord,
    LabConfig,
    LabLayer,
    LayoutJourney,
    LayoutVisit,
    LocatedTurn,
    OptionSettings,
    PanelRun,
    PointAnswers,
    ScreenPoint,
    SpendTotal,
    TurnKind,
    VisitFailure,
    VisitRecord,
    VisitTarget,
)
from habitat_core.learning import ClassChoice, ModelChoice, PlanResult
from habitat_core.scenarios import (
    MAX_CANARIES,
    STORE_WORDS,
    layout_coverage,
    point_key,
    turns_before,
)
from habitat_core.screen import answers_at
from pydantic import JsonValue

from habitat_control.shell.lab import (
    AttemptAsk,
    Attempted,
    Diagnosed,
    LoopAsk,
    Plan,
    ScreenAsk,
    Screened,
    VariantFound,
)
from habitat_control.shell.lab_harness import (
    ChangeAsk,
    ChooseAsk,
    ClassAsk,
    DiagnoseAnswer,
    DiagnoseAsk,
    Implemented,
    Indexed,
    RememberAsk,
    Remembered,
    ReviewQuery,
    TrackQuery,
)
from habitat_control.shell.lab_scenarios import (
    ProcessesPlayed,
    RecordedMeasurements,
    StartRecord,
    earlier_stop,
    latest_memory,
    measurements_of,
    plays_of,
    reference_of,
    source_record,
)

SYNTHETIC = "synthetic"
# The layout: each scenario's visits as (store, task, the seats that take part, the seat a
# failure is located at, its kind).
Visit = tuple[str, str, tuple[str, ...], str, TurnKind]
LAYOUTS: Mapping[str, Mapping[str, tuple[Visit, ...]]] = {
    "scenarios": {
        "shopping_trip": (
            ("retail", "22", ("gus", "jun"), "jun", "missing_write"),
            ("airline", "20", ("dev",), "dev", "wrong_write"),
        ),
        "cancelled_trip": (
            ("airline", "42", ("dev",), "dev", "wrong_write"),
            ("retail", "16", ("gus", "lena"), "lena", "misroute"),
            ("banking_knowledge", "task_038", ("fatima",), "fatima", "tool_error"),
        ),
        "travel_abroad": (
            ("airline", "15", ("dev",), "dev", "wrong_write"),
            ("telecom", "mobile", ("kai",), "kai", "communication"),
        ),
    },
    "evaluation": {
        "shopping_trip": (
            ("retail", "78", ("gus", "jun"), "jun", "missing_write"),
            ("airline", "14", ("dev",), "dev", "wrong_write"),
        ),
        "cancelled_trip": (
            ("airline", "39", ("dev",), "dev", "wrong_write"),
            ("retail", "91", ("gus", "lena"), "lena", "missing_write"),
            ("banking_knowledge", "task_053", ("fatima",), "fatima", "tool_error"),
        ),
        "travel_abroad": (
            ("airline", "33", ("dev",), "dev", "wrong_write"),
            ("telecom", "mobile-hard", ("kai",), "kai", "communication"),
        ),
    },
}
PROCESSES: Mapping[str, tuple[str, ...]] = {
    "22": ("inform", "modify_user_address", "modify_order_address"),
    "16": ("inform", "cancel_order", "return_items"),
    "78": ("inform", "cancel_order", "modify_order_items"),
    "91": ("inform", "return_items", "exchange_items"),
}
HOLDINGS: Mapping[str, tuple[str, ...]] = {
    "gus": ("inform", "cancel_order"),
    "jun": ("modify_order_items", "modify_order_address", "modify_order_payment",
            "modify_user_address"),
    "lena": ("return_items", "exchange_items"),
    "dev": ("inform", "book_flight", "cancel_reservation", "change_flights"),
    "kai": ("inform", "fix_mobile_data", "fix_mms"),
    "fatima": ("inform", "credit_card_dispute", "replace_credit_card"),
}  # fmt: skip
STORES: Mapping[str, str] = {
    "gus": "retail", "jun": "retail", "lena": "retail", "dev": "airline", "kai": "telecom",
    "fatima": "banking_knowledge",
}  # fmt: skip


def sigmoid(logit: float) -> float:
    return 1 / (1 + math.exp(-logit))


def piece_id(kind: str, effect: float, side: float, key: str) -> str:
    """A synthetic piece's id carries its effect at its agent's failures and its side effect
    at the agent's other visits, so a resumed run rebuilds every configuration."""
    return f"synthetic:{kind}:{effect:.4f}:{side:.4f}:{key}"


def effects(artefact: str | None) -> tuple[float, float]:
    if artefact is None or not artefact.startswith("synthetic:"):
        return 0.0, 0.0
    parts = artefact.split(":")
    return float(parts[2]), float(parts[3]) if len(parts) > 4 else 0.0


# What an environment search finds in the synthetic world (B144.32).
BandFound = Literal["in", "nearest", "none"]


@dataclass(frozen=True)
class SyntheticDiagnosis:
    """Design note 159, step 3: a diagnosis the synthetic diagnostic agent returns: the agent
    it is about, the tasks whose cases its class query selects, the class in words and the
    lever."""

    agent: str
    tasks: tuple[str, ...]
    statement: str = "synthetic: fails this class of request"
    lever: Lever = "context"
    # Design note 171: the symptom kind it states and whether it claims every case.
    symptom: str | None = None
    every: bool = False


@dataclass(frozen=True)
class SyntheticMove:
    """Design note 159, steps 4 and 5: a move the synthetic lab agent chooses. An argument
    that names a record is given by what it is and resolved against the ask's state, as a
    lab agent reads its ids from its ask: `$diagnosis:<agent>` (that agent's diagnosis made
    on the configuration in effect), `$plan` (the newest such plan), `$plan:adopted` (a plan
    whose last change set was adopted), `$change_set` (the newest written in this loop),
    `$adopted` (an adopted change set). Anything else is passed as written."""

    move: str
    arguments: Mapping[str, JsonValue] = field(default_factory=dict[str, JsonValue])
    reason: str = "synthetic: the script's next move"


# What a synthetic change set is: one that may be tried, or one control must refuse.
ChangeSetKind = Literal["ok", "leak", "other_agent", "empty", "surface", "envelope"]


@dataclass(frozen=True)
class HarnessWorld:
    """Design note 159, step 3: what the synthetic world's agents of the harness answer, so a
    test can script each of them. `errors` holds an agent's error by its move and the loop's
    number ("not admitted: ..." for one the meter did not admit)."""

    # The diagnoses returned (none: one an agent the spec names, its tasks those its survey
    # fails by its most frequent kind).
    diagnoses: tuple[SyntheticDiagnosis, ...] | None = None
    errors: Mapping[tuple[str, int], str] = field(default_factory=dict[tuple[str, int], str])
    # The agents whose plan answers "not supported".
    not_supported: frozenset[str] = frozenset()
    # The change set each ask of a loop returns, in order (the last again after it).
    change_sets: tuple[ChangeSetKind, ...] = ("ok",)
    # How many cases of each task a class query selects.
    cases: int = 3
    # The tokens every agent's run reports.
    tokens: int = 10_000
    # Design note 159 (B159.113): the harness contract's digest the learn service states
    # (none: it states none); control's own unless a test scripts another.
    learn_contract: str | None = field(default_factory=contract_digest)
    # Steps 4 and 5: the moves the lab agent chooses, by the loop's number, in order; after
    # them, and in a loop with none, it chooses the fixed order's next move.
    lab: Mapping[int, tuple[SyntheticMove, ...]] = field(
        default_factory=dict[int, tuple[SyntheticMove, ...]]
    )
    # The lab agent's error by the loop's number and the place of the choice in the loop
    # from 0 (`("lab", loop)` in `errors`: at every choice of the loop).
    lab_errors: Mapping[tuple[int, int], str] = field(default_factory=dict[tuple[int, int], str])
    # Design note 160, stage C (B160.71): the proposals the lab server refused in the run of
    # a choice, by loop and choice from 0, which the answer of that run holds.
    lab_refused: Mapping[tuple[int, int], tuple[str, ...]] = field(
        default_factory=dict[tuple[int, int], tuple[str, ...]]
    )
    # A review's answer by the agent of the diagnosis reviewed (none: supported).
    reviews: Mapping[str, str] = field(default_factory=dict[str, str])
    # Design note 171: the fields a plan for an agent adds to the synthetic plan (`hides` on
    # its change, and any field of `ImprovementPlan`), and the tools each agent can call
    # (none: not known).
    plans: Mapping[str, Mapping[str, Any]] = field(default_factory=dict[str, Mapping[str, Any]])
    tools: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    # Design note 171: per agent, whether its default diagnosis states its class's kind as
    # its symptom claiming every case (true) or most (false), and a lever in place of the
    # default.
    symptoms: Mapping[str, bool] = field(default_factory=dict[str, bool])
    levers: Mapping[str, Lever] = field(default_factory=dict[str, Lever])
    # From this learning loop on, the diagnoses are worded anew (another record, the same
    # class); none: never.
    restated: int | None = None


@dataclass(frozen=True)
class ScenarioWorld:
    """The synthetic world's knobs: each visit's base logit (by scenario and store), each
    option's effect and its seconds' factor, and each (agent, layer)'s intervention as its
    effect and side effect; a knob left out is a seeded draw near zero."""

    base: Mapping[tuple[str, str], float] = field(
        default_factory=lambda: {
            ("shopping_trip", "retail"): -2.0,
            ("shopping_trip", "airline"): 1.5,
            ("cancelled_trip", "airline"): -2.0,
            ("cancelled_trip", "retail"): -2.0,
            ("cancelled_trip", "banking_knowledge"): 1.5,
            ("travel_abroad", "airline"): 2.5,
            ("travel_abroad", "telecom"): 2.5,
        }
    )
    options: Mapping[str, tuple[float, float]] = field(
        default_factory=lambda: {
            "e4b-low": (0.0, 0.6),
            "e4b-none": (-2.0, 0.2),
            "qwen2b-low": (-1.5, 0.7),
            "qwen4b-none": (-2.0, 0.3),
        }
    )
    attempts: Mapping[tuple[str, LabLayer], tuple[float, float]] = field(
        default_factory=lambda: {
            ("jun", "prompt"): (4.0, 0.0),
            ("jun", "harness"): (0.0, 0.0),
            ("jun", "environment"): (0.2, 0.0),
            ("dev", "prompt"): (3.0, -6.0),
            ("dev", "harness"): (0.0, 0.0),
            ("dev", "environment"): (0.0, 0.0),
            ("lena", "prompt"): (0.0, 0.0),
            ("lena", "harness"): (0.0, 0.0),
            ("lena", "environment"): (0.0, 0.0),
        }
    )
    # Design note 144 §3: the options the synthetic planner shortlists when asked (none: it
    # names no list, so the fixed shortlist is used; empty: it names none, with a reason).
    shortlist: tuple[str, ...] | None = None
    # Design note 144 §9 (B144.32): what each agent's environment search finds: a variant in
    # its band (the default), only usable variants outside it ("nearest"), or none usable.
    environment_band: Mapping[str, BandFound] = field(default_factory=dict[str, BandFound])
    # Design note 155: an agent's logit at its failure points when a screen asks there (none:
    # -1.5), so a world can hold failure points no start answers right.
    failure_lean: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 156 §3: the share of an agent's context and harness effect that reaches its
    # visits (runs of the processes and visit replays; none: all of it). The screen asks its
    # decisions with the whole effect, so a world can hold a change that wins at its decisions
    # and not on its visits.
    visit_carry: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 156 §4 (D4): the seconds each run of the processes records.
    processes_seconds: float = 1.0
    # Design note 157 §4: an option's further effect on the evaluation layout's visits of the
    # agent it serves (none: 0), so a world can hold a model that wins on the scenarios' layout
    # and breaks visits on the other.
    evaluation_options: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 162: a visit of the scenarios' layout (`scenario`, `store`) that fails in a
    # run of the processes whenever the named agent's context or harness carries a change:
    # another department's work broken through what the customer's agent carries, which no
    # replay of the changed agent's own tasks sees.
    carried_breaks: Mapping[str, tuple[str, str]] = field(
        default_factory=dict[str, tuple[str, str]]
    )
    # Design note 166 (B166.3): an agent's tasks where every configuration answers a guard
    # candidate right only now and then, so the start's answers there are not readable.
    screen_unsure: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])
    # Design note 166 (B166.5): the agents whose changed configuration, at a decisive write,
    # proposes the expected write in a reply where the start made it.
    screen_proposes: frozenset[str] = frozenset()
    # Design note 158: each surveyed agent's train tasks, each with the kind it fails by at
    # the start (none: it passes); the evaluation layout's tasks among them are left out.
    survey: Mapping[str, tuple[tuple[str, str | None], ...]] = field(
        default_factory=lambda: dict(SURVEY_TASKS)
    )
    # Design note 158: the share of an agent's context and harness effect that reaches its
    # survey tasks' failures (none: all of it), and its side effect at the tasks it passed.
    class_carry: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 169 (B169.13): an agent whose start answers its failure points by this
    # logit when it is asked a second time (its asks numbered from `START_ASKS`): ordinary
    # variation that a screen's start against itself shows.
    screen_variation: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 158 (B158.14): the class the synthetic planner names per agent when asked
    # (statement, tasks, layer); none: it names no class.
    planner_class: Mapping[str, tuple[str, tuple[str, ...], str]] = field(
        default_factory=dict[str, tuple[str, tuple[str, ...], str]]
    )
    # Design note 159 §6 (B159.13): an agent's logit at the tasks its survey passed when they
    # are played again for its pinned set (none: as in the survey), so a world can hold tasks
    # passed once and not reliably.
    pinned_lean: Mapping[str, float] = field(default_factory=dict[str, float])
    # Design note 159, step 3: the agents of the harness.
    harness: HarnessWorld = field(default_factory=HarnessWorld)
    # Design note 170 (B170.19): each agent's held-out tasks beyond its survey, each with the
    # kind it fails by at the start (none: it passes): fresh groups a confirmation can draw,
    # which no survey or measurement of the harness plays.
    confirm_pool: Mapping[str, tuple[tuple[str, str | None], ...]] = field(
        default_factory=dict[str, tuple[tuple[str, str | None], ...]]
    )
    # Design note 171 (B171.1): each agent's tasks whose passing plays hand the customer over
    # (a required escalation that succeeds).
    hands_over: Mapping[str, tuple[str, ...]] = field(default_factory=dict[str, tuple[str, ...]])


# Design note 158: the synthetic survey's train tasks. Dev fails five by a wrong write (its
# evaluation layout's 14 and 33 among its train tasks, left out by the survey) and Kai six by a
# transfer; each passes a few.
SURVEY_TASKS: Mapping[str, tuple[tuple[str, str | None], ...]] = {
    "dev": (
        ("0", "wrong_write"), ("1", "wrong_write"), ("3", "wrong_write"), ("4", "wrong_write"),
        ("5", "wrong_write"), ("7", "missing_write"), ("9", "missing_write"), ("10", None),
        ("11", None), ("12", None), ("14", "wrong_write"), ("33", None),
    ),
    "kai": (
        ("t1", "transfer"), ("t2", "transfer"), ("t3", "transfer"), ("t4", "transfer"),
        ("t5", "transfer"), ("t6", "transfer"), ("t7", None), ("t8", None), ("t9", "tool_error"),
    ),
}  # fmt: skip


DEFAULT_SCENARIO_WORLD = ScenarioWorld()


@dataclass(frozen=True)
class SyntheticScenariosExecutor:
    """Design note 143 in the synthetic world: the executor a `--simulate` run, control's
    scenarios and the page's fixtures play."""

    spec: object
    seed: int
    run_id: str
    world: ScenarioWorld = DEFAULT_SCENARIO_WORLD
    # The chain's earlier runs' logs, newest first (their names and logs).
    earlier_logs: tuple[tuple[str, Log], ...] = ()
    agent: str | None = None
    option_settings: Mapping[str, OptionSettings] = field(default_factory=dict[str, OptionSettings])
    start_label: str = "Qwen3.5 4B, low reasoning"
    # Design note 157 §3 (B157.12): other runs' logs by name, a named starting checkpoint's.
    named_logs: Mapping[str, Log] = field(default_factory=dict[str, Log])
    # Design note 159 (B159.46): each store's tasks' partitions, by store then task. The
    # synthetic world has none of its own; a test gives it some.
    task_partitions: Mapping[str, Mapping[str, str]] = field(
        default_factory=dict[str, Mapping[str, str]]
    )
    # Design note 159 (B159.48): the record's other runs of experiments, newest first (their
    # names and logs), in memory.
    record_logs: tuple[tuple[str, Log], ...] = ()

    # --- The plan --------------------------------------------------------------------------

    def plan(self) -> Plan:
        layout = _layout("scenarios")
        evaluation = _layout("evaluation")
        coverage = layout_coverage(
            layout, evaluation, {a: (STORES[a], HOLDINGS[a]) for a in STORES}
        )
        return Plan(
            baseline=LabConfig(
                agents={
                    a: AgentPieces(
                        context=piece_id("context", 0.0, 0.0, f"{a}-0"),
                        harness=piece_id("harness", 0.0, 0.0, f"{a}-0"),
                    )
                    for a in STORES
                }
            ),
            panel=(),
            profile=SYNTHETIC,
            publishable=False,
            models={"agent.*": SYNTHETIC},
            options=dict.fromkeys(self.world.options, SYNTHETIC),
            relative={},
            sealed_tasks={},
            measure_sample=None,
            measure_repeats=1,
            prices=None,
            option_settings=dict(self.option_settings),
            start_label=self.start_label,
            stores=dict(STORES),
            coverage=coverage,
        )

    # --- The chain -------------------------------------------------------------------------

    def start_record(self, plan: Plan) -> StartRecord:
        for name, log in self.earlier_logs:
            played = [e.payload for e in log if isinstance(e.payload, ScenariosRan)]
            if played:
                final = source_record(log)
                assert final is not None
                return StartRecord(
                    journeys=final.journeys, config=final.config, source=name,
                    plays=plays_of(log, final.purpose), reference=reference_of(log),
                )  # fmt: skip
        found = self.processes(plan.baseline, "scenarios", "baseline")
        return StartRecord(
            journeys=found.journeys, config=plan.baseline, source=f"sim-baseline-s{self.seed}"
        )

    def log_of(self, run: str) -> Log:
        """Another run's log: a named one, else the chain's; none for a name that is no run."""
        if run in self.named_logs:
            return self.named_logs[run]
        return next((log for name, log in self.earlier_logs if name == run), ())

    def loop_history(self) -> tuple[AgentLoopFinished, ...]:
        found: list[AgentLoopFinished] = []
        for _, log in reversed(self.earlier_logs):
            found.extend(e.payload for e in log if isinstance(e.payload, AgentLoopFinished))
        return tuple(found)

    def memory(self) -> MemoryUpdated | None:
        return latest_memory(self.earlier_logs)

    def chain_stopped(self) -> ChainStopped | None:
        return earlier_stop(self.earlier_logs)

    def episodes_spend(self) -> SpendTotal | None:
        return None

    def inherit(self, start: LabConfig) -> None:
        del start

    def for_agent(self, agent: str, store: str) -> "SyntheticScenariosExecutor":
        del store
        return replace(self, agent=agent)

    # --- Runs of the processes ------------------------------------------------------------

    def _logit(self, config: LabConfig, scenario: str, store: str, failing: str) -> float:
        """A visit's chance on the logit scale: its base and its responsible agent's pieces'
        reach there (`reach`), the share of it the world lets reach a visit."""
        return self.world.base.get((scenario, store), 0.0) + reach(
            config.of_agent(failing), failing, scenario, self.world,
            carry=self.world.visit_carry.get(failing, 1.0),
        )  # fmt: skip

    def _visit(
        self, config: LabConfig, scenario: str, number: int, episode: str, draw: float
    ) -> VisitRecord:
        """One visit of the scenarios' layout played with `config`, passing when `draw` falls
        below its chance."""
        store, task, seats, failing, kind = LAYOUTS["scenarios"][scenario][number]
        passed = draw < sigmoid(self._logit(config, scenario, store, failing))
        speed = self.world.options.get(config.pieces(failing).option or "", (0.0, 1.0))[1]
        words = kind.replace("_", " ")
        return VisitRecord(
            store=store, task=task, agent=seats[0], episode=episode, run=self.run_id,
            outcome="pass" if passed else "fail",
            seconds=round(300.0 * speed * (1.0 + 0.2 * number), 1),
            seats=seats if len(seats) > 1 else (), handovers=len(seats) - 1,
            misroutes=int(not passed and kind == "misroute"),
            failure=None if passed else VisitFailure(
                agent=failing,
                turn=LocatedTurn(
                    kind=kind, action=4, turn=7, seat=failing if len(seats) > 1 else None,
                    text=f"synthetic: went wrong at action 4, a {words}",
                ),
            ),
            tokens=40_000,
        )  # fmt: skip

    def identity_parts(self) -> Mapping[str, str]:
        """Design note 169, part 3: the synthetic world reports every part of a play's
        identity, so the reads of the record it allows are tested."""
        return {
            "environment": "synthetic", "snapshot": "survey", "dependencies": "synthetic-1",
            "decoding": "seeded", "tools": "synthetic-tools-1", "policy": "synthetic-policy-1",
            "customer": "synthetic-customer-1", "initial_state": "task", "prefix": "notes",
            "simulation": "synthetic-1", "grader": "synthetic-grader-1",
        }  # fmt: skip

    def replay_visits(
        self,
        configs: Sequence[LabConfig],
        targets: Sequence[VisitTarget],
        replays: int,
        work: str,
        first: int = 1,
    ) -> tuple[tuple[tuple[VisitRecord, ...], ...], ...]:
        """Design note 156 §3: each target played alone `replays` times with each config, the
        same draw for replay n in every config (the customer's seed), so the arms are paired.
        Design note 158: a survey task's target replays that task. Design note 169 (B169.7):
        the replicates from `first`."""
        return tuple(
            tuple(
                tuple(
                    self._survey_visit(
                        config, target.agent, target.store, target.task,
                        f"{work}-c{c}-{target.task}-r{n}",
                        uniform(self.seed, "replay", work, target.task, n),
                        lean=self.world.pinned_lean.get(target.agent)
                        if work == f"pinned-{target.agent}" else None,
                    )
                    if target.scenario == "survey"
                    else self._visit(
                        config, target.scenario, target.visit,
                        f"{work}-c{c}-{target.scenario}-{target.visit}-r{n}",
                        uniform(self.seed, "replay", work, target.scenario, target.visit, n),
                    )
                    for n in range(first, first + replays)
                )
                for target in targets
            )
            for c, config in enumerate(configs)
        )  # fmt: skip

    # --- Design note 158: the survey ---------------------------------------------------------

    def chain_logs(self) -> tuple[tuple[str, Log], ...]:
        return self.earlier_logs

    def assign_partitions(self, stores: Sequence[str], seed: int) -> None:
        """B159.46: the synthetic world has no partitions to assign."""
        del stores, seed

    def partitions(self, agent: str, store: str) -> Mapping[str, str]:
        """B159.46: the partitions a test gave the store's tasks; none otherwise. Design note
        170: and the agent's confirmation pool, held out."""
        pool = {task: "held_out" for task, _ in self.world.confirm_pool.get(agent, ())}
        return {**self.task_partitions.get(store, {}), **pool}

    def recorded_measurements(self) -> tuple[RecordedMeasurements, ...]:
        """B159.48: what the record's other runs measured of their starts, newest first."""
        found = (
            measurements_of(name, log) for name, log in self.record_logs if name != self.run_id
        )
        return tuple(m for m in found if m is not None)

    def survey_tasks(self, agent: str, store: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """The agent's synthetic train tasks, and the evaluation layout's tasks at its store."""
        train = tuple(t for t, _ in self.world.survey.get(agent, ()))
        evaluation = tuple(
            task
            for visits in LAYOUTS["evaluation"].values()
            for s, task, *_ in visits
            if s == store
        )
        return train, evaluation

    def _survey_visit(
        self, config: LabConfig, agent: str, store: str, task: str, episode: str, draw: float,
        *, lean: float | None = None,
    ) -> VisitRecord:  # fmt: skip
        """One survey task played alone with `config`: it fails by its kind at the start, and
        the agent's pieces move it by their effect (at a failing task, as far as the world's
        `class_carry` lets it) or their side effect (at a passing one)."""
        kind = dict(
            (*self.world.survey.get(agent, ()), *self.world.confirm_pool.get(agent, ()))
        ).get(task)
        pieces = config.of_agent(agent)
        context, context_side = effects(pieces.context)
        harness, harness_side = effects(pieces.harness)
        if kind is None:
            logit = (6.0 if lean is None else lean) + context_side + harness_side
        else:
            logit = -6.0 + self.world.class_carry.get(agent, 1.0) * (context + harness)
        passed = draw < sigmoid(logit)
        failing: TurnKind = kind or "wrong_write"  # type: ignore[assignment]
        return VisitRecord(
            store=store, task=task, agent=agent, episode=episode, run=self.run_id,
            outcome="pass" if passed else "fail", seconds=300.0, tokens=40_000,
            handovers=1 if passed and task in self.world.hands_over.get(agent, ()) else 0,
            failure=None if passed else VisitFailure(
                agent=agent,
                turn=LocatedTurn(
                    kind=failing, action=4, turn=7,
                    text=f"synthetic: went wrong at action 4 of task {task}, a "
                    f"{failing.replace('_', ' ')}",
                ),
            ),
        )  # fmt: skip

    def survey_visits(
        self, config: LabConfig, agent: str, store: str, tasks: Sequence[str], work: str
    ) -> tuple[VisitRecord, ...]:
        return tuple(
            self._survey_visit(
                config, agent, store, task, f"{work}-{task}", uniform(self.seed, work, task)
            )
            for task in tasks
        )

    def leak_texts(self, visits: Sequence[VisitRecord]) -> tuple[tuple[str, ...], str]:
        """Each visit's synthetic record names its task's reservation (`SYN<task>X`) and the
        airport every task flies from (DFW), and the policy holds none of them."""
        return (
            tuple(
                f"customer: my reservation is SYN{v.task}X from DFW, please help" for v in visits
            ),
            "synthetic: the store's policy",
        )

    # --- Design note 159, step 3: the harness's port (`lab_harness.HarnessExecutor`) ----------

    def _parts(self, store: str) -> Mapping[str, str]:
        """A store's tasks' partitions for the harness: those a test gave, else its surveyed
        tasks in turn, learning then held out."""
        given = self.task_partitions.get(store)
        if given is not None:
            return given
        return {
            task: "learning" if n % 2 == 0 else "held_out"
            for agent, tasks in self.world.survey.items()
            if STORES.get(agent) == store
            for n, (task, _) in enumerate(tasks)
        }

    def _use(self, role: str = "reflect.gepa") -> AgentUse:
        tokens = self.world.harness.tokens
        return AgentUse(
            iterations=3, second_model_calls=1,
            usage=(Usage(role=role, calls=3, input_tokens=tokens - 1000, output_tokens=1000),),
        )  # fmt: skip

    def index_loop(self, loop: int, experiment_run: int = 1) -> Indexed:
        del experiment_run
        error = self.world.harness.errors.get(("index", loop))
        if error:
            return Indexed(error=error)
        return Indexed(episodes=10, rows=80)

    def _query_tasks(self, query: str) -> tuple[str, tuple[str, ...]]:
        """The agent and the tasks of the diagnosis a synthetic class query names (by its
        place among the world's diagnoses: a class query names no task)."""
        found = re.search(r"class = (\d+)", query)
        named = self._diagnoses()
        if found is None or int(found.group(1)) >= len(named):
            return "", ()
        item = named[int(found.group(1))]
        return item.agent, item.tasks

    def agent_tools(self, agent: str, department: str) -> tuple[str, ...] | None:
        """Design note 171 (B171.4): the tools a test gave the agent; none otherwise."""
        del department
        return self.world.harness.tools.get(agent)

    def class_tasks(self, query: str, department: str = "") -> ClassTasks | QueryRefused:
        """The tasks a synthetic class query names, by their partition: each with the
        world's cases, all passed for a task the survey passes and none otherwise."""
        agent, tasks = self._query_tasks(query)
        if not agent:
            return QueryRefused(reason="synthetic: the class query names no agent")
        parts = self._parts(department or STORES.get(agent, ""))
        kinds = dict(self.world.survey.get(agent, ()))
        cases = self.world.harness.cases

        def of(part: str) -> tuple[TaskCases, ...]:
            return tuple(
                TaskCases(task=t, cases=cases, passed=cases if kinds.get(t) is None else 0)
                for t in tasks
                if parts.get(t) == part
            )

        return ClassTasks(learning=of("learning"), held_out=of("held_out"))

    def _diagnoses(self) -> tuple[SyntheticDiagnosis, ...]:
        named = self.world.harness.diagnoses
        if named is not None:
            return named
        harness = getattr(self.spec, "harness", None)
        found: list[SyntheticDiagnosis] = []
        for agent in getattr(harness, "agents", ()):
            kinds = [k for _, k in self.world.survey.get(agent, ()) if k is not None]
            if not kinds:
                continue
            kind = max(dict.fromkeys(kinds), key=kinds.count)
            said = self.world.harness
            found.append(
                SyntheticDiagnosis(
                    agent=agent,
                    tasks=tuple(t for t, k in self.world.survey.get(agent, ()) if k == kind),
                    statement=KIND_WORDS.get(kind, kind.replace("_", " ")),
                    lever=said.levers.get(
                        agent, "harness" if kind in HARNESS_KINDS else "context"
                    ),
                    symptom=kind if agent in said.symptoms else None,
                    every=said.symptoms.get(agent, False),
                )
            )  # fmt: skip
        return tuple(found)

    def diagnose_loop(self, ask: DiagnoseAsk) -> DiagnoseAnswer:
        error = self.world.harness.errors.get(("diagnose", ask.loop))
        if error:
            return DiagnoseAnswer(use=AgentUse(error=error))
        found: list[Counted] = []
        restated = self.world.harness.restated
        anew = restated is not None and ask.loop >= restated
        for place, item in enumerate(self._diagnoses()):
            if anew:
                item = replace(item, statement=f"{item.statement}, worded anew")
            query = f"SELECT case_id FROM steps WHERE agent = '{item.agent}' AND class = {place}"
            selected = self.class_tasks(query)
            assert isinstance(selected, ClassTasks)
            diagnosis = Diagnosis(
                scope="agent", department=STORES.get(item.agent), agent=item.agent,
                failure_class=item.statement, class_query=query,
                cases=tuple(f"synthetic-case-{place}-{n}" for n in range(1, 4)),
                cause="synthetic: the agent lacks the procedure for this class", lever=item.lever,
                reason="synthetic: the lever that reaches the cause",
                covers=sum(t.cases for t in (*selected.learning, *selected.held_out)),
                refuted_by="synthetic: the class's cases passing without the change",
                symptom=(
                    Symptom(kind=item.symptom, every=item.every) if item.symptom else None
                ),
            )  # fmt: skip
            counts = ClassCounts(
                learning=sum(t.cases for t in selected.learning),
                learning_passed=sum(t.passed for t in selected.learning),
                held_out=sum(t.cases for t in selected.held_out),
                held_out_passed=sum(t.passed for t in selected.held_out),
            )
            found.append(
                Counted(
                    record=record_of(diagnosis), diagnosis=diagnosis, counts=counts, loop=ask.loop
                )
            )
        return DiagnoseAnswer(diagnoses=tuple(found), use=self._use())

    def plan_change(self, ask: ClassAsk) -> PlanAnswer:
        world = self.world.harness
        error = world.errors.get(("plan", ask.loop))
        if error:
            return PlanAnswer(error=error)
        if ask.agent in world.not_supported:
            found = ImprovementPlan(
                diagnoses=(ask.record,), supported=False,
                evidence="synthetic: the class's learning cases do not show the cause",
            )  # fmt: skip
        else:
            extra = dict(world.plans.get(ask.agent, {}))
            hides = tuple(extra.pop("hides", ()))
            found = ImprovementPlan.model_validate(
                {
                    "diagnoses": (ask.record,),
                    "changes": (
                        PlannedChange(
                            lever=ask.diagnosis.lever,
                            change=f"synthetic: a procedure for {ask.agent}'s class",
                            hides=hides,
                        ),
                    ),
                    "predicts": "synthetic: the class's failed learning cases pass",
                    "at_risk": "synthetic: none",
                    **extra,
                }
            )
        return PlanAnswer(plan=found, **self._use().model_dump())

    def implement_change(self, ask: ChangeAsk) -> Implemented:
        world = self.world.harness
        of = ask.of
        error = world.errors.get(("implement", of.loop))
        if error:
            return Implemented(agent=of.agent, use=AgentUse(error=error))
        kind = world.change_sets[min(ask.attempt, len(world.change_sets)) - 1]
        layer = LEVER_LAYER[of.diagnosis.lever]
        attempted = self.for_agent(of.agent, of.store).attempt(
            AttemptAsk(
                layer=layer, step=ask.step, attempt=ask.attempt, of=2,
                incumbent=of.config.of_agent(of.agent), diagnosed=None, loop=of.loop,
            )
        )  # fmt: skip
        lines = tuple(f"+ {line}" for line in attempted.lines)
        if kind == "leak":
            task = of.learning[0].task if of.learning else "0"
            lines = (*lines, f"+ when the reservation is SYN{task}X, rebook it from DFW")
        surface: ChangeSurface = "curriculum" if kind == "surface" else attempted.surface
        return Implemented(
            agent="lena" if kind == "other_agent" else of.agent,
            changes=() if kind == "empty" else (ChangeLines(surface=surface, lines=lines),),
            candidate=None if kind == "envelope" else attempted.candidate,
            refused="a harness setting is outside the envelope: synthetic" * (kind == "envelope"),
            summary=f"synthetic: a change set for {of.agent} at the {layer} layer",
            use=self._use(),
        )

    def contract_problem(self) -> str | None:
        # B159.113: the synthetic world has no learn service; a test scripts what one states.
        return contract_problem(contract_digest(), self.world.harness.learn_contract)

    def track_loop(self, ask: TrackQuery) -> TrackAnswer:
        world = self.world.harness
        error = world.errors.get(("track", ask.loop))
        if error:
            return TrackAnswer(error=error)
        verdict = ask.result.verdict.replace("_", " ")
        about: dict[str, JsonValue] = {"agent": ask.agent, "loop": ask.loop}
        if ask.diagnosis is None or ask.record is None:
            # B159.98: an experiment run's end: what it showed, for the lab agent's bank.
            return TrackAnswer(
                entries=(
                    MemoryEntry(
                        bank="lab_agent",
                        entry=f"experiment-run-{ask.experiment_run}-showed",
                        about={"experiment_run": ask.experiment_run},
                        content=f"synthetic: experiment run {ask.experiment_run} ended; its "
                        f"last result was {verdict}",
                    ),
                ),
                summary=f"synthetic: experiment run {ask.experiment_run} ended",
                **self._use().model_dump(),
            )  # fmt: skip
        return TrackAnswer(
            entries=(
                MemoryEntry(
                    bank="agent", entry=f"{ask.agent}-loop-{ask.loop}", about=about,
                    content=f"synthetic: {ask.diagnosis.failure_class}: {verdict}",
                    from_record=ask.result.change_set,
                ),
                MemoryEntry(
                    bank="precedents", entry=f"class-{short(ask.record)}", about=about,
                    content=f"synthetic: the class's change set was {verdict}",
                    from_record=ask.record,
                ),
            ),
            summary=f"synthetic: learning loop {ask.loop} was {verdict}",
            **self._use().model_dump(),
        )  # fmt: skip

    # --- Steps 4 and 5: the lab agent, the review, control's own entries ---------------------

    def _named(self, value: JsonValue, state: LoopState) -> JsonValue:
        """A script's argument resolved against the ask's state (`SyntheticMove`)."""
        if not isinstance(value, str) or not value.startswith("$"):
            return value
        kind, _, which = value[1:].partition(":")
        found: list[str] = []
        if kind == "diagnosis":
            found = [d.record for d in state.diagnoses if d.current and d.agent == which]
        elif kind == "plan" and which == "adopted":
            found = [p.record for p in state.plans if p.adopted]
        elif kind == "plan":
            found = [p.record for p in state.plans if p.current]
        elif kind == "change_set":
            found = [c.record for c in state.change_sets if c.here]
        elif kind == "adopted":
            found = [c.record for c in state.change_sets if c.adopted]
        return short(found[-1]) if found else f"no-such-{kind}"

    def choose(self, ask: ChooseAsk) -> LabAnswer:
        world = self.world.harness
        proposals = world.lab_refused.get((ask.loop, ask.chosen), ())
        error = world.lab_errors.get((ask.loop, ask.chosen)) or world.errors.get(("lab", ask.loop))
        if error:
            return LabAnswer(error=error, refused_proposals=proposals)
        script = world.lab.get(ask.loop, ())
        if ask.chosen < len(script):
            item = script[ask.chosen]
            return LabAnswer(
                move=item.move, reason=item.reason,
                arguments={k: self._named(v, ask.state) for k, v in item.arguments.items()},
                refused_proposals=proposals, **self._use().model_dump(),
            )  # fmt: skip
        move, arguments = fixed_next(ask.state)
        return LabAnswer(
            move=move, arguments=arguments, reason="synthetic: the fixed order's next move",
            refused_proposals=proposals, **self._use().model_dump(),
        )  # fmt: skip

    def review(self, ask: ReviewQuery) -> ReviewAnswer:
        world = self.world.harness
        error = world.errors.get(("review", ask.loop))
        if error:
            return ReviewAnswer(error=error)
        agent = ask.content.get("agent")
        verdict = world.reviews.get(agent if isinstance(agent, str) else "", "supported")
        return ReviewAnswer(
            verdict=verdict,  # type: ignore[arg-type]
            duplicate_of=ask.others[0].partition(": ")[0]
            if verdict == "duplicate" and ask.others else None,
            reasons="synthetic: the learning cases read against the record",
            **self._use().model_dump(),
        )  # fmt: skip

    def remember(self, ask: RememberAsk) -> Remembered:
        error = self.world.harness.errors.get(("remember", ask.loop))
        if error:
            return Remembered(error=error)
        version = ask.about.get("version")
        return Remembered(
            entry=MemoryEntry(
                bank=ask.bank, entry=ask.entry, about=dict(ask.about), content=ask.content,
                version=version if isinstance(version, int) else 1,
            )
        )  # fmt: skip

    def processes(
        self, config: LabConfig, layout: str, work: str, only: Sequence[str] | None = None
    ) -> ProcessesPlayed:
        records: list[JourneyRecord] = []
        for scenario, visits in LAYOUTS[layout].items():
            if only is not None and scenario not in only:
                continue
            played: list[VisitRecord] = []
            for number, (store, task, seats, failing, kind) in enumerate(visits):
                logit = self._logit(config, scenario, store, failing)
                for changed, target in self.world.carried_breaks.items():
                    pieces = config.of_agent(changed)
                    carries = any(effects(pieces.context)) or any(effects(pieces.harness))
                    if layout == "scenarios" and target == (scenario, store) and carries:
                        logit -= 20.0
                if layout == "evaluation":
                    option = config.pieces(failing).option or ""
                    logit += self.world.evaluation_options.get(option, 0.0)
                words = kind.replace("_", " ")
                passed = uniform(self.seed, "visit", work, scenario, number) < sigmoid(logit)
                speed = self.world.options.get(config.pieces(failing).option or "", (0.0, 1.0))[1]
                episode = f"{work}-{scenario}-{number}"
                played.append(
                    VisitRecord(
                        store=store, task=task, agent=seats[0], episode=episode,
                        run=self.run_id, outcome="pass" if passed else "fail",
                        seconds=round(300.0 * speed * (1.0 + 0.2 * number), 1),
                        seats=seats if len(seats) > 1 else (),
                        handovers=len(seats) - 1,
                        misroutes=int(not passed and kind == "misroute"),
                        failure=None if passed else VisitFailure(
                            agent=failing,
                            turn=LocatedTurn(
                                kind=kind, action=4, turn=7,
                                seat=failing if len(seats) > 1 else None,
                                text=f"synthetic: went wrong at action 4, a {words}",
                            ),
                        ),
                        tokens=40_000,
                    )
                )  # fmt: skip
            outcome = "pass" if all(v.outcome == "pass" for v in played) else "fail"
            records.append(
                JourneyRecord(
                    scenario=scenario, journey=f"{scenario}~{layout}", outcome=outcome,
                    visits=tuple(played),
                    seconds=round(sum(v.seconds or 0.0 for v in played), 1),
                )
            )  # fmt: skip
        return ProcessesPlayed(
            journeys=tuple(records), seconds=self.world.processes_seconds,
            episodes=sum(len(r.visits) for r in records),
        )  # fmt: skip

    # --- One agent -------------------------------------------------------------------------

    def canaries(self, journeys: Sequence[JourneyRecord]) -> tuple[ScreenPoint, ...]:
        """One canary a run, the agent's first passed visit: a side effect elsewhere goes
        unseen by the screen, as a real one can (a page fixture's dropped break). Without a
        passed visit, an expected write before its first visit's failure (action 2), as a
        real agent's earlier write in a failed visit is a canary. Design note 144 §4d
        (B144.12): the start's first, then the chain's earlier runs of the processes, latest
        first, each decision once, at most `MAX_CANARIES`."""
        agent = self.agent or ""
        runs = [journeys] + [
            record.journeys
            for _, log in self.earlier_logs
            for record in reversed([e.payload for e in log if isinstance(e.payload, ScenariosRan)])
            if record.purpose != "checkpoint"
        ]
        found: dict[str, ScreenPoint] = {}
        for played in runs:
            mine = [(j, n, v) for j in played for n, v in enumerate(j.visits) if agent in v.agents]
            passed = [(j, n, v) for j, n, v in mine if v.outcome == "pass"]
            chosen = (passed or mine)[:1]
            for j, n, v in chosen:
                action = 5 if v.outcome == "pass" else 2
                point = ScreenPoint(
                    episode=v.episode, department=v.store, task_id=v.task, seed=0, failure=False,
                    turn=LocatedTurn(
                        kind="decisive_write", action=action, turn=2 * action - 1,
                        seat=agent if v.seats else None,
                        text=f"synthetic: decided at action {action}, an expected write",
                    ),
                    run=v.run, journey=j.journey, visit=n, agent=agent,
                )  # fmt: skip
                found.setdefault(point_key(point), point)
        return tuple(found.values())[:MAX_CANARIES]

    def diagnosed_from(
        self,
        journeys: Sequence[JourneyRecord],
        config: LabConfig,
        points: Sequence[ScreenPoint],
    ) -> Diagnosed:
        del config
        agent = self.agent or ""
        runs = tuple(
            PanelRun(department=v.store, task_id=v.task, seed=0, passed=v.outcome == "pass",
                     episode_id=v.episode, seconds=v.seconds or 0.0)
            for j in journeys for v in j.visits if agent in v.agents
        )  # fmt: skip
        failed = [p for p in points if p.failure]
        return Diagnosed(
            runs=runs,
            clusters=(
                DiagnosedCluster(
                    signature="synthetic / " + failed[0].turn.kind, surface="context content",
                    support=len(failed), tasks=tuple(p.task_id for p in failed),
                    episodes=tuple(p.episode for p in failed),
                ),
            ) if failed else (),
            points=tuple(points),
            turns={p.episode: p.turn for p in failed},
        )  # fmt: skip

    def plan_loop(self, ask: LoopAsk) -> PlanResult:
        # Design note 144 §3: asked for a shortlist, the synthetic planner names the world's.
        named = self.world.shortlist if ask.shortlist else None
        chosen = self.world.planner_class.get(self.agent or "") if ask.classes else None
        return PlanResult(
            failure_class=ClassChoice(
                statement=chosen[0],
                tasks=chosen[1],
                layer=chosen[2],
                reason="synthetic: the class's layer",
            )
            if chosen is not None
            else None,
            summary=f"Synthetic plan for {self.agent}: write for its located failures.",
            focus="the synthetic failure",
            hypotheses=tuple(f"synthetic hypothesis {n + 1}" for n in range(ask.attempts)),
            models=tuple(
                ModelChoice(option=o, reason=f"synthetic: {o} fits {self.agent}")
                for o in named or ()
            ),
            models_reason="synthetic: no option fits" if named == () else "",
        )

    def visit_turns(self, visit: VisitRecord) -> tuple[str, ...]:
        """Design note 144 §10 (B144.37): a failed visit's turns before its located decision,
        from a small synthetic transcript."""
        if visit.failure is None:
            return ()
        store = STORE_WORDS.get(visit.store, visit.store)
        transcript: tuple[Turn, ...] = (
            Message(role="system", content="synthetic: the store's policy"),
            Message(role="customer", content=f"synthetic: I need help at the {store} with task "
                    f"{visit.task}."),
            ToolCall(id="s1", name="synthetic_lookup", arguments={"task": visit.task}),
            ToolResult(call_id="s1", content="synthetic: []"),
            Message(role="agent", content="synthetic: I could not find it; let me look again."),
            Message(role="customer", content="synthetic: please go ahead."),
            ToolCall(id="s2", name="synthetic_search", arguments={"task": visit.task}),
        )  # fmt: skip
        return turns_before(transcript, visit.failure.turn.turn)

    def attempt(self, ask: AttemptAsk) -> Attempted:
        agent = self.agent or ""
        surface: ChangeSurface = {
            "prompt": "playbook",
            "harness": "settings",
            "environment": "curriculum",
        }[ask.layer]  # type: ignore[assignment]
        effect, side = self.world.attempts.get(
            (agent, ask.layer),
            (uniform(self.seed, "attempt", agent, ask.layer) - 0.5, 0.0),
        )
        incumbent = ask.incumbent
        key = f"{agent}-{ask.step}"
        found = self.world.environment_band.get(agent, "in")
        kept: tuple[str, ...] = ()
        if ask.layer == "environment" and found != "in":
            # B144.32: no variant in the band; asked for it, the nearest usable one.
            if found == "none" or not ask.nearest_outside_band:
                return Attempted(
                    surface="curriculum", analysis=None, candidate=None,
                    refused=(
                        "the search found no usable variant"
                        if ask.nearest_outside_band
                        else "the search found no variant in the band of learnability"
                    ),
                    round=f"synthetic-{ask.layer}-{ask.step}", ends_phase=True,
                )  # fmt: skip
            task = next(t for s, t, *_ in LAYOUTS["scenarios"][PRIMARY.get(agent, "")]
                        if s == STORES.get(agent))  # fmt: skip
            kept = (
                f"the environment search kept a variant of task {task} outside the band of "
                "learnability: synthetic",
            )
        if ask.layer == "harness":
            base, base_side = effects(incumbent.harness)
            candidate = incumbent.model_copy(
                update={"harness": piece_id("harness", base + effect, base_side + side, key)}
            )
        else:
            base, base_side = effects(incumbent.context)
            update: dict[str, object] = {
                "context": piece_id("context", base + effect, base_side + side, key)
            }
            if ask.layer == "environment":
                update["curriculum"] = (f"synthetic:variant:{key}",)
            candidate = incumbent.model_copy(update=update)
        analysis = Analysis(
            pattern=f"synthetic: {agent}'s located failure", surface=surface,
            aim=f"synthetic aim for {agent} at the {ask.layer} step",
        )  # fmt: skip
        weaker = incumbent.model_copy(
            update={"context": piece_id("context", effects(incumbent.context)[0] + effect / 4,
                                        0.0, f"{key}-v2")}
        ) if surface == "playbook" and ask.variants > 1 else None  # fmt: skip
        return Attempted(
            surface=surface, analysis=analysis, candidate=candidate,
            lines=(*kept, f"synthetic change for {agent}, effect {effect:+.2f}, side {side:+.2f}"),
            spend=SpendTotal(), round=f"synthetic-{ask.layer}-{ask.step}",
            variants=(VariantFound(candidate=weaker, lines=("a weaker synthetic variant",)),)
            if weaker is not None else (),
            outside_band=bool(kept),
        )  # fmt: skip

    def screen(self, ask: ScreenAsk) -> Screened:
        """Each arm's answers at each point follow its reach there over the start's, one hash
        draw per ask; a model option's seconds follow its factor."""
        agent = self.agent or ""
        if ask.alone:
            return self._asked_alone(ask, agent)
        answers: list[tuple[PointAnswers, ...]] = []
        start_speed = self.world.options.get(ask.start.option or "", (0.0, 1.0))[1]
        for config in ask.variants:
            speed = self.world.options.get(config.option or "", (0.0, 1.0))[1]
            found: list[PointAnswers] = []
            for index, point in enumerate(ask.points):
                scenario = (point.journey or "").split("~", 1)[0]
                shift = reach(config, agent, scenario, self.world) - reach(
                    ask.start, agent, scenario, self.world
                )
                # A break's decision is one the start got right before (its journey passed).
                lean = (
                    self.world.failure_lean.get(agent, -1.5)
                    if point.failure and SIDE.get(agent) != scenario
                    else 2.5
                )
                key = f"{config.context}|{config.harness}|{config.option}"
                mine = tuple(
                    uniform(self.seed, "ask", key, point.episode, n) < sigmoid(lean + 2 * shift)
                    for n in range(ask.first, ask.first + ask.asks)
                )
                theirs = tuple(
                    uniform(self.seed, "ask", "start", point.episode, n) < sigmoid(lean)
                    for n in range(ask.first, ask.first + ask.asks)
                )
                found.append(
                    PointAnswers(
                        point=index, asks=ask.asks, start_right=sum(theirs),
                        candidate_right=sum(mine),
                        start_classes=tuple(_cls(r, point.turn.kind) for r in theirs),
                        candidate_classes=tuple(_cls(r, point.turn.kind) for r in mine),
                        start_answers=tuple(_said(r, point.turn.kind) for r in theirs),
                        candidate_answers=tuple(_said(r, point.turn.kind) for r in mine),
                        start_tokens=400 * ask.asks, candidate_tokens=400 * ask.asks,
                        start_seconds=(
                            tuple(20.0 * start_speed for _ in theirs) if ask.timed else ()
                        ),
                        candidate_seconds=tuple(
                            round(20.0 * speed + 0.1 * (n % 3), 2) for n in range(ask.asks)
                        ) if ask.timed else (),
                    )
                )  # fmt: skip
            answers.append(tuple(found))
        return Screened(
            answers=tuple(answers), tokens=800 * ask.asks * len(ask.points), seconds=1.0
        )

    def guard_candidates(self, visits: Sequence[VisitRecord]) -> tuple[ScreenPoint, ...]:
        """Design note 166 (B166.2, B166.3): the agent's right decisions in visits it passed:
        in each, an expected write at action 5 with one of the agent's write tools in turn,
        and in every third a kept turn at its last reply."""
        agent = self.agent or ""
        tools = [t for t in HOLDINGS.get(agent, ()) if t != "inform"] or ["write"]
        found: list[ScreenPoint] = []
        mine = [v for v in visits if agent in v.agents and v.outcome == "pass"]
        for number, visit in enumerate(mine):
            tool = tools[number % len(tools)]
            turns = [
                LocatedTurn(
                    kind="decisive_write", action=5, turn=9, tool=tool,
                    seat=agent if visit.seats else None,
                    text=f"synthetic: decided at action 5: {tool}, an expected write",
                )
            ]  # fmt: skip
            if number % 3 == 0:
                turns.append(
                    LocatedTurn(
                        kind="kept", action=7, turn=13, seat=agent if visit.seats else None,
                        text="synthetic: kept the customer at action 7: its last reply",
                    )
                )  # fmt: skip
            found.extend(
                ScreenPoint(
                    episode=visit.episode, department=visit.store, task_id=visit.task, seed=0,
                    failure=False, turn=turn, run=visit.run, agent=agent,
                )
                for turn in turns
            )  # fmt: skip
        return tuple(found)

    def _asked_alone(self, ask: ScreenAsk, agent: str) -> Screened:
        """Design note 166 (B166.7): each variant asked alone at each point, one hash draw an
        ask. At a failure point an answer is right as the configuration's effect reaches the
        class (`class_carry`); at a guard point as its side effect leaves it. Where the world
        says so a guard candidate is answered right only now and then (`screen_unsure`), and
        a changed configuration proposes the write the start made (`screen_proposes`)."""
        unsure = self.world.screen_unsure.get(agent, ())
        answers: list[tuple[PointAnswers, ...]] = []
        for config in ask.variants:
            context, context_side = effects(config.context)
            harness, harness_side = effects(config.harness)
            changed = config != ask.start
            key = f"{config.context}|{config.harness}|{config.option}"
            found: list[PointAnswers] = []
            for index, point in enumerate(ask.points):
                kind = point.turn.kind
                if point.failure:
                    carry = self.world.class_carry.get(agent, 1.0)
                    logit = -6.0 + 2 * carry * (context + harness)
                    if (
                        not changed
                        and ask.first >= START_ASKS
                        and agent in self.world.screen_variation
                    ):
                        logit = self.world.screen_variation[agent]
                elif base_task(point.task_id) in unsure:
                    logit = -1.0
                else:
                    logit = 6.0 + 2 * (context_side + harness_side)
                rights = tuple(
                    uniform(self.seed, "ask-alone", key, point_key(point), n) < sigmoid(logit)
                    for n in range(ask.first, ask.first + ask.asks)
                )
                proposes = (
                    changed and agent in self.world.screen_proposes and kind == "decisive_write"
                )
                classes: tuple[ActionClass, ...] = tuple(
                    "expected_proposal" if proposes and r else _cls(r, kind) for r in rights
                )
                said = tuple(f"synthetic: {c.replace('_', ' ')}, ask {ask.first + n + 1}"
                             for n, c in enumerate(classes))  # fmt: skip
                found.append(
                    answers_at(
                        index, kind, classes, classes, start_tokens=0,
                        candidate_tokens=400 * ask.asks, start_answers=said,
                        candidate_answers=said,
                    )
                )  # fmt: skip
            answers.append(tuple(found))
        return Screened(
            answers=tuple(answers), tokens=400 * ask.asks * len(ask.points) * len(ask.variants),
            seconds=1.0,
        )  # fmt: skip


RIGHT: Mapping[str, ActionClass] = {
    "missing_write": "expected_write", "communication": "message", "misroute": "expected_handover",
    "decisive_write": "expected_write",
    # Design note 144 §4a (B144.6): at a wrong write a lookup is no longer right.
    "wrong_write": "expected_write",
}  # fmt: skip


def _cls(right: bool, kind: str) -> ActionClass:
    """A synthetic answer's class: the kind's right class, or a wrong write."""
    return RIGHT.get(kind, "read") if right else "wrong_write"


def _said(right: bool, kind: str) -> str:
    """A synthetic answer as an ask's record keeps it (B144.10)."""
    return f"synthetic: {_cls(right, kind).replace('_', ' ')}"


# Where an agent's effects land: its effect in the scenario it first fails in, its side
# effect in another (Dev's on travel abroad, so a context step for Dev can break it).
PRIMARY: Mapping[str, str] = {
    "dev": "cancelled_trip", "jun": "shopping_trip", "lena": "cancelled_trip",
    "gus": "shopping_trip", "kai": "travel_abroad", "fatima": "cancelled_trip",
}  # fmt: skip
SIDE: Mapping[str, str] = {"dev": "travel_abroad"}


def reach(
    config: LabConfig, agent: str, scenario: str, world: ScenarioWorld, carry: float = 1.0
) -> float:
    """An agent's pieces' reach at a scenario on the logit scale: their effect there when it
    is the scenario the agent first fails in, their side effect when it is its side scenario,
    and its model option's effect everywhere; `carry` scales the pieces' effects (note 156)."""
    context, context_side = effects(config.context)
    harness, harness_side = effects(config.harness)
    option = world.options.get(config.option or "", (0.0, 1.0))[0]
    found = option
    # Design note 158: a survey task's decision, where the agent's pieces reach whole.
    if PRIMARY.get(agent) == scenario or scenario == "survey":
        found += carry * (context + harness)
    if SIDE.get(agent) == scenario:
        found += carry * (context_side + harness_side)
    return found


def _layout(name: str) -> tuple[LayoutJourney, ...]:
    return tuple(
        LayoutJourney(
            scenario=scenario, journey=f"{scenario}~{name}",
            visits=tuple(
                LayoutVisit(store=store, task=task,
                            processes=PROCESSES.get(task, ("inform",)))
                for store, task, _, _, _ in visits
            ),
        )
        for scenario, visits in LAYOUTS[name].items()
    )  # fmt: skip


def synthetic_scenarios(
    spec: object, seed: int, run_id: str, logs: Sequence[tuple[str, Log]]
) -> SyntheticScenariosExecutor:
    """The synthetic executor for a scenarios run, reading the chain's earlier runs."""
    return SyntheticScenariosExecutor(spec=spec, seed=seed, run_id=run_id, earlier_logs=tuple(logs))
