"""Step definitions for features/quick_scan_loops.feature (design note 138). Offline: the
synthetic world, a chain of three learning loops through the runner."""

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from habitat_core.events import (
    Actor,
    AttemptProposed,
    LabStepped,
    LabStepStarted,
    LabStopped,
    Log,
    LoopPlanned,
    Payload,
    PhaseDiagnosed,
    PhaseFinished,
    ScreenRan,
)
from habitat_core.lab import PROMOTED, lab_state
from habitat_core.lab_learning import carry_over
from habitat_core.lab_types import SpendTotal
from habitat_core.lab_world import SyntheticLayer, SyntheticWorld
from habitat_core.learning import PlanResult
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_control.shell.lab import (
    LabRunner,
    LoadedLab,
    LoopAsk,
    ScreenAsk,
    Screened,
    StepFailedError,
    SyntheticExecutor,
    load_layers,
    spec_file,
)
from habitat_control.shell.runner import ensure_run

from .fake_services import copy_reference, settings_for

scenarios("quick_scan_loops.feature")

NAME = "layers-retail"
OPTIONS = ("lite-low", "lite-high", "flash-low")


def world(
    *,
    prompt: float = 0.2,
    options: float | None = None,
    attempts: tuple[float, ...] = (),
    interaction: float = 1.0,
    harness: tuple[float, ...] = (),
    variants: tuple[float, ...] = (),
) -> SyntheticWorld:
    return SyntheticWorld(
        base_rate=0.4,
        task_sd=0.8,
        attempts={
            **({"prompt": attempts} if attempts else {}),
            **({"harness": harness} if harness else {}),
        },
        variants={"harness": variants} if variants else {},
        interaction={"prompt": interaction},
        layers={
            "prompt": SyntheticLayer(gain=prompt, sd=0.1, decay=0.9),
            "harness": SyntheticLayer(gain=0.0, sd=0.2, decay=0.9),
            "environment": SyntheticLayer(gain=0.0, sd=0.1),
        },
        options={
            "lite-low": (options if options is not None else -0.3, 0.6),
            "lite-high": (options if options is not None else 0.2, 1.6),
            "flash-low": (options if options is not None else 0.4, 3.5),
        },
    )


class FailingScreen(SyntheticExecutor):
    """The synthetic world whose screen's service cannot answer."""

    def screen(self, ask: ScreenAsk) -> Screened:
        del ask
        raise StepFailedError("the rollout's /step answered 500", SpendTotal())


class Store:
    def __init__(self, root: Path, data: Path, run_id: str, seed: int) -> None:
        self.inner = ensure_run(settings_for(root, data), run_id, seed)

    def read(self) -> Log:
        return self.inner.read()

    def append(self, payload: Payload, actor: Actor, at: datetime) -> object:
        return self.inner.append(payload, actor, at)


class Ctx:
    def __init__(self, tmp: Path) -> None:
        self.root = copy_reference(tmp)
        self.data = tmp / "runs"
        self.world = world()
        self.planner: Any = None
        self.refuse: frozenset[int] = frozenset()
        self.logs: list[tuple[str, Log]] = []
        self.loops: list[str] = ["model", "prompt", "harness"]

    def loaded(self) -> LoadedLab:
        path = spec_file(self.root, "constitution", NAME)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["seeds"] = [0, 1, 2]
        data["loops"] = self.loops
        data["chain"] = True
        data["panel"] = {"tasks": 13, "repeats": 3}
        data["budget"]["eur"] = 500.0
        data["measure"] = False
        data["policy"].update(
            {
                "schedule": "phases",
                "promote_probability": 0.9,
                "confirm": True,
                "validate": True,
                "adoption": "frontier",
                "efficiency": {"margin": 0.05, "min_saving": 0.2, "confidence": 0.9},
            }
        )
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        settings = settings_for(self.root, self.data)
        found = load_layers(path, NAME, models=settings.workspace.models, profile="fast")
        assert isinstance(found, LoadedLab), found
        return found

    def loop(self, number: int) -> Log:
        return self.logs[number - 1][1]


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path)


@given("a phased chain of three loops")
def chain(ctx: Ctx) -> None:
    del ctx


@given("a phased chain of three loops whose planner's answers are cut off at their limit")
def cut_off_planner(ctx: Ctx) -> None:
    def planner(ask: LoopAsk) -> PlanResult:
        del ask
        return PlanResult(discarded="the planner's reply was cut off at its token limit")

    ctx.planner = planner


