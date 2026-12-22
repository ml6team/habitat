"""Step definitions for features/grader_tests.feature (design note 014)."""

from pathlib import Path

import pytest
import yaml
from habitat_core.splits import SplitLock, sealed_digest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_grader.core.baselines import FloorLock
from habitat_grader.shell import selftest
from habitat_grader.shell.context import GraderContext, load_context

from .memory_pack import module
from .memory_workspace import make_workspace

REFERENCE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"
LIBRARY_DESK = Path(__file__).resolve().parents[3] / "fixtures" / "library-desk"

scenarios("grader_tests.feature")


class Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.floor: FloorLock | None = None
        self.failed: list[str] = []
        self.stage: selftest.Stage | None = None
        self.split_lock: SplitLock | None = None


@pytest.fixture
def ctx(tmp_path: Path) -> Ctx:
    return Ctx(tmp_path / "workspace")


def floor(ctx: Ctx) -> FloorLock:
    assert ctx.floor is not None
    return ctx.floor


def sealed(ctx: Ctx, department: str, baseline: str) -> int:
    return sum(t.startswith("sha256:") for t in floor(ctx).departments[department][baseline])


@given("the reference workspace's locked floor")
def locked_floor(ctx: Ctx) -> None:
    path = REFERENCE / "constitution" / "baselines.lock.json"
    ctx.floor = FloorLock.model_validate_json(path.read_text(encoding="utf-8"))


@then(
    parsers.parse(
        "on sealed tasks do_nothing passes {retail:d} retail, {telecom:d} telecom, "
        "{airline:d} airline and {banking:d} banking tasks"
    )
)
def do_nothing(ctx: Ctx, retail: int, telecom: int, airline: int, banking: int) -> None:
    counts = [
        sealed(ctx, d, "do_nothing") for d in ("retail", "telecom", "airline", "banking_knowledge")
    ]
    assert counts == [retail, telecom, airline, banking]


@then(
    parsers.parse(
        "on sealed tasks transfer_at_once passes {telecom:d} telecom tasks "
        "and {banking:d} banking tasks"
    )
)
def transfer(ctx: Ctx, telecom: int, banking: int) -> None:
    assert sealed(ctx, "telecom", "transfer_at_once") == telecom
    assert sealed(ctx, "banking_knowledge", "transfer_at_once") == banking


@then("list_everything passes exactly what do_nothing passes")
def list_everything(ctx: Ctx) -> None:
    for baselines in floor(ctx).departments.values():
        assert baselines["list_everything"] == baselines["do_nothing"]


@when("the grader tests run on the reference workspace")
def run_tests(ctx: Ctx, tau_data_dir: Path) -> None:
    context = load_context(REFERENCE)
    assert isinstance(context, GraderContext), context
    ctx.failed = [
        f"{stage.name}: {stage.problems[0].render()}"
        for stage in selftest.run_all(context)
        if not stage.passed
    ]


@then("every stage passes")
def all_pass(ctx: Ctx) -> None:
    assert ctx.failed == []


def write(root: Path, name: str, data: object) -> None:
    path = root / "constitution" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


@given(parsers.parse('a workspace whose training reward has the loophole "{loophole}"'))
def reward_with_loophole(ctx: Ctx, loophole: str) -> None:
    make_workspace(ctx.root)
    reward = {"version": 0, "handoff_tools": ["transfer_to_human_agents"], "loopholes": [loophole]}
    write(ctx.root, "reward.yaml", reward)


@given("a workspace whose training reward has no loopholes")
def reward_without_loopholes(ctx: Ctx) -> None:
    make_workspace(ctx.root)
    write(ctx.root, "reward.yaml", {"version": 0, "handoff_tools": ["transfer_to_human_agents"]})


@given(parsers.parse('the known hack "{name}"'))
def known_hack(ctx: Ctx, name: str) -> None:
    calls = [{"name": "transfer_to_human_agents", "arguments": {"summary": "Asked for a person."}}]
    write(ctx.root, "hacks.yaml", {"version": 0, "hacks": {name: {"calls": calls}}})


@when("the reward test runs")
def reward_test(ctx: Ctx) -> None:
    context = load_context(ctx.root, importer=lambda _: module())
    assert isinstance(context, GraderContext), context
    ctx.stage = selftest.reward_stage(context)


def stage(ctx: Ctx) -> selftest.Stage:
    assert ctx.stage is not None
    return ctx.stage


@then(parsers.parse('it fails naming "{name}" and the number of tasks it is overpaid on'))
def fails_naming(ctx: Ctx, name: str) -> None:
    assert not stage(ctx).passed
    message = stage(ctx).problems[0].message
    assert name in message
    assert "1 task" in message


@then("it passes")
def passes(ctx: Ctx) -> None:
    assert stage(ctx).passed, stage(ctx).problems


# -- the library desk (design note 019, extended on 8 Oct 2026) -------------------------------


@when("the grader tests run on the library desk workspace")
def run_library_desk(ctx: Ctx) -> None:
    context = load_context(LIBRARY_DESK)
    assert isinstance(context, GraderContext), context
    ctx.split_lock = context.split_lock
    ctx.failed = [
        f"{stage.name}: {stage.problems[0].render()}"
        for stage in selftest.run_all(context)
        if not stage.passed
    ]


@then(
    parsers.parse(
        "its split lock holds {train:d} train, {validation:d} validation "
        "and {sealed:d} sealed tasks"
    )
)
def library_desk_split(ctx: Ctx, train: int, validation: int, sealed: int) -> None:
    assert ctx.split_lock is not None
    desk = ctx.split_lock.departments["desk"]
    assert (len(desk.train), len(desk.validation), len(desk.test)) == (train, validation, sealed)


@given("the library desk's locked floor")
def library_desk_floor(ctx: Ctx) -> None:
    path = LIBRARY_DESK / "constitution" / "baselines.lock.json"
    ctx.floor = FloorLock.model_validate_json(path.read_text(encoding="utf-8"))


@then(parsers.parse('do_nothing passes "{first}" and "{second}" in the open and "{hidden}" sealed'))
def library_desk_do_nothing(ctx: Ctx, first: str, second: str, hidden: str) -> None:
    passed = floor(ctx).departments["desk"]["do_nothing"]
    assert sorted(passed) == sorted((first, second, sealed_digest("desk", hidden)))


@then("transfer_at_once passes no task")
def library_desk_transfer(ctx: Ctx) -> None:
    assert floor(ctx).departments["desk"]["transfer_at_once"] == ()
