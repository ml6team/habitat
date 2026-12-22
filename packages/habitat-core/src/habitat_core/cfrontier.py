"""The configuration frontier (design note 123): its spec, the run's steps and its statistics.
Pure.

`constitution/experiments/<name>.yaml` with `kind: configuration_frontier` sets what a run
shares at the top (profile, cost axis, budget, statistics, seeds, the customer simulator) and
one entry per agent under test (department, held-out tasks, budget share, modules, arms,
tuning). Its models and reasoning levels are resolved to arms by `habitat_core.model_arms`
before it is parsed here.

A run reads its log before every step and asks `next_step` what to do:

1. **Register** (`ConfigurationFrontierRegistered`) before any episode.
2. **Tune** each agent's arms in order, each from the same start with the arm's option
   (`ArmTuned`).
3. **Play** each agent's held-out tasks in blocks: every running configuration (each arm plain
   and tuned) plays each task of the block once (`ConfigurationBlockPlayed`); after a block,
   `decide_block` stops the configurations off the frontier (`ConfigurationStopped`). An agent's
   evaluation ends at its cap, with one configuration left, or on its budget
   (`EvaluationEnded`).
4. **Claim** (`ConfigurationFrontierClaimed`); the report is `habitat_core.cfrontier_report`.

The statistics are per agent and never pooled across agents (note 123 §5).
"""

import math
import random
import statistics
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .cfrontier_types import CfPlay, CfStatistics, RegisteredAgent, Tuning
from .comparison import CheaperClaim, as_good_cheaper, tango_lower
from .domain import Value
from .draws import uniform
from .events import (
    ArmTuned,
    ConfigurationBlockPlayed,
    ConfigurationFrontierClaimed,
    ConfigurationFrontierRegistered,
    ConfigurationStopped,
    Envelope,
    EvaluationEnded,
)
from .frontier import ArmRecord, TaskOutcome, frontier_probability
from .lab_types import LabConfig
from .model_arms import ResolvedArm
from .problems import Problem, Problems
from .simulators import Customers, draw_digest, draw_members
from .workspace import AgentManifest

CFRONTIER_ARM: Final = "cfrontier"
SHARE_TOLERANCE: Final = 1e-6
BOOTSTRAP: Final = 2000
COST_FLOOR: Final = 1e-9

# --- The spec -------------------------------------------------------------------------------


class CfBudget(Value):
    """The run's cap in tokens, every role counted; `reserve_share` is kept for re-running
    infrastructure failures."""

    tokens: int = Field(ge=1)
    reserve_share: float = Field(default=0.1, ge=0, lt=1)


class CfHeldOut(Value):
    split: Literal["evaluation"] = "evaluation"
    limit: int | None = Field(default=None, ge=1)


class CfPriors(Value):
    """An episode's tokens, every role counted, before the run has measured one."""

    episode_tokens: int = Field(default=150_000, ge=1)


class CfAgent(Value):
    """One agent under test (decision 28)."""

    agent: str
    department: str
    held_out: CfHeldOut = CfHeldOut()
    budget_share: float = Field(gt=0, le=1)
    modules: tuple[str, ...] = Field(min_length=1)
    arms: tuple[ResolvedArm, ...] = Field(min_length=1)
    tuning: Tuning

    @model_validator(mode="after")
    def _baseline_first(self) -> Self:
        if self.arms[0].option is not None:
            raise ValueError("the first arm is the baseline, on the profile's own route")
        return self


class CfSpec(Value):
    """`constitution/experiments/<name>.yaml` with `kind: configuration_frontier`."""

    version: Literal[0]
    kind: Literal["configuration_frontier"]
    profile: str
    cost_axis: Literal["tokens_priced_as_hosted"] = "tokens_priced_as_hosted"
    budget: CfBudget
    statistics: CfStatistics = CfStatistics()
    seeds: tuple[int, ...] = Field(default=(0,), min_length=1)
    dev: bool = False
    customers: Customers = Customers()
    priors: CfPriors = CfPriors()
    agents: tuple[CfAgent, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _agents(self) -> Self:
        names = [a.agent for a in self.agents]
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"an agent is listed once; {', '.join(twice)} is listed twice")
        total = sum(a.budget_share for a in self.agents)
        if abs(total - 1) > SHARE_TOLERANCE:
            raise ValueError(f"the agents' budget_share values sum to {total:g}, not 1")
        if len(set(self.seeds)) != len(self.seeds):
            raise ValueError("a seed is named once")
        return self


def load_cfrontier_spec(data: object, file: str) -> CfSpec | Problems:
    """The spec (its arms already resolved), or every structural problem naming its field."""
    try:
        return CfSpec.model_validate(data)
    except ValidationError as error:
        return tuple(
            Problem(
                code="invalid_experiment",
                message=item["msg"],
                file=file,
                path=".".join(str(part) for part in item["loc"]) or None,
            )
            for item in error.errors(include_input=False, include_url=False)
        )


