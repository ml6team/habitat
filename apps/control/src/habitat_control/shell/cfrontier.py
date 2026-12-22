"""The configuration frontier over the services (design note 123): one run per seed,
`exp-<name>-cfrontier-s<seed>` (a synthetic world's: `sim-<name>-cf-s<seed>`), an experiment's
quarantined run (note 025). The runner reads its log before every step and asks
`habitat_core.cfrontier.next_step` what to do, so a run started again resumes after its last
recorded step (B123.12):

- **Register** before any episode; a resumed run whose registration changed is refused,
  naming what changed (B123.4).
- **Tune** each arm from the same start, with the arm's option: the run's active context and
  harness are set to the start, a context round runs, its result becomes active, a harness
  round runs from it (note 123 §3). Rounds propose; they promote nothing live, so the tuned
  configuration is recorded as `ArmTuned`. A tuning the agent's budget cannot hold is
  recorded as not tuned.
- **Play** a block: every running configuration on each of the block's tasks, as held-out
  episodes in the backends' slots, quarantined (note 109's amendment); under a crossed pool
  each task on its drawn member (note 122 §2), while tuning rounds keep the profile's own
  customer route. Then `decide_block`
  stops the configurations off the frontier. A block the agent's budget cannot hold ends its
  evaluation.
- **Claim**: the report, `<run>/configuration-frontier/report.md`, with one SVG per agent.

Two executors: `SyntheticCfExecutor` plays a seeded synthetic world in seconds, for nothing;
`StackCfExecutor` plays real episodes and rounds through the services. Version 2 plugins from
the workshop are not searched here (`coding=False`): a tuned harness is configuration only
until the evaluation reads plugin standings across the arms' rounds.
"""

import dataclasses
import math
import re
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Protocol, cast

import httpx
import yaml
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.cfrontier import (
    CfSpec,
    CfState,
    Claim,
    Done,
    Play,
    Register,
    Tune,
    cfrontier_problems,
    cfrontier_run_name,
    configuration,
    decide_block,
    fold_cfrontier,
    load_cfrontier_spec,
    next_step,
    parse_key,
    plays_of,
    register,
    tuning_start,
)
from habitat_core.cfrontier_report import CfReport, chart_files, render_cfrontier
from habitat_core.cfrontier_types import CfPlay, RegisteredAgent
from habitat_core.context import AgentContext, context_id
from habitat_core.draws import uniform
from habitat_core.events import (
    ArmTuned,
    ConfigurationBlockPlayed,
    ConfigurationFrontierClaimed,
    ConfigurationFrontierRegistered,
    EvaluationEnded,
    Payload,
)
from habitat_core.harness import HarnessProfile, profile_id
from habitat_core.improvers import GepaConfig, OptimizeAnythingConfig
from habitat_core.lab_types import LabConfig
from habitat_core.model_arms import resolve_choices
from habitat_core.prices import equivalent_price
from habitat_core.problems import Problems
from habitat_core.registry import active_artefact
from habitat_core.simulators import customers_problems
from habitat_core.splits import SplitLock
from habitat_core.workspace import ModelsManifest

from habitat_control.core.registry import seed_promotion_of
from habitat_control.shell.artefacts import get_context, get_profile
from habitat_control.shell.pacing import Claim as SlotClaim
from habitat_control.shell.pacing import episode_claim, run_paced, slot_pools
from habitat_control.shell.retry import retrying
from habitat_control.shell.runner import (
    SYSTEM,
    EpisodeError,
    Settings,
    artefact_store,
    ensure_run,
    event_store,
    manifest,
    registry_of,
    resolve_context,
    resolve_harness,
    run_episode,
    store_context,
    store_profile,
)
from habitat_control.shell.services import Registry

EXPERIMENTS: Final = "experiments"
REPORT_DIR: Final = "configuration-frontier"
TIE_SAVING: Final = 0.1
VERDICTS: Final = {"pass": True, "fail": False, "tamper": False}
Progress = Callable[[str], None]


