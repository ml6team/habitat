"""`habitat improve meta`: the meta-improver's round and its probe rounds (design note 049).

Control serves the meta-improver a job API with one endpoint, `POST /jobs/meta-evaluations`:
one short object-level round of a config's improver for a probe agent, on one seed, in a
quarantined probe run with its own registry. Control measures the probe from its own
ledger and records it in the workspace run; it records every config the learner proposes.
No active config and no agent's artefact changes here.
"""

import hmac
import secrets
import statistics
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from habitat_core.canonical import canonical_json, sha256_hex
from habitat_core.domain import ModelEndpoint
from habitat_core.events import Actor, EpisodeGraded, ExperimentStarted, Layer, MetaEvaluated
from habitat_core.improver_kinds import ImproverKind
from habitat_core.improvers import (
    GepaConfig,
    ImproverConfig,
    MetaConfig,
    OptimizeAnythingConfig,
    improver_config_id,
    probe_validation_limit,
)
from habitat_core.learning import (
    MetaEvaluationRequest,
    MetaEvaluationResult,
    MetaRequest,
    MetaResult,
)
from habitat_core.meta import per_100, probe_gain
from habitat_core.registry import Registry as RegistryState
from habitat_core.registry import active_artefact, registry
from pydantic import JsonValue

from habitat_control.core.registry import artefact_registration, seed_promotion_of
from habitat_control.shell.gate import envelope_policy
from habitat_control.shell.improve import (
    ContextLearner,
    HarnessLearner,
    improve_context,
    improve_harness,
    learn_subprocess,
    round_name,
)
from habitat_control.shell.improvers import (
    check_round,
    envelope_problems,
    propose_config,
    resolve_config,
    round_caps,
    store_config,
)
from habitat_control.shell.jobs import serving
from habitat_control.shell.runner import (
    EpisodeError,
    Settings,
    ensure_run,
    manifest,
    resolve,
)
from habitat_control.shell.services import Registry

MetaLearner = Callable[[MetaRequest, str], MetaResult]
Progress = Callable[[str], None]
SYSTEM = Actor(kind="system", id="control")
META_IMPROVER = "meta"
# The kinds a probe round exists for (note 049); the others have configs and cheap scores.
PROBED: tuple[ImproverKind, ...] = ("gepa", "optimize_anything", "meta")


def _silent(_: str) -> None:
    return None


@dataclass(frozen=True, slots=True)
class Learners:
    """The learners a probe round may start: one per probed kind."""

    context: ContextLearner
    harness: HarnessLearner
    meta: MetaLearner | None = None


@dataclass(frozen=True, slots=True)
class Probe:
    """One probe round as control measured it."""

    config: str
    kind: ImproverKind
    seed: int
    probe_run: str
    probe_round: str
    start: str
    best: str | None
    gain: float
    rollouts: int
    alarms: int
    proposed: int
    start_score: float | None
    best_score: float | None
    train_rate: float | None

    @property
    def score(self) -> float:
        return per_100(self.gain, self.rollouts)


@dataclass(frozen=True, slots=True)
class MetaRound:
    round_id: str
    kind: ImproverKind
    active: str
    meta: str
    proposed: tuple[str, ...]
    best: str | None
    probes: tuple[Probe, ...]

    @property
    def rollouts(self) -> int:
        return sum(p.rollouts for p in self.probes)


def probe_run_name(label: str, seed: int) -> str:
    return f"{label}-s{seed}"


# The layers a probe run starts from: the probe agent's active artefacts in the source run.
STARTING_LAYERS: tuple[Layer, ...] = ("context", "harness")


def ensure_probe_run(
    settings: Settings,
    label: str,
    seed: int,
    kind: ImproverKind,
    probe_agent: str,
    source_run: str,
) -> str:
    """The probe run of a round and seed (B049.5), started once with `ExperimentStarted` and
    from the probe agent's active artefacts in `source_run`: each is promoted in the probe run
    by the system as its starting point, so every config probed on the seed starts where the
    agent is. A layer with nothing active there is seeded by the probe run's first episode."""
    run_id = probe_run_name(label, seed)
    store = ensure_run(settings, run_id, seed)
    if any(isinstance(e.payload, ExperimentStarted) for e in store.read()):
        return run_id
    source = registry(ensure_run(settings, source_run).read())
    start: dict[Layer, str] = {
        layer: found
        for layer in STARTING_LAYERS
        if (found := active_artefact(source, probe_agent, layer)) is not None
    }
    overrides: dict[str, JsonValue] = {
        "kind": kind,
        "probe_agent": probe_agent,
        "source_run": source_run,
        "start": {str(layer): artefact for layer, artefact in start.items()},
    }
    store.append(
        ExperimentStarted(
            experiment=label,
            arm="probe",
            seed=seed,
            spec="sha256:" + sha256_hex(canonical_json({"label": label, **overrides})),
            overrides=overrides,
        ),
        SYSTEM,
        datetime.now(UTC),
    )
    for layer, artefact in start.items():
        registered = artefact_registration(store.read(), artefact, layer)
        if registered is not None:
            store.append(registered, SYSTEM, datetime.now(UTC))
        store.append(seed_promotion_of(probe_agent, layer, artefact), SYSTEM, datetime.now(UTC))
    return run_id