def cfrontier_problems(spec: CfSpec, file: str, *, agents: Mapping[str, AgentManifest]) -> Problems:
    """B123.3 against the workspace: an agent it lacks, a department without the agent's
    badge, a module the agent lacks."""
    found: list[Problem] = []
    for index, entry in enumerate(spec.agents):
        where = f"agents.{index}"
        agent = agents.get(entry.agent)
        if agent is None:
            found.append(
                Problem(
                    code="invalid_experiment", message=f"no agent {entry.agent!r}", file=file,
                    path=f"{where}.agent",
                )
            )  # fmt: skip
            continue
        if entry.department not in agent.badges:
            found.append(
                Problem(
                    code="invalid_experiment",
                    message=f"{agent.id} has no badge for {entry.department!r}",
                    file=file, path=f"{where}.department",
                )
            )  # fmt: skip
        missing = [m for m in entry.modules if m not in agent.modules]
        if missing:
            found.append(
                Problem(
                    code="invalid_experiment",
                    message=f"{agent.id} has no module {', '.join(repr(m) for m in missing)}",
                    file=file, path=f"{where}.modules",
                )
            )  # fmt: skip
    return tuple(found)


def cfrontier_run_name(name: str, seed: int, *, simulated: bool = False) -> str:
    return f"sim-{name}-cf-s{seed}" if simulated else f"exp-{name}-{CFRONTIER_ARM}-s{seed}"


# --- Configurations -------------------------------------------------------------------------


def config_key(agent: str, arm: int, tuned: bool) -> str:
    """A configuration's key in the log: the agent, the arm's index, plain or tuned. Reports
    name it by model and reasoning level instead."""
    return f"{agent}:{arm}:{'tuned' if tuned else 'plain'}"


def parse_key(key: str) -> tuple[str, int, bool]:
    agent, arm, kind = key.rsplit(":", 2)
    return agent, int(arm), kind == "tuned"


def configurations(agent: RegisteredAgent) -> tuple[str, ...]:
    """B123.6: every arm plain and tuned, in the arms' order."""
    return tuple(
        config_key(agent.agent, index, tuned)
        for index in range(len(agent.arms))
        for tuned in (False, True)
    )


def tuning_start(agent: RegisteredAgent, arm: int) -> LabConfig:
    """Where an arm's tuning starts, and its plain configuration: the agent's start with the
    arm's option (none: the profile's own route)."""
    return agent.start.model_copy(update={"option": agent.arms[arm].option})


def held_out_order(
    tasks: Sequence[str], *, seed: int, agent: str, limit: int | None, cap: int
) -> tuple[str, ...]:
    """The agent's held-out tasks in the run's seeded order, at most `limit` and `cap`."""
    ordered = sorted(tasks, key=lambda t: (uniform(seed, "cfrontier", agent, t), t))
    most = min(cap, limit) if limit is not None else cap
    return tuple(ordered[:most])


def register(
    spec: CfSpec,
    *,
    experiment: str,
    seed: int,
    spec_digest: str,
    starts: Mapping[str, LabConfig],
    held_out: Mapping[str, Sequence[str]],
) -> ConfigurationFrontierRegistered:
    """The run's registration. Under a crossed pool (note 122 §2) each agent's held-out tasks
    carry their drawn members, a rotation of the pool along the agent's order (the agent is
    the draw's coordinate, so two agents of one department draw apart); every configuration
    of a task meets that member."""
    orders = {
        a.agent: held_out_order(
            held_out[a.agent], seed=seed, agent=a.agent, limit=a.held_out.limit,
            cap=spec.statistics.cap,
        )
        for a in spec.agents
    }  # fmt: skip
    customers = spec.customers
    return ConfigurationFrontierRegistered(
        experiment=experiment,
        seed=seed,
        spec=spec_digest,
        profile=spec.profile,
        dev=spec.dev,
        statistics=spec.statistics,
        budget_tokens=spec.budget.tokens,
        reserve_share=spec.budget.reserve_share,
        agents=tuple(
            RegisteredAgent(
                agent=a.agent,
                department=a.department,
                arms=a.arms,
                tasks=orders[a.agent],
                start=starts[a.agent],
                tuning=a.tuning,
                budget_share=a.budget_share,
                members=draw_members(customers, seed, orders[a.agent], department=a.agent),
            )
            for a in spec.agents
        ),
        customers=customers,
        draw=draw_digest(customers, seed, orders) if customers.pooled else None,
    )


# --- The run's state and its next step ------------------------------------------------------