@given("a phased chain of three loops whose second attempt of each phase is refused")
def refusing(ctx: Ctx) -> None:
    ctx.refuse = frozenset({2})


@given("a phased chain of three loops where every model option is far worse")
def worse_options(ctx: Ctx) -> None:
    ctx.world = world(options=-2.5)


@given("a phased chain of three loops where prompt changes help a lot")
def prompt_helps(ctx: Ctx) -> None:
    ctx.world = world(prompt=2.5)


@given("a phased chain of three loops where the prompt's first and third attempts help and add up")
def two_help(ctx: Ctx) -> None:
    ctx.world = world(attempts=(1.6, -0.6, 1.6), interaction=1.0)


@given("a phased chain of three loops where only the prompt's second attempt helps")
def second_helps(ctx: Ctx) -> None:
    ctx.world = world(attempts=(-0.6, 2.2, -0.6))


@given(
    "a phased chain of three loops where the prompt's first and third attempts help alone but "
    "not together"
)
def apart(ctx: Ctx) -> None:
    ctx.world = world(attempts=(1.6, -0.6, 1.6), interaction=-1.0)


@given(
    "a phased chain whose loops are model, prompt and model, where every model option is far worse"
)
def model_again(ctx: Ctx) -> None:
    ctx.world = world(options=-2.5)
    ctx.loops = ["model", "prompt", "model"]


@when("it runs on the synthetic world")
def run_chain(ctx: Ctx) -> None:
    loaded = ctx.loaded()
    spec = loaded.spec
    for seed in spec.seeds:
        run_id = f"sim-{NAME}-s{seed}"
        carried = (
            carry_over(ctx.logs[-1][1], spec, ctx.logs[-1][0], len(ctx.logs) + 1)
            if ctx.logs
            else None
        )
        executor_type = FailingScreen if getattr(ctx, "screen_fails", False) else SyntheticExecutor
        executor = executor_type(
            spec=spec, seed=seed, world=ctx.world,
            earlier_runs=tuple((n, lab_state(log).runs) for n, log in reversed(ctx.logs)),
            earlier_logs=tuple(reversed(ctx.logs)), planner=ctx.planner, refuse=ctx.refuse,
        )  # fmt: skip
        store = Store(ctx.root, ctx.data, run_id, seed)
        LabRunner(
            store=store, loaded=loaded, seed=seed, executor=executor, synthetic=True,
            carried=carried,
        ).run()  # fmt: skip
        ctx.logs.append((run_id, store.read()))


def _plans(ctx: Ctx) -> list[LoopPlanned]:
    return [e.payload for _, log in ctx.logs for e in log if isinstance(e.payload, LoopPlanned)]


def _steps(log: Log) -> list[LabStepped]:
    return [e.payload for e in log if isinstance(e.payload, LabStepped)]


def _finished(log: Log) -> PhaseFinished:
    found = next(e.payload for e in log if isinstance(e.payload, PhaseFinished))
    assert isinstance(found, PhaseFinished)
    return found


@then(parsers.parse('every loop\'s plan is the fixed plan and says "{text}"'))
def fixed_plans(ctx: Ctx, text: str) -> None:
    plans = _plans(ctx)
    assert len(plans) == 3
    for plan in plans:
        assert plan.source == "fixed"
        assert text in plan.discarded
        assert plan.summary


@then(parsers.parse('loop 2\'s second attempt is "{outcome}" with "{text}"'))
def second_refused(ctx: Ctx, outcome: str, text: str) -> None:
    second = next(s for s in _steps(ctx.loop(2)) if s.attempt == 2 and s.layer == "prompt")
    assert second.outcome == outcome
    assert any(text in r for r in second.reasons)
    assert second.candidate is None
    ctx.data_second = second  # type: ignore[attr-defined]


@then("it played no episode")
def played_none(ctx: Ctx) -> None:
    second: LabStepped = ctx.data_second  # type: ignore[attr-defined]
    assert second.runs == ()
    assert second.episodes == 0


@then("loop 2 still made at most 3 attempts")
def at_most_three(ctx: Ctx) -> None:
    attempts = {s.attempt for s in _steps(ctx.loop(2)) if s.layer == "prompt"}
    assert attempts <= {1, 2, 3}


@then("every model option's panel stopped for futility before the panel's end")
def options_stopped(ctx: Ctx) -> None:
    options = [s for s in _steps(ctx.loop(1)) if s.layer == "model" and s.phase == "planned"]
    assert len(options) == 3
    for step in options:
        assert step.early is not None
        assert step.early.rule == "futility"
        assert step.early.finished < step.early.of