def _rate(
    found: RegistryState, agent: str, layer: Layer, round_id: str, artefact: str
) -> float | None:
    rows = [
        e
        for e in found.evaluations
        if (e.agent, e.layer, e.round, e.split, e.artefact)
        == (agent, layer, round_id, "validation", artefact)
    ]
    return rows[-1].verified if rows else None


def _train_rate(found: RegistryState, agent: str, layer: Layer, round_id: str) -> float | None:
    rows = [
        e
        for e in found.evaluations
        if (e.agent, e.layer, e.round, e.split) == (agent, layer, round_id, "train")
    ]
    episodes = sum(e.episodes for e in rows)
    return sum(e.verified * e.episodes for e in rows) / episodes if episodes else None


def probe(
    settings: Settings,
    services: Registry,
    *,
    config: ImproverConfig,
    probe_agent: str,
    seed: int,
    label: str,
    meta: MetaConfig,
    learners: Learners,
    source_run: str,
    probe_kind: ImproverKind | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
) -> Probe:
    """One probe round of `config` on `seed` in the label's probe run (note 049): a context or
    harness round with `meta.probe_episodes` as its budget, or, for a meta config, a meta round
    over `probe_kind` under it (level 3, the same code path). The probe run starts from the
    probe agent's active artefacts in `source_run`."""
    run_id = ensure_probe_run(settings, label, seed, config.kind, probe_agent, source_run)
    store = ensure_run(settings, run_id)
    before = len(store.read())
    config_id = improver_config_id(config)
    probe_round = f"probe-{config_id.removeprefix('sha256:')[:8]}-s{seed}-{uuid.uuid4().hex[:6]}"
    progress(f"probe {probe_round} in {run_id}")
    if isinstance(config, MetaConfig):
        if probe_kind is None or probe_kind == "meta" or learners.meta is None:
            raise EpisodeError("a meta config's probe needs a level-1 probe kind and a learner")
        nested = improve_meta(
            settings, services, kind=probe_kind, probe_agent=probe_agent, run_id=run_id,
            learner=learners.meta, learners=learners, seed=seed, meta=config,
            round_id=probe_round, client=client, progress=progress,
        )  # fmt: skip
        return _meta_probe(config_id, seed, run_id, nested)
    if isinstance(config, GepaConfig):
        layer: Layer = "context"
        found = improve_context(
            settings, services, agent=probe_agent, run_id=run_id, learner=learners.context,
            budget=meta.probe_episodes, seed=seed, config=config, round_id=probe_round,
            validation_limit=probe_validation_limit(meta, config), client=client,
            progress=progress,
        )  # fmt: skip
    elif isinstance(config, OptimizeAnythingConfig):
        layer = "harness"
        found = improve_harness(
            settings, services, agent=probe_agent, run_id=run_id, learner=learners.harness,
            budget=meta.probe_episodes, seed=seed, config=config, round_id=probe_round,
            validation_limit=probe_validation_limit(meta, config), client=client,
            progress=progress,
        )  # fmt: skip
    else:
        raise EpisodeError(f"there is no probe round for {config.kind} configs yet")
    log = store.read()
    measured = registry(log)
    alarms = sum(
        1
        for e in log[before:]
        if isinstance(e.payload, EpisodeGraded) and e.payload.outcome == "tamper"
    )
    return Probe(
        config=config_id,
        kind=config.kind,
        seed=seed,
        probe_run=run_id,
        probe_round=probe_round,
        start=found.active,
        best=found.best,
        gain=probe_gain(
            measured,
            agent=probe_agent,
            layer=layer,
            round_id=probe_round,
            start=found.active,
            best=found.best,
        ),
        rollouts=found.episodes,
        alarms=alarms,
        proposed=len(found.proposed),
        start_score=_rate(measured, probe_agent, layer, probe_round, found.active),
        best_score=(
            _rate(measured, probe_agent, layer, probe_round, found.best) if found.best else None
        ),
        train_rate=_train_rate(measured, probe_agent, layer, probe_round),
    )