class CfState(Value):
    registration: ConfigurationFrontierRegistered | None = None
    tuned: tuple[ArmTuned, ...] = ()
    blocks: tuple[ConfigurationBlockPlayed, ...] = ()
    stopped: tuple[ConfigurationStopped, ...] = ()
    ended: tuple[EvaluationEnded, ...] = ()
    claimed: bool = False

    def agent(self, name: str) -> RegisteredAgent:
        assert self.registration is not None
        return next(a for a in self.registration.agents if a.agent == name)

    def tuning_of(self, agent: str, arm: int) -> ArmTuned | None:
        return next((t for t in self.tuned if (t.agent, t.arm) == (agent, arm)), None)

    def blocks_of(self, agent: str) -> tuple[ConfigurationBlockPlayed, ...]:
        return tuple(b for b in self.blocks if b.agent == agent)

    def stopped_of(self, agent: str) -> frozenset[str]:
        return frozenset(s.config for s in self.stopped if s.agent == agent)


def fold_cfrontier(log: Iterable[Envelope]) -> CfState:
    registration: ConfigurationFrontierRegistered | None = None
    tuned: list[ArmTuned] = []
    blocks: list[ConfigurationBlockPlayed] = []
    stopped: list[ConfigurationStopped] = []
    ended: list[EvaluationEnded] = []
    claimed = False
    for envelope in log:
        match envelope.payload:
            case ConfigurationFrontierRegistered() as p:
                registration = registration or p
            case ArmTuned() as p:
                tuned.append(p)
            case ConfigurationBlockPlayed() as p:
                blocks.append(p)
            case ConfigurationStopped() as p:
                stopped.append(p)
            case EvaluationEnded() as p:
                ended.append(p)
            case ConfigurationFrontierClaimed():
                claimed = True
            case _:
                pass
    return CfState(
        registration=registration, tuned=tuple(tuned), blocks=tuple(blocks),
        stopped=tuple(stopped), ended=tuple(ended), claimed=claimed,
    )  # fmt: skip


class Register(Value):
    kind: Literal["register"] = "register"


class Tune(Value):
    kind: Literal["tune"] = "tune"
    agent: str
    arm: int


class Play(Value):
    kind: Literal["play"] = "play"
    agent: str
    block: int
    configs: tuple[str, ...]
    tasks: tuple[str, ...]


class Claim(Value):
    kind: Literal["claim"] = "claim"


class Done(Value):
    kind: Literal["done"] = "done"


Step = Register | Tune | Play | Claim | Done


def running(state: CfState, agent: RegisteredAgent) -> tuple[str, ...]:
    stopped = state.stopped_of(agent.agent)
    return tuple(c for c in configurations(agent) if c not in stopped)


def block_tasks(agent: RegisteredAgent, block: int, size: int) -> tuple[str, ...]:
    return agent.tasks[(block - 1) * size : block * size]


def _next_play(state: CfState, agent: RegisteredAgent, size: int) -> Play | None:
    if any(e.agent == agent.agent for e in state.ended):
        return None
    configs = running(state, agent)
    played = len(state.blocks_of(agent.agent))
    if played and len(configs) < 2:
        return None
    tasks = block_tasks(agent, played + 1, size)
    if not tasks:
        return None
    return Play(agent=agent.agent, block=played + 1, configs=configs, tasks=tasks)


def next_step(state: CfState) -> Step:
    """What the run does next, from its log alone, so a run started again resumes after its
    last recorded step (B123.12)."""
    registration = state.registration
    if registration is None:
        return Register()
    for agent in registration.agents:
        for index in range(len(agent.arms)):
            if state.tuning_of(agent.agent, index) is None:
                return Tune(agent=agent.agent, arm=index)
    for agent in registration.agents:
        found = _next_play(state, agent, registration.statistics.block)
        if found is not None:
            return found
    return Done() if state.claimed else Claim()


def configuration(state: CfState, key: str) -> LabConfig:
    """A configuration's artefacts: the plain arm's start, or the tuned arm's result (the plain
    configuration when no round found anything better)."""
    agent, arm, tuned = parse_key(key)
    registered = state.agent(agent)
    plain = tuning_start(registered, arm)
    if not tuned:
        return plain
    found = state.tuning_of(agent, arm)
    return found.tuned if found is not None and found.tuned is not None else plain


# --- Outcomes and futility ------------------------------------------------------------------


def plays_of(state: CfState, agent: str) -> dict[str, list[CfPlay]]:
    found: dict[str, list[CfPlay]] = {}
    for block in state.blocks_of(agent):
        for play in block.plays:
            found.setdefault(play.config, []).append(play)
    return found


def outcomes_of(plays: Iterable[CfPlay]) -> list[TaskOutcome]:
    """Graded plays as task outcomes; an ungradable play counts nothing, an unpriced one costs
    its tokens at zero."""
    return [
        TaskOutcome(task=p.task_id, passed=p.passed, cost=p.usd or 0.0)
        for p in plays
        if p.passed is not None
    ]