@then("no step stopped for futility is adopted or positive")
def futile_not_adopted(ctx: Ctx) -> None:
    for _, log in ctx.logs:
        for step in _steps(log):
            if step.early is not None and step.early.rule == "futility":
                assert step.outcome not in (*PROMOTED, "positive"), step


def _order(log: Log) -> list[str]:
    names: list[str] = []
    for envelope in log:
        payload = envelope.payload
        if isinstance(payload, LabStepped):
            kind = "start" if payload.layer == "baseline" else f"{payload.layer} step"
        elif isinstance(payload, PhaseDiagnosed):
            kind = "diagnosis"
        elif isinstance(payload, LoopPlanned):
            kind = "plan"
        elif isinstance(payload, PhaseFinished):
            kind = "end"
        elif isinstance(payload, LabStopped) and payload.layer is None:
            kind = "stop"
        else:
            continue
        if not names or names[-1] != kind:
            names.append(kind)
    return names


@then(
    "loop 1's log holds, in order, its start, its plan, its model steps, its phase's end and "
    "its stop"
)
def loop_one_order(ctx: Ctx) -> None:
    assert _order(ctx.loop(1)) == ["start", "plan", "model step", "end", "stop"]


@then(
    "loop 2's log holds, in order, its start, its diagnosis, its plan, its prompt steps, its "
    "phase's end and its stop"
)
def loop_two_order(ctx: Ctx) -> None:
    assert _order(ctx.loop(2)) == ["start", "diagnosis", "plan", "prompt step", "end", "stop"]


@then(parsers.parse('the loops\' phases are "{first}", "{second}" and "{third}"'))
def phases(ctx: Ctx, first: str, second: str, third: str) -> None:
    assert [p.phase for p in _plans(ctx)] == [first, second, third]


@then(
    parsers.parse(
        "loop 1 played each of the spec's {n:d} model options once, attempts 1 to {n2:d} of {of:d}"
    )
)
def every_option(ctx: Ctx, n: int, n2: int, of: int) -> None:
    options = [s for s in _steps(ctx.loop(1)) if s.layer == "model" and s.phase == "planned"]
    assert sorted(s.candidate.option or "" for s in options if s.candidate) == sorted(OPTIONS)
    assert [s.attempt for s in options] == list(range(1, n2 + 1))
    assert len(options) == n == of


@then("every model option played against the loop's start")
def against_start(ctx: Ctx) -> None:
    state = lab_state(ctx.loop(1))
    assert state.planned is not None
    for step in _steps(ctx.loop(1)):
        if step.layer == "model" and step.phase == "planned":
            assert step.incumbent == state.planned.baseline


def _option_labels(log: Log) -> list[str]:
    """The labels of a models loop's branches, in the order they started."""
    return [
        e.payload.label
        for e in log
        if isinstance(e.payload, LabStepStarted)
        and e.payload.layer == "model"
        and e.payload.option is not None
    ]


@then("loop 1's dossier names its model options in the order they play")
def dossier_options(ctx: Ctx) -> None:
    labels = _option_labels(ctx.loop(1))
    assert len(labels) == len(OPTIONS)
    line = next(line for line in _plans(ctx)[0].dossier if "model options" in line)
    assert [line.index(label) for label in labels] == sorted(line.index(label) for label in labels)


@then("loop 1's plan tries each option it played, in that order, by its branch's label")
def plan_options(ctx: Ctx) -> None:
    assert list(_plans(ctx)[0].hypotheses) == _option_labels(ctx.loop(1))


@then(parsers.parse("loop 2 diagnosed its start on {n:d} train tasks before its plan"))
def diagnosed(ctx: Ctx, n: int) -> None:
    log = ctx.loop(2)
    found = next(e.payload for e in log if isinstance(e.payload, PhaseDiagnosed))
    assert isinstance(found, PhaseDiagnosed)
    assert len(found.runs) == n
    assert _order(log).index("diagnosis") < _order(log).index("plan")


@then("loop 3 starts from loop 2's adopted context")
def starts_from(ctx: Ctx) -> None:
    adopted = next(s for s in _steps(ctx.loop(2)) if s.outcome in PROMOTED)
    planned = lab_state(ctx.loop(3)).planned
    assert planned is not None
    assert adopted.candidate is not None
    assert planned.baseline.context == adopted.candidate.context