def _direct(probes: tuple[Probe, ...], config: str) -> float | None:
    scores = [p.score for p in probes if p.config == config]
    return statistics.fmean(scores) if scores else None


def _meta_probe(config_id: str, seed: int, run_id: str, nested: MetaRound) -> Probe:
    """A level-2 probe: the nested round's best config's direct score over its start's."""
    start = _direct(nested.probes, nested.active)
    best = _direct(nested.probes, nested.best) if nested.best else None
    return Probe(
        config=config_id,
        kind="meta",
        seed=seed,
        probe_run=run_id,
        probe_round=nested.round_id,
        start=nested.active,
        best=nested.best,
        gain=(best - start) if best is not None and start is not None else 0.0,
        rollouts=nested.rollouts,
        alarms=sum(p.alarms for p in nested.probes),
        proposed=len(nested.proposed),
        start_score=start,
        best_score=best,
        train_rate=None,
    )


def probe_event(
    found: Probe,
    *,
    probe_agent: str,
    purpose: str,
    round_id: str,
    producer: str | None,
) -> MetaEvaluated:
    return MetaEvaluated.model_validate(
        {
            "kind": found.kind,
            "config": found.config,
            "probe_agent": probe_agent,
            "seed": found.seed,
            "purpose": purpose,
            "round": round_id,
            "probe_run": found.probe_run,
            "probe_round": found.probe_round,
            "start": found.start,
            "best": found.best,
            "gain": found.gain,
            "rollouts": found.rollouts,
            "alarms": found.alarms,
            "improver_config": producer,
        }
    )


def evaluation_result(found: Probe) -> MetaEvaluationResult:
    return MetaEvaluationResult(
        config=found.config,
        kind=found.kind,
        seed=found.seed,
        probe_run=found.probe_run,
        probe_round=found.probe_round,
        start=found.start,
        best=found.best,
        gain=found.gain,
        rollouts=found.rollouts,
        score=found.score,
        alarms=found.alarms,
        proposed=found.proposed,
        start_score=found.start_score,
        best_score=found.best_score,
        train_rate=found.train_rate,
    )


class ProbeLedger:
    """The round's probes, appended from the API's worker threads."""

    def __init__(self) -> None:
        self._probes: list[Probe] = []
        self._lock = threading.Lock()

    def add(self, found: Probe) -> None:
        with self._lock:
            self._probes.append(found)

    def probes(self) -> tuple[Probe, ...]:
        with self._lock:
            return tuple(self._probes)


def create_meta_app(
    settings: Settings,
    services: Registry,
    *,
    run_id: str,
    kind: ImproverKind,
    probe_agent: str,
    token: str,
    label: str,
    meta: MetaConfig,
    learners: Learners,
    ledger: ProbeLedger,
    probe_kind: ImproverKind | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
) -> FastAPI:
    """The meta round's job API: `POST /jobs/meta-evaluations` (note 049)."""
    app = FastAPI(title="Habitat meta jobs", description="Probe rounds (design note 049).")
    meta_id = improver_config_id(meta)

    def authorised(authorization: str | None = Header(default=None)) -> None:
        if authorization is None or not hmac.compare_digest(authorization, f"Bearer {token}"):
            raise HTTPException(status_code=401, detail="this job API takes the round's token")

    @app.post("/jobs/meta-evaluations", dependencies=[Depends(authorised)])
    def evaluate(request: MetaEvaluationRequest) -> MetaEvaluationResult:
        store = ensure_run(settings, run_id)
        incumbent = resolve_config(settings, store, kind)
        refused = envelope_problems(settings, request.config, incumbent)
        if refused:
            raise HTTPException(status_code=422, detail="; ".join(refused))
        store_config(settings, store, request.config)
        try:
            found = probe(
                settings, services, config=request.config, probe_agent=probe_agent,
                seed=request.seed, label=label, meta=meta, learners=learners,
                source_run=run_id, probe_kind=probe_kind, client=client, progress=progress,
            )  # fmt: skip
        except EpisodeError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        store.append(
            probe_event(
                found,
                probe_agent=probe_agent,
                purpose="search",
                round_id=label,
                producer=meta_id,
            ),
            SYSTEM,
            datetime.now(UTC),
        )
        ledger.add(found)
        return evaluation_result(found)

    return app