def _silent(_: str) -> None:
    pass


def _now() -> datetime:
    return datetime.now(UTC)


class CfRefusedError(Exception):
    """The run will not start or resume: its spec, the workspace or its registration."""


@dataclass(frozen=True, slots=True)
class LoadedCf:
    name: str
    spec: CfSpec
    digest: str


def spec_path(settings: Settings, name: str) -> Path:
    return settings.root / settings.workspace.habitat.constitution / EXPERIMENTS / f"{name}.yaml"


def load_cfrontier(
    path: Path, name: str, *, models: ModelsManifest, profile: str | None
) -> LoadedCf | Problems:
    """The file's models and reasoning levels resolved on the run's profile (note 123 §1), then
    its structure checked (B123.3) and its customer pool against the profile (B122.1)."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    file = f"{EXPERIMENTS}/{name}.yaml"
    resolved = resolve_choices(data, models, profile, file)
    if isinstance(resolved, tuple):
        return resolved
    found = load_cfrontier_spec(resolved.data, file)
    if isinstance(found, tuple):
        return found
    pool = customers_problems(found.customers, models, found.profile, file)
    if pool:
        return pool
    digest = "sha256:" + sha256_hex(canonical_json(found.model_dump(mode="json")))
    return LoadedCf(name=name, spec=found, digest=digest)


# --- Executors ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Tuned:
    config: LabConfig | None
    note: str
    episodes: int
    tokens: int


class Executor(Protocol):
    run_id: str
    synthetic: bool

    def start(self, agent: str) -> LabConfig: ...

    def held_out(self, agent: str, department: str) -> tuple[str, ...]: ...

    def tune(self, agent: RegisteredAgent, arm: int, start: LabConfig) -> Tuned: ...

    def play(
        self,
        agent: RegisteredAgent,
        block: int,
        configs: Mapping[str, LabConfig],
        tasks: Sequence[str],
    ) -> tuple[CfPlay, ...]: ...


@dataclass
class SyntheticCfExecutor:
    """A seeded world: an arm's success and cost follow from its model's name, tuning adds a
    gain that shrinks with the model's size, and under a pool each member shifts success a
    little (the pool's first member up, the others down). For plumbing and the report, never
    for the post."""

    run_id: str
    seed: int
    synthetic: bool = True

    @staticmethod
    def size(model: str) -> float:
        """Billions of parameters from the model's name (`qwen3.5:4b-16k`, `qwen3.5-35b-a3b`):
        the first number followed by `b`; 4 when none."""
        found = re.search(r"(\d+(?:\.\d+)?)b", model.split(":")[-1])
        return float(found.group(1)) if found else 4.0

    def start(self, agent: str) -> LabConfig:
        return LabConfig(context=f"synthetic:context:{agent}")

    def held_out(self, agent: str, department: str) -> tuple[str, ...]:
        del agent, department
        return tuple(str(n) for n in range(30))

    def tune(self, agent: RegisteredAgent, arm: int, start: LabConfig) -> Tuned:
        del agent
        tuned = start.model_copy(update={"context": f"{start.context}:tuned:{arm}"})
        return Tuned(config=tuned, note="", episodes=16, tokens=16 * 40_000)

    def play(
        self,
        agent: RegisteredAgent,
        block: int,
        configs: Mapping[str, LabConfig],
        tasks: Sequence[str],
    ) -> tuple[CfPlay, ...]:
        plays: list[CfPlay] = []
        for key in configs:
            _, arm, tuned = parse_key(key)
            size = self.size(agent.arms[arm].model)
            gain = 0.3 / math.sqrt(size) if tuned else 0.0
            rate = min(0.95, 0.25 + 0.12 * math.log2(1 + size) + gain)
            pool = sorted(set(agent.members))
            for task in tasks:
                member = agent.member(task)
                shift = 0.0 if member is None else (0.05 if member == pool[0] else -0.05)
                passed = uniform(self.seed, "cf-task", agent.agent, task) < rate + shift
                tokens = int(40_000 * (1 + 0.1 * uniform(self.seed, "cf-tokens", key, task)))
                plays.append(
                    CfPlay(
                        config=key, task_id=task, episode=f"{key}-{task}", passed=passed,
                        input_tokens=tokens, output_tokens=tokens // 50, cached_input_tokens=0,
                        usd=round(tokens * size * 2e-8, 6), seconds=size * 2.0, member=member,
                    )
                )  # fmt: skip
        del block
        return tuple(plays)


@dataclass(frozen=True, slots=True)
class Learners:
    context: Callable[[str], Callable[..., object]]
    harness: Callable[[str], Callable[..., object]]


@dataclass
class StackCfExecutor:
    """Real rounds and episodes through the services, in the run's quarantined log."""

    settings: Settings
    services: Registry
    run_id: str
    seed: int
    learners: Learners | None = None
    client: Callable[[], httpx.Client] | None = None
    progress: Progress = _silent
    closing: threading.Event | None = None
    synthetic: bool = False

    def start(self, agent: str) -> LabConfig:
        """The agent's start, the context and the harness each (note 123's amendment): the
        workspace run's active one, read and never written; otherwise the harness's defaults,
        seeded and promoted in the frontier's own run, as a first episode seeds them."""
        settings = self.settings
        found = registry_of(event_store(settings, settings.workspace.habitat.name))
        context = active_artefact(found, agent, "context")
        harness = active_artefact(found, agent, "harness")
        if context is not None and harness is not None:
            return LabConfig(context=context, harness=harness)
        store = ensure_run(settings, self.run_id, self.seed)
        connect = self.client or (lambda: httpx.Client(timeout=httpx.Timeout(600, connect=10)))

        def seeded() -> tuple[AgentContext | None, HarnessProfile | None]:
            with connect() as http:
                own = resolve_context(settings, self.services, store, agent, http)
                profile = resolve_harness(settings, self.services, store, agent, http)
            return own, profile

        try:
            own, profile = retrying(seeded, notify=self.progress)
        except EpisodeError as error:
            raise CfRefusedError(
                f"{agent}'s start: no active configuration in the workspace run, and its "
                f"harness {manifest(settings, agent).harness} gave no defaults ({error})"
            ) from error
        if own is None or profile is None:
            raise CfRefusedError(f"{agent} is not an agent with a context and a harness")
        return LabConfig(context=context or context_id(own), harness=harness or profile_id(profile))

    def held_out(self, agent: str, department: str) -> tuple[str, ...]:
        del agent
        folder = self.settings.root / self.settings.workspace.habitat.constitution
        lock = SplitLock.model_validate_json((folder / "splits.lock.json").read_text("utf-8"))
        entry = lock.departments.get(department)
        if entry is None or not entry.evaluation:
            raise CfRefusedError(f"{department} has no evaluation split (note 104)")
        return entry.evaluation

    def _seeded(self, run_id: str, agent: str, context: str, harness: str | None) -> None:
        """A round's own run, its seeds exactly the configuration it starts from: only a seed
        is promoted without a gate (the store's rule), so each round gets a fresh run."""
        store = ensure_run(self.settings, run_id, self.seed)
        found = registry_of(store)
        artefacts = artefact_store(self.settings)
        if active_artefact(found, agent, "context") is None:
            store_context(self.settings, store, get_context(artefacts, context))
            store.append(seed_promotion_of(agent, "context", context), SYSTEM, _now())
        if harness is not None and active_artefact(found, agent, "harness") is None:
            store_profile(self.settings, store, get_profile(artefacts, harness))
            store.append(seed_promotion_of(agent, "harness", harness), SYSTEM, _now())

    def tune(self, agent: RegisteredAgent, arm: int, start: LabConfig) -> Tuned:
        """The arm's context round from the start, then its harness round from the round's
        result, each in a run of its own (`<run>-<agent>-a<arm>-context`, `-harness`) seeded
        with what it starts from; both on the arm's option."""
        from habitat_control.shell.improve import improve_context, improve_harness

        if self.learners is None:
            raise CfRefusedError("no learner to run the tuning rounds")
        name, tuning, option = agent.agent, agent.tuning, start.option
        context, harness, episodes = start.context, start.harness, 0
        notes: list[str] = []
        runs: list[str] = []
        if tuning.context is not None:
            round_ = tuning.context
            run_id = f"{self.run_id}-{name}-a{arm}-context"
            runs.append(run_id)
            self._seeded(run_id, name, context, harness)
            done = improve_context(
                self.settings, self.services, agent=name, run_id=run_id,
                learner=self.learners.context(f"cf-{name}-a{arm}-context"),  # type: ignore[arg-type]
                budget=round_.episodes, validation_limit=round_.validation_limit,
                seed=self.seed * 1000 + arm, round_id=f"cf-{name}-a{arm}-context",
                client=self.client, progress=self.progress, closing=self.closing,
                model_option=option, search="context",
                config=GepaConfig(
                    minibatch=round_.minibatch, validation_limit=round_.validation_limit,
                    tie_saving=TIE_SAVING,
                ),
            )  # fmt: skip
            episodes += done.episodes
            if done.best is not None:
                context = done.best
            else:
                notes.append("the context round found nothing better")
        if tuning.harness is not None:
            round_ = tuning.harness
            run_id = f"{self.run_id}-{name}-a{arm}-harness"
            runs.append(run_id)
            self._seeded(run_id, name, context, harness)
            done = improve_harness(
                self.settings, self.services, agent=name, run_id=run_id,
                learner=self.learners.harness(f"cf-{name}-a{arm}-harness"),  # type: ignore[arg-type]
                budget=round_.episodes, validation_limit=round_.validation_limit,
                seed=self.seed * 1000 + arm, round_id=f"cf-{name}-a{arm}-harness",
                client=self.client, progress=self.progress, closing=self.closing,
                model_option=option, coding=False,
                config=OptimizeAnythingConfig(
                    minibatch=round_.minibatch, validation_limit=round_.validation_limit,
                    tie_saving=TIE_SAVING,
                ),
            )  # fmt: skip
            episodes += done.episodes
            if done.best is not None:
                harness = done.best
            else:
                notes.append("the harness round found nothing better")
        tokens = sum(run_tokens(self.settings, r) for r in runs)
        changed = (context, harness) != (start.context, start.harness)
        tuned = start.model_copy(update={"context": context, "harness": harness})
        return Tuned(
            config=tuned if changed else None, note="; ".join(notes), episodes=episodes,
            tokens=tokens,
        )  # fmt: skip

    def play(
        self,
        agent: RegisteredAgent,
        block: int,
        configs: Mapping[str, LabConfig],
        tasks: Sequence[str],
    ) -> tuple[CfPlay, ...]:
        settings = self.settings
        artefacts = artefact_store(settings)
        items = [(key, task) for key in configs for task in tasks]

        def one(item: tuple[str, str]) -> tuple[CfPlay, int, int]:
            key, task = item
            config = configs[key]
            self.progress(f"block {block}: {key} on {agent.department} {task}")
            done = retrying(
                lambda: run_episode(
                    settings, self.services, department=agent.department, task_id=task,
                    agent=agent.agent, seed=self.seed, run_id=self.run_id, client=self.client,
                    context=get_context(artefacts, config.context),
                    profile=get_profile(artefacts, config.harness) if config.harness else None,
                    model_option=config.option, held_out=True, quarantined=True,
                    with_baselines=False, meter_work=f"cf-{agent.agent}-evaluation",
                    episode_id=f"cf-{block}-" + uuid.uuid4().hex[:12],
                    customer_member=agent.member(task),
                ),
                notify=self.progress,
            )  # fmt: skip
            summary = done.summary
            usage = summary.usage if summary else ()
            prices = [equivalent_price(settings.workspace, settings.profile, u) for u in usage]
            usd = (
                round(sum(p for p in prices if p is not None), 6)
                if prices and all(p is not None for p in prices)
                else None
            )
            customer = done.record.customer_usage
            play = CfPlay(
                config=key, task_id=task, episode=done.episode_id,
                passed=VERDICTS.get(done.report.outcome),
                input_tokens=sum(u.input_tokens for u in usage),
                output_tokens=sum(u.output_tokens for u in usage),
                cached_input_tokens=sum(u.cached_input_tokens for u in usage),
                usd=usd, seconds=round(sum(sum(u.latencies) for u in usage), 3),
                other_tokens=(customer.input_tokens + customer.output_tokens) if customer else 0,
                member=agent.member(task),
            )  # fmt: skip
            return play, sum(u.calls for u in usage), sum(u.throttled or 0 for u in usage)

        def claim(item: tuple[str, str]) -> SlotClaim:
            key, task = item
            return episode_claim(
                settings.workspace, settings.profile, agent.agent,
                option=configs[key].option, member=agent.member(task),
            )  # fmt: skip

        return tuple(run_paced(items, one, slot_pools(settings.workspace), claim))


def run_tokens(settings: Settings, run_id: str) -> int:
    """Every token of a run's completed episodes, every role counted."""
    from habitat_core.events import EpisodeCompleted

    return sum(
        e.payload.usage.tokens
        for e in event_store(settings, run_id).read()
        if isinstance(e.payload, EpisodeCompleted) and e.payload.usage is not None
    )


# --- The runner -----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CfResult:
    run: str
    report: CfReport
    path: Path
    state: CfState


def _leaves(value: object, path: str = "") -> dict[str, object]:
    found: dict[str, object] = {}
    if isinstance(value, dict):
        for key, item in cast(dict[str, object], value).items():
            found |= _leaves(item, f"{path}.{key}" if path else key)
        return found
    if isinstance(value, list):
        for index, item in enumerate(cast(list[object], value)):
            found |= _leaves(item, f"{path}.{index}")
        return found
    return {path: value}


def _changed(
    old: ConfigurationFrontierRegistered, new: ConfigurationFrontierRegistered
) -> list[str]:
    a, b = _leaves(old.model_dump(mode="json")), _leaves(new.model_dump(mode="json"))
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def _spent(state: CfState, agent: str) -> int:
    tuning = sum(t.tokens for t in state.tuned if t.agent == agent)
    plays = [p for ps in plays_of(state, agent).values() for p in ps]
    return tuning + sum(p.input_tokens + p.output_tokens + p.other_tokens for p in plays)


def _episode_tokens(state: CfState, agent: str, prior: int) -> int:
    plays = [p for ps in plays_of(state, agent).values() for p in ps]
    if not plays:
        return prior
    return max(
        1, sum(p.input_tokens + p.output_tokens + p.other_tokens for p in plays) // len(plays)
    )


def _cap(registration: ConfigurationFrontierRegistered, agent: RegisteredAgent) -> int:
    return int(registration.budget_tokens * agent.budget_share * (1 - registration.reserve_share))


def run_cfrontier(
    settings: Settings,
    loaded: LoadedCf,
    seed: int,
    executor: Executor,
    *,
    progress: Progress = _silent,
) -> CfResult:
    spec = loaded.spec
    problems = cfrontier_problems(
        spec, f"{EXPERIMENTS}/{loaded.name}.yaml",
        agents={a.id: a for a in settings.workspace.agents},
    )  # fmt: skip
    if problems:
        raise CfRefusedError("\n".join(p.render() for p in problems))
    store = ensure_run(settings, executor.run_id, seed)

    def append(payload: Payload) -> None:
        store.append(payload, SYSTEM, _now())

    expected = register(
        spec, experiment=loaded.name, seed=seed, spec_digest=loaded.digest,
        starts={a.agent: executor.start(a.agent) for a in spec.agents},
        held_out={a.agent: executor.held_out(a.agent, a.department) for a in spec.agents},
    )  # fmt: skip
    while True:
        state = fold_cfrontier(store.read())
        if state.registration is not None:
            changed = _changed(state.registration, expected)
            if changed:
                raise CfRefusedError(
                    f"the run {executor.run_id} was registered differently: "
                    + ", ".join(changed[:8])
                    + "; start a new run (a new seed or experiment name)"
                )
        step = next_step(state)
        match step:
            case Register():
                append(expected)
                progress(f"registered {executor.run_id}")
            case Tune(agent=name, arm=arm):
                registered = state.agent(name)
                start = tuning_start(registered, arm)
                rounds = [r for r in (registered.tuning.context, registered.tuning.harness) if r]
                estimate = sum(r.episodes for r in rounds) * _episode_tokens(
                    state, name, spec.priors.episode_tokens
                )
                if _spent(state, name) + estimate > _cap(state.registration, registered):  # type: ignore[arg-type]
                    append(
                        ArmTuned(
                            agent=name, arm=arm, tuned=None, episodes=0, tokens=0,
                            note="not tuned: the agent's budget cannot hold the rounds",
                        )
                    )  # fmt: skip
                    continue
                progress(f"tuning {name}'s arm {arm} ({registered.arms[arm].model})")
                done = executor.tune(registered, arm, start)
                append(
                    ArmTuned(
                        agent=name, arm=arm, tuned=done.config, note=done.note,
                        episodes=done.episodes, tokens=done.tokens,
                    )
                )  # fmt: skip
            case Play(agent=name, block=block, configs=keys, tasks=tasks):
                registered = state.agent(name)
                estimate = (
                    len(keys)
                    * len(tasks)
                    * _episode_tokens(state, name, spec.priors.episode_tokens)
                )
                if _spent(state, name) + estimate > _cap(state.registration, registered):  # type: ignore[arg-type]
                    append(EvaluationEnded(agent=name, why="budget"))
                    continue
                configs = {key: configuration(state, key) for key in keys}
                progress(f"{name}: block {block}, {len(keys)} configurations x {len(tasks)} tasks")
                plays = executor.play(registered, block, configs, tasks)
                append(ConfigurationBlockPlayed(agent=name, block=block, plays=plays))
                after = fold_cfrontier(store.read())
                for stop in decide_block(after, name, block, seed=seed):
                    append(stop)
            case Claim():
                append(ConfigurationFrontierClaimed(agents=tuple(a.agent for a in spec.agents)))
            case Done():
                break
    state = fold_cfrontier(store.read())
    report = render_cfrontier(
        state, experiment=loaded.name, run=executor.run_id,
        prices_date=settings.workspace.prices.retrieved if settings.workspace.prices else None,
        seed=seed,
    )  # fmt: skip
    folder = settings.data_dir / executor.run_id / REPORT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "report.md"
    path.write_text(report.markdown, encoding="utf-8")
    for name, svg in chart_files(report).items():
        (folder / name).write_text(svg, encoding="utf-8")
    return CfResult(run=executor.run_id, report=report, path=path, state=state)


def stack_executor(
    settings: Settings,
    services: Registry,
    loaded: LoadedCf,
    seed: int,
    *,
    learners: Learners | None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
    closing: threading.Event | None = None,
) -> StackCfExecutor:
    return StackCfExecutor(
        settings=dataclasses.replace(settings, judges=None), services=services,
        run_id=cfrontier_run_name(loaded.name, seed), seed=seed, learners=learners,
        client=client, progress=progress, closing=closing,
    )  # fmt: skip