@then("loop 3's dossier holds the baseline condition and loop 2's finding")
def dossier_holds(ctx: Ctx) -> None:
    plan = _plans(ctx)[2]
    text = "\n".join(plan.dossier)
    assert "Baseline condition" in text
    assert _finished(ctx.loop(2)).finding in text


@then("loop 1's phase settled the model layer")
def settled(ctx: Ctx) -> None:
    found = _finished(ctx.loop(1))
    assert found.layer == "model"
    assert found.settled, found.settled_reason


@then("every loop's finding gives a 95% interval")
def interval(ctx: Ctx) -> None:
    for _, log in ctx.logs:
        found = _finished(log)
        assert "95% interval" in found.finding, found.finding


@then("only a loop that adopted or validated records a gain")
def figures_only_when_adopted(ctx: Ctx) -> None:
    for _, log in ctx.logs:
        found = _finished(log)
        measured = found.adopted_by is not None or found.unconfirmed is not None
        assert (found.gain is not None) == measured, found
        assert (found.low is not None) == measured, found


@then("every finding of a loop that adopted nothing says the gain the scan cannot detect")
def cannot_detect(ctx: Ctx) -> None:
    for _, log in ctx.logs:
        found = _finished(log)
        if found.adopted is None:
            assert "this scan cannot detect gains below about" in found.finding


# --- Design note 139: branches, their confirmation and their validation -------------------------


def _branches(log: Log, layer: str = "prompt") -> list[LabStepped]:
    return [s for s in _steps(log) if s.layer == layer and s.phase == "planned"]


def _decided(log: Log, phase: str) -> list[LabStepped]:
    return [s for s in _steps(log) if s.phase == phase]


@then(parsers.parse("loop 2 played all {n:d} of its interventions"))
def all_played(ctx: Ctx, n: int) -> None:
    played = [s for s in _branches(ctx.loop(2)) if s.paired is not None and s.paired.n > 0]
    assert [s.attempt for s in played] == list(range(1, n + 1)), [
        (s.attempt, s.outcome) for s in _branches(ctx.loop(2))
    ]


@then(
    parsers.parse(
        'loop 2\'s first intervention is "{outcome}" and the configuration in effect after it '
        "is the loop's start"
    )
)
def positive_not_adopted(ctx: Ctx, outcome: str) -> None:
    log = ctx.loop(2)
    first = next(s for s in _branches(log) if s.attempt == 1)
    assert first.outcome == outcome, (first.outcome, first.reasons)
    # B139.2: the fold up to and including the positive branch keeps the start in effect.
    upto = tuple(
        e for e in log if not (isinstance(e.payload, LabStepped) and e.payload.step > first.step)
    )
    state = lab_state(upto)
    assert state.planned is not None
    assert state.incumbent == state.planned.baseline


@then("every intervention of loop 2 played against loop 2's start")
def against_loop_start(ctx: Ctx) -> None:
    planned = lab_state(ctx.loop(2)).planned
    assert planned is not None
    for step in _branches(ctx.loop(2)):
        assert step.incumbent == planned.baseline, step.step


@then("loop 2 played no episode of its start")
def start_not_played(ctx: Ctx) -> None:
    start = next(s for s in _steps(ctx.loop(2)) if s.layer == "baseline")
    assert start.episodes == 0, start
    assert start.reused == len(start.runs)


@then("loop 2 confirmed intervention 2 on fresh pairs and ran no validation")
def confirmed_two(ctx: Ctx) -> None:
    log = ctx.loop(2)
    confirms = _decided(log, "confirm")
    assert len(confirms) == 1, [(s.attempt, s.outcome) for s in _branches(log)]
    second = next(s for s in _branches(log) if s.attempt == 2)
    assert confirms[0].confirms == second.step
    assert confirms[0].confirmation is not None
    assert not _decided(log, "validate")


@then("loop 2 adopted intervention 2 because its confirmation held")
def adopted_two(ctx: Ctx) -> None:
    confirm = _decided(ctx.loop(2), "confirm")[0]
    assert confirm.confirmation is not None
    assert confirm.confirmation.held
    assert confirm.outcome in PROMOTED
    found = _finished(ctx.loop(2))
    assert found.adopted_by == confirm.step


@then("loop 2's figures are intervention 2's panel against the start")
def lone_figures(ctx: Ctx) -> None:
    second = next(s for s in _branches(ctx.loop(2)) if s.attempt == 2)
    found = _finished(ctx.loop(2))
    assert second.paired is not None
    assert found.gain == second.paired.gain
    assert found.low == second.paired.low