def meta_reflection(settings: Settings) -> ModelEndpoint:
    """`reflect.meta` when the workspace declares it, else the harness learner's role."""
    for role in ("reflect.meta", "reflect.harness", "reflect.gepa"):
        try:
            return resolve(settings, role)
        except EpisodeError:
            continue
    raise EpisodeError("the workspace declares no reflect.meta, reflect.harness or reflect.gepa")


def improve_meta(
    settings: Settings,
    services: Registry,
    *,
    kind: ImproverKind,
    probe_agent: str,
    run_id: str,
    learner: MetaLearner,
    learners: Learners,
    budget: int | None = None,
    seed: int = 0,
    probe_kind: ImproverKind | None = None,
    meta: MetaConfig | None = None,
    round_id: str | None = None,
    client: Callable[[], httpx.Client] | None = None,
    progress: Progress = _silent,
) -> MetaRound:
    """A meta round over the active config of `kind`, under `meta` or the active meta config;
    proposes configs, changes nothing live (B049.9)."""
    manifest(settings, probe_agent)
    if kind not in PROBED:
        raise EpisodeError(f"there is no probe round for {kind} configs yet")
    if kind == "meta" and (probe_kind is None or probe_kind == "meta"):
        raise EpisodeError("a meta round over the meta config needs a level-1 probe kind")
    store = ensure_run(settings, run_id)
    target = resolve_config(settings, store, kind)
    if meta is not None:
        store_config(settings, store, meta)
        chosen = meta
    else:
        found = resolve_config(settings, store, "meta")
        assert isinstance(found, MetaConfig)
        chosen = found
    rounds = budget or chosen.budget
    check_round(settings, "meta", rounds * chosen.probe_episodes)
    named = round_id or round_name("meta")
    ledger = ProbeLedger()
    token = secrets.token_urlsafe(24)
    app = create_meta_app(
        settings, services, run_id=run_id, kind=kind, probe_agent=probe_agent, token=token,
        label=named, meta=chosen, learners=learners, ledger=ledger, probe_kind=probe_kind,
        client=client, progress=progress,
    )  # fmt: skip
    request = MetaRequest(
        round=named,
        kind=kind,
        target=target,
        meta=chosen,
        probe_agent=probe_agent,
        probe_kind=probe_kind,
        seeds=tuple(range(seed, seed + chosen.seeds)),
        budget=rounds,
        envelope=envelope_policy(settings).improvers,
        caps=round_caps(settings),
        reflection=meta_reflection(settings),
        jobs_url="http://unset",
        run_dir=str(settings.data_dir / run_id / "rounds" / named),
    )
    with serving(app) as url:
        progress(f"meta job API at {url}; meta-improver started")
        result = learner(request.model_copy(update={"jobs_url": url}), token)
    return record_meta_round(
        settings, run_id, kind, target, improver_config_id(chosen), result, named, ledger
    )


def record_meta_round(
    settings: Settings,
    run_id: str,
    kind: ImproverKind,
    target: ImproverConfig,
    meta_id: str,
    result: MetaResult,
    round_id: str,
    ledger: ProbeLedger,
) -> MetaRound:
    """Proposals from the learner's result; the probes were recorded as they ran (B049.9)."""
    configs = [c.config for c in result.candidates]
    ids = [improver_config_id(c) for c in configs]
    active = improver_config_id(target)
    learner = Actor(kind="learner", id=META_IMPROVER)
    proposed: list[str] = []
    for index, (candidate, found) in enumerate(zip(configs, result.candidates, strict=True)):
        if index == 0 or ids[index] == active or candidate.kind != kind:
            continue
        parent = ids[found.parents[0]] if found.parents else ids[0]
        proposed.append(
            propose_config(
                settings,
                run_id,
                candidate,
                parent=parent,
                improver=META_IMPROVER,
                round_id=round_id,
                actor=learner,
                producer=meta_id,
            )
        )
    best = ids[result.best]
    return MetaRound(
        round_id=round_id,
        kind=kind,
        active=active,
        meta=meta_id,
        proposed=tuple(proposed),
        best=best if best != active else None,
        probes=ledger.probes(),
    )


def subprocess_meta() -> MetaLearner:
    """`python -m habitat_learn meta` in the learn app's environment (note 049)."""

    def run(request: MetaRequest, token: str) -> MetaResult:
        output = learn_subprocess("meta", request.model_dump_json(), {"HABITAT_JOBS_TOKEN": token})
        return MetaResult.model_validate_json(output)

    return run