def decide_block(
    state: CfState, agent: str, block: int, *, seed: int
) -> tuple[ConfigurationStopped, ...]:
    """B123.7: after a block, the running configurations whose probability of lying on the
    agent's frontier is below the futility threshold stop; at least one always runs on."""
    registration = state.registration
    assert registration is not None
    rule = registration.statistics
    registered = state.agent(agent)
    keys = running(state, registered)
    found = plays_of(state, agent)
    records = [
        ArmRecord(arm=key, outcomes=tuple(outcomes_of(found.get(key, ()))))
        for key in keys
        if outcomes_of(found.get(key, ()))
    ]
    if len(records) < 2:
        return ()
    probability = frontier_probability(records, seed=seed, samples=rule.samples)
    best = max(records, key=lambda r: probability[r.arm]).arm
    return tuple(
        ConfigurationStopped(agent=agent, config=r.arm, block=block, probability=probability[r.arm])
        for r in records
        if probability[r.arm] < rule.futility and r.arm != best
    )


# --- Statistics (note 123 §5) ---------------------------------------------------------------


def _paired(
    a: Sequence[TaskOutcome], b: Sequence[TaskOutcome]
) -> list[tuple[TaskOutcome, TaskOutcome]]:
    other = {o.task: o for o in b}
    return [(o, other[o.task]) for o in a if o.task in other]


class Effect(Value):
    """A paired success difference (second minus first): discordant counts, the estimate and
    Tango's two-sided 95% interval; and the change in mean cost on the same tasks."""

    wins: int
    losses: int
    tasks: int
    estimate: float
    low: float
    high: float
    cost_change: float


def tuning_effect(plain: Sequence[TaskOutcome], tuned: Sequence[TaskOutcome]) -> Effect:
    """B123.10: what tuning bought an arm, on the tasks both played."""
    pairs = _paired(plain, tuned)
    wins = sum(1 for p, t in pairs if t.passed and not p.passed)
    losses = sum(1 for p, t in pairs if p.passed and not t.passed)
    n = len(pairs)
    if n == 0:
        return Effect(wins=0, losses=0, tasks=0, estimate=0, low=-1, high=1, cost_change=0)
    return Effect(
        wins=wins,
        losses=losses,
        tasks=n,
        estimate=(wins - losses) / n,
        low=tango_lower(wins, losses, n, 0.025),
        high=-tango_lower(losses, wins, n, 0.025),
        cost_change=statistics.fmean(t.cost - p.cost for p, t in pairs),
    )


class Interaction(Value):
    """The model x tuning interaction: the first arm's tuning gain minus the second's, on the
    tasks all four configurations played, with a seeded bootstrap 95% interval over tasks."""

    estimate: float
    low: float
    high: float
    tasks: int


def interaction(
    plain_a: Sequence[TaskOutcome],
    tuned_a: Sequence[TaskOutcome],
    plain_b: Sequence[TaskOutcome],
    tuned_b: Sequence[TaskOutcome],
    *,
    seed: int,
) -> Interaction:
    maps = [{o.task: o.passed for o in side} for side in (plain_a, tuned_a, plain_b, tuned_b)]
    tasks = [t for t in maps[0] if all(t in m for m in maps[1:])]
    diffs = [
        (int(maps[1][t]) - int(maps[0][t])) - (int(maps[3][t]) - int(maps[2][t])) for t in tasks
    ]
    if not diffs:
        return Interaction(estimate=0, low=-2, high=2, tasks=0)
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choice(diffs) for _ in diffs) for _ in range(BOOTSTRAP))
    return Interaction(
        estimate=statistics.fmean(diffs),
        low=means[int(0.025 * BOOTSTRAP)],
        high=means[int(0.975 * BOOTSTRAP) - 1],
        tasks=len(diffs),
    )


def substitution(
    cheaper: Sequence[TaskOutcome],
    costlier: Sequence[TaskOutcome],
    *,
    alpha: float,
    margin: float,
    family: int,
) -> CheaperClaim:
    """B123.9: "as good, cheaper" (B105.10) at the agent's Bonferroni share of alpha."""
    pairs = _paired(cheaper, costlier)
    wins = sum(1 for a, b in pairs if a.passed and not b.passed)
    losses = sum(1 for a, b in pairs if b.passed and not a.passed)
    diffs = [
        math.log(max(a.cost, COST_FLOOR)) - math.log(max(b.cost, COST_FLOOR)) for a, b in pairs
    ]
    return as_good_cheaper(
        wins, losses, len(pairs), diffs, margin=margin, alpha=alpha / max(1, family)
    )