@then("loop 2 validated interventions 1 and 3 together, and confirmed nothing on fresh pairs")
def validated(ctx: Ctx) -> None:
    log = ctx.loop(2)
    validations = _decided(log, "validate")
    assert len(validations) == 1, [(s.phase, s.attempt, s.outcome) for s in _steps(log)]
    branches = {s.attempt: s.step for s in _branches(log)}
    assert validations[0].combines == (branches[1], branches[3])
    assert not _decided(log, "confirm")
    assert validations[0].confirmation is None


@then("the validation played against loop 2's start's outcomes")
def validation_against_start(ctx: Ctx) -> None:
    planned = lab_state(ctx.loop(2)).planned
    assert planned is not None
    validation = _decided(ctx.loop(2), "validate")[0]
    assert validation.incumbent == planned.baseline
    assert validation.paired is not None
    assert validation.paired.n > 0


@then("loop 2 adopted the combination")
def adopted_combination(ctx: Ctx) -> None:
    validation = _decided(ctx.loop(2), "validate")[0]
    assert validation.outcome in PROMOTED, validation.reasons
    assert lab_state(ctx.loop(2)).incumbent == validation.candidate


@then("loop 2's figures are the validation's")
def validation_figures(ctx: Ctx) -> None:
    validation = _decided(ctx.loop(2), "validate")[0]
    found = _finished(ctx.loop(2))
    assert validation.paired is not None
    assert found.gain == validation.paired.gain
    assert found.adopted_by == validation.step


@then("loop 3 starts from the combination")
def three_from_combination(ctx: Ctx) -> None:
    validation = _decided(ctx.loop(2), "validate")[0]
    planned = lab_state(ctx.loop(3)).planned
    assert planned is not None
    assert validation.candidate is not None
    assert planned.baseline.context == validation.candidate.context


@then("loop 2's validation names the steps of interventions 1 and 3 and each part's source")
def validation_names(ctx: Ctx) -> None:
    log = ctx.loop(2)
    validation = _decided(log, "validate")[0]
    branches = {s.attempt: s.step for s in _branches(log)}
    assert {p.step for p in validation.parts} == {branches[1], branches[3]}


@then("loop 2 adopted nothing and ran one validation")
def nothing_one_validation(ctx: Ctx) -> None:
    log = ctx.loop(2)
    assert len(_decided(log, "validate")) == 1
    assert not any(s.outcome in PROMOTED for s in _steps(log))
    assert _decided(log, "validate")[0].outcome == "not_confirmed"


@then("loop 2's end records the unconfirmed combination")
def unconfirmed_recorded(ctx: Ctx) -> None:
    found = _finished(ctx.loop(2))
    assert found.unconfirmed == _decided(ctx.loop(2), "validate")[0].step
    assert found.adopted_by is None
    assert "positive alone but not together" in found.finding, found.finding


@then("loop 2 diagnosed the combination after its validation")
def combination_diagnosed(ctx: Ctx) -> None:
    validation = _decided(ctx.loop(2), "validate")[0]
    diagnoses = [e.payload for e in ctx.loop(2) if isinstance(e.payload, PhaseDiagnosed)]
    assert [d.of_step for d in diagnoses] == [None, validation.step]
    assert diagnoses[1].config == validation.candidate


@then("loop 3's dossier holds the combination's note with its leads")
def dossier_note(ctx: Ctx) -> None:
    plan = _plans(ctx)[2]
    text = "\n".join(plan.dossier)
    assert "an unconfirmed combination" in text, text
    assert "Lead: intervention 1 alone" in text or "Lead: intervention 3 alone" in text, text


@then(parsers.parse("the experiment ran {n:d} loops"))
def ran_loops(ctx: Ctx, n: int) -> None:
    assert len(ctx.logs) == n


@then("loop 1 ran no confirmation or validation")
def no_decision(ctx: Ctx) -> None:
    log = ctx.loop(1)
    assert not _decided(log, "confirm")
    assert not _decided(log, "validate")


@then("loop 1's end records no gain and no adopting step")
def no_figures(ctx: Ctx) -> None:
    found = _finished(ctx.loop(1))
    assert found.gain is None
    assert found.low is None
    assert found.adopted_by is None


