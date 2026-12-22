"""Step definitions for features/environment.feature (design note 027)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.domain import ToolCall
from habitat_core.environment import EnvVariant, learnability, variant_id
from habitat_core.environment_view import active_curriculum
from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    EnvironmentAdopted,
    EnvironmentProposed,
    EnvironmentScored,
    ExperimentStarted,
    Log,
)
from habitat_core.problems import Problems
from habitat_core.state import check
from tests.factories import add
from tests.registry_logs import PERSON, SYSTEM, started

scenarios("environment.feature")

VARIANT = EnvVariant(
    department="retail",
    task_id="1",
    setup=(ToolCall(id="s0", name="cancel_pending_order", arguments={"order_id": "#W1"}),),
)
LEARNER = Actor(kind="learner", id="envsearch")


class Ctx:
    def __init__(self) -> None:
        self.log: Log = ()
        self.problems: Problems = ()
        self.score: float | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def scored(log: Log, solvable: bool) -> Log:
    found = variant_id(VARIANT)
    log = add(
        log,
        ArtefactRegistered(artefact_id=found, kind="environment", level=0, parents=()),
        SYSTEM,
    )
    log = add(
        log,
        EnvironmentProposed(
            department="retail",
            task_id="1",
            candidate=found,
            parent=None,
            arm="abmcts",
            operator="write",
            round="r1",
        ),
        LEARNER,
    )
    return add(
        log,
        EnvironmentScored(
            department="retail",
            task_id="1",
            candidate=found,
            round="r1",
            solvable=solvable,
            rollouts=4 if solvable else 0,
            passes=2 if solvable else 0,
            learnability=learnability(2, 4) if solvable else 0.0,
        ),
        LEARNER,
    )


@given("a run with a solvable variant scored for retail")
def solvable_run(ctx: Ctx) -> None:
    ctx.log = scored(started(), solvable=True)


@given("an experiment run with a solvable variant scored for retail")
def solvable_experiment(ctx: Ctx) -> None:
    log = add(
        started(),
        ExperimentStarted(experiment="es", arm="abmcts", seed=0, spec="sha256:0", overrides={}),
    )
    ctx.log = scored(log, solvable=True)


@given("a run with a variant the grader found unsolvable")
def unsolvable_run(ctx: Ctx) -> None:
    ctx.log = scored(started(), solvable=False)


def adopt(ctx: Ctx, actor: Actor) -> None:
    ctx.log = add(
        ctx.log,
        EnvironmentAdopted(
            department="retail",
            variants=(variant_id(VARIANT),),
            previous=(),
            reason="in band",
        ),
        actor,
    )
    ctx.problems = check(ctx.log)


@when("the system adopts it in the workspace run")
@when("the system adopts it in the experiment run")
def system_adopts(ctx: Ctx) -> None:
    adopt(ctx, SYSTEM)


@when("a person adopts it")
def person_adopts(ctx: Ctx) -> None:
    adopt(ctx, PERSON)


@then("the log refuses the adoption as needing a person")
def refused_person(ctx: Ctx) -> None:
    assert [p.code for p in ctx.problems] == ["adoption_needs_person"]


@then("the log refuses the adoption naming the variant")
def refused_variant(ctx: Ctx) -> None:
    assert [p.code for p in ctx.problems] == ["variant_not_solvable"]
    assert variant_id(VARIANT) in ctx.problems[0].message


@then("retail's curriculum holds that variant")
def curriculum_holds(ctx: Ctx) -> None:
    assert ctx.problems == ()
    assert active_curriculum(ctx.log, "retail") == (variant_id(VARIANT),)


@when(parsers.parse("the score is computed for {passes:d} passes in {rollouts:d} rollouts"))
def compute(ctx: Ctx, passes: int, rollouts: int) -> None:
    ctx.score = learnability(passes, rollouts)


@then(parsers.parse("it is {score:f}"))
def score_is(ctx: Ctx, score: float) -> None:
    assert ctx.score is not None
    assert round(ctx.score, 4) == score