@then("loop 3 runs the model layer and its plan says it was settled by learning loop 1")
def settled_rerun(ctx: Ctx) -> None:
    plan = _plans(ctx)[2]
    assert plan.phase == "model"
    assert "settled by learning loop 1" in plan.summary, plan.summary
    assert _branches(ctx.loop(3), "model"), "the repeat played its options"


@then("every intervention of loop 2 changes the context only")
def context_only(ctx: Ctx) -> None:
    for step in _branches(ctx.loop(2)):
        if step.candidate is None:
            continue
        assert step.candidate.harness == step.incumbent.harness
        assert step.candidate.option == step.incumbent.option
        assert step.candidate.context != step.incumbent.context


@then("every intervention of loop 3 changes the harness only")
def harness_only(ctx: Ctx) -> None:
    for step in _branches(ctx.loop(3), "harness"):
        if step.candidate is None:
            continue
        assert step.candidate.context == step.incumbent.context
        assert step.candidate.option == step.incumbent.option
        assert step.candidate.harness != step.incumbent.harness


# --- Design note 141: the replay screen in the loop ------------------------------------------


@given("a phased chain of three loops whose harness variants differ")
def variants_differ(ctx: Ctx) -> None:
    ctx.world = world(harness=(0.2, 0.2, 0.2), variants=(1.5, -1.5))


@given("a phased chain of three loops whose harness variants all break the agent")
def variants_break(ctx: Ctx) -> None:
    ctx.world = world(harness=(-4.0, -4.0, -4.0), variants=(-0.5, -1.0))


def _screens(log: Log) -> list[ScreenRan]:
    return [e.payload for e in log if isinstance(e.payload, ScreenRan)]


@then("each of loop 3's harness attempts screened its 3 variants on the diagnosis's points")
def screened_three(ctx: Ctx) -> None:
    screens = _screens(ctx.loop(3))
    diagnosed = next(e.payload for e in ctx.loop(3) if isinstance(e.payload, PhaseDiagnosed))
    assert isinstance(diagnosed, PhaseDiagnosed)
    by_attempt: dict[int, list[ScreenRan]] = {}
    for screen in screens:
        by_attempt.setdefault(screen.attempt, []).append(screen)
    assert sorted(by_attempt) == [1, 2, 3], by_attempt.keys()
    for found in by_attempt.values():
        assert [s.variant for s in found] == [1, 2, 3]
        assert all(s.points for s in found)


@then("each attempt that played chose one variant, and its branch played that variant")
def chose_one(ctx: Ctx) -> None:
    log = ctx.loop(3)
    screens = _screens(log)
    for step in _branches(log, "harness"):
        mine = [s for s in screens if s.attempt == step.attempt]
        chosen = [s for s in mine if s.chosen]
        if step.candidate is None:
            assert not chosen
            continue
        assert len(chosen) == 1, mine
        assert step.candidate == chosen[0].candidate


@then("every harness attempt of loop 3 was screened out before its panel and played no episode")
def all_screened_out(ctx: Ctx) -> None:
    for step in _branches(ctx.loop(3), "harness"):
        assert step.outcome == "nothing_proposed", (step.attempt, step.outcome, step.reasons)
        assert any("screened out" in r for r in step.reasons), step.reasons
        assert step.runs == ()


@then(parsers.parse("loop 3 still made {n:d} attempts"))
def loop_three_attempts(ctx: Ctx, n: int) -> None:
    assert [s.attempt for s in _branches(ctx.loop(3), "harness")] == list(range(1, n + 1))


@then("loops 1 and 2 ran no screen")
def no_screens(ctx: Ctx) -> None:
    assert not _screens(ctx.loop(1))
    assert not _screens(ctx.loop(2))


@given("a phased chain of three loops whose harness variants differ and whose screen fails")
def screen_fails(ctx: Ctx) -> None:
    ctx.world = world(harness=(0.2, 0.2, 0.2), variants=(1.5, -1.5))
    ctx.screen_fails = True  # type: ignore[attr-defined]


@then(
    "each of loop 3's played harness attempts recorded a failed screen and played its first variant"
)
def failed_screens(ctx: Ctx) -> None:
    log = ctx.loop(3)
    screens = _screens(log)
    proposed = [e.payload for e in log if isinstance(e.payload, AttemptProposed)]
    for step in _branches(log, "harness"):
        mine = [s for s in screens if s.attempt == step.attempt]
        assert len(mine) == 1, mine
        assert "the screen failed" in mine[0].reason
        first = next(p for p in proposed if p.attempt == step.attempt)
        assert first.variants
        assert step.candidate == first.variants[0].candidate
