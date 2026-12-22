"""Step definitions for features/calibration_ladder.feature (design note 145 §1, B145.3)."""

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.calibration_ladder import (
    LadderEpisode,
    LadderPick,
    LadderSpec,
    RungResult,
    load_ladder_spec,
    pick_rung,
    render_ladder,
    rung_result,
)
from habitat_core.problems import Problems

scenarios("calibration_ladder.feature")

FILE = "experiments/ladder.yaml"
TASKS = tuple(f"t{i:02d}" for i in range(15))
SEEDS = (0, 1)
# The first eight tasks' gold makes a write: 16 of a rung's 30 episodes.
WRITES = frozenset(TASKS[:8])
EPISODES = len(TASKS) * len(SEEDS)


def spec_data(*rungs: str) -> dict[str, object]:
    return {
        "version": 0,
        "kind": "ladder",
        "agent": "kai",
        "department": "telecom",
        "seeds": list(SEEDS),
        "rungs": list(rungs),
    }


def episodes(
    passes: int, on_writes: int, *, known: bool = True, ungradable: int = 0, played: int = EPISODES
) -> tuple[LadderEpisode, ...]:
    """A rung's episodes: `on_writes` passes on write-required tasks and the rest of `passes`
    on the others; the last `ungradable` of those that did not pass have no verdict; only the
    first `played` exist."""
    keys = [(task, seed) for task in TASKS for seed in SEEDS]
    writes = [k for k in keys if k[0] in WRITES]
    others = [k for k in keys if k[0] not in WRITES]
    assert on_writes <= len(writes)
    assert passes - on_writes <= len(others)
    passed = {*writes[:on_writes], *others[: passes - on_writes]}
    failed = [k for k in keys if k not in passed]
    assert ungradable <= len(failed)
    blank = set(failed[len(failed) - ungradable :]) if ungradable else set()
    return tuple(
        LadderEpisode(
            task_id=task,
            seed=seed,
            passed=None if (task, seed) in blank else (task, seed) in passed,
            write_required=(task in WRITES) if known else None,
        )
        for task, seed in keys[:played]
    )


class Ctx:
    def __init__(self) -> None:
        self.spec: LadderSpec | None = None
        self.results: dict[str, RungResult] = {}
        self.pick: LadderPick | None = None
        self.report = ""
        self.data: dict[str, object] = {}
        self.refusal: Problems = ()

    def ladder(self) -> LadderSpec:
        assert self.spec is not None
        return self.spec

    def line(self, rung: str) -> str:
        return next(x for x in self.report.splitlines() if x.startswith(f"- {rung}:"))


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse('a ladder of the rungs "{a}", "{b}" and "{c}"'))
def ladder(ctx: Ctx, a: str, b: str, c: str) -> None:
    found = load_ladder_spec(spec_data(a, b, c), FILE)
    assert isinstance(found, LadderSpec), found
    assert (found.band.low, found.band.high) == (0.30, 0.70)
    ctx.spec = found


@given(
    parsers.parse(
        'rung "{rung}" passed {passes:d} of {total:d}, {writes:d} of them on write-required tasks'
    )
)
def rung_passed(ctx: Ctx, rung: str, passes: int, total: int, writes: int) -> None:
    assert total == EPISODES
    ctx.results[rung] = rung_result(rung, episodes(passes, writes), EPISODES)


@given(
    parsers.parse(
        'rung "{rung}" passed {passes:d} of {total:d}, {writes:d} of them on write-required '
        "tasks, and {blank:d} more were ungradable"
    )
)
def rung_with_ungradable(
    ctx: Ctx, rung: str, passes: int, total: int, writes: int, blank: int
) -> None:
    assert total == EPISODES
    ctx.results[rung] = rung_result(rung, episodes(passes, writes, ungradable=blank), EPISODES)


@given(
    parsers.parse(
        'rung "{rung}" passed {passes:d} of {total:d}, and its record does not say which tasks '
        "need a write"
    )
)
def rung_unknown(ctx: Ctx, rung: str, passes: int, total: int) -> None:
    assert total == EPISODES
    ctx.results[rung] = rung_result(rung, episodes(passes, min(4, passes), known=False), EPISODES)


@given(parsers.parse('rung "{rung}" played only {played:d} of its {total:d} episodes'))
def rung_partial(ctx: Ctx, rung: str, played: int, total: int) -> None:
    assert total == EPISODES
    ctx.results[rung] = rung_result(rung, episodes(10, 4, played=played), EPISODES)


@when("the ladder is judged")
def judged(ctx: Ctx) -> None:
    results = tuple(ctx.results.values())
    ctx.pick = pick_rung(ctx.ladder(), results)
    ctx.report = render_ladder("proof-ladder", ctx.ladder(), results)
    # The same results, the same decision and report.
    assert pick_rung(ctx.ladder(), results) == ctx.pick
    assert render_ladder("proof-ladder", ctx.ladder(), tuple(reversed(results))) == ctx.report


@then("no rung is picked")
def none_picked(ctx: Ctx) -> None:
    assert ctx.pick is not None
    assert ctx.pick.picked is None, ctx.pick


@then(parsers.parse('the rung "{rung}" is picked'))
def picked(ctx: Ctx, rung: str) -> None:
    assert ctx.pick is not None
    assert ctx.pick.picked == rung, ctx.pick
    assert ctx.pick.nearest is None
    assert ctx.line(rung).endswith(": picked.")


@then(parsers.parse('the report\'s first line says no rung was picked and "{rung}" came nearest'))
def nearest(ctx: Ctx, rung: str) -> None:
    assert ctx.pick is not None
    assert ctx.pick.nearest == rung
    assert ctx.report.splitlines()[0] == f"# No rung picked: {rung} came nearest"
    assert "no rung passes 30% to 70% overall with at least one write-required pass" in ctx.pick.why


@then("the report's first line names the rung picked")
def first_line_names(ctx: Ctx) -> None:
    assert ctx.pick is not None
    assert ctx.report.splitlines()[0] == f"# Rung picked: {ctx.pick.picked}"


@then("the report gives each rung's write-required tasks and the others apart")
def split_per_rung(ctx: Ctx) -> None:
    assert "write-required tasks 0 of 16 (0.0%), other tasks 3 of 14 (21.4%)" in ctx.line("small")
    assert "7 of 30 (23.3%) overall" in ctx.line("medium")
    assert "write-required tasks 2 of 16 (12.5%), other tasks 5 of 14 (35.7%)" in ctx.line("medium")
    assert "write-required tasks 12 of 16 (75.0%), other tasks 14 of 14 (100.0%)" in ctx.line(
        "large"
    )
    assert ctx.line("small").endswith(": below the band.")
    assert ctx.line("large").endswith(": above the band.")


@then(
    parsers.parse('the report says "{rung}" is inside the band and passed no write-required task')
)
def no_write(ctx: Ctx, rung: str) -> None:
    line = ctx.line(rung)
    assert "12 of 30 (40.0%) overall" in line, line
    assert line.endswith(": inside the band, and no write-required task passed."), line


@then(parsers.parse('the reason names "{rung}" as not played in full'))
def not_in_full(ctx: Ctx, rung: str) -> None:
    assert ctx.pick is not None
    assert f"rung {rung} is not played in full (20 of 30 episodes)" in ctx.pick.why, ctx.pick
    assert ctx.line(rung).endswith(": not played in full."), ctx.line(rung)
    # A larger rung inside the band is not picked over a smaller one that is not judged yet.
    assert ctx.line("medium").endswith(": inside the band, with a write-required pass.")
    assert ctx.line("large") == "- large: not played."


@then(parsers.parse('the report says the write-required tasks of "{rung}" are not known'))
def unknown(ctx: Ctx, rung: str) -> None:
    line = ctx.line(rung)
    assert "write-required tasks and the others apart: not known" in line, line
    assert "so no rung is picked" in line, line


@then(parsers.parse('the report says "{rung}" is above the band'))
def above(ctx: Ctx, rung: str) -> None:
    assert "22 of 30 (73.3%) overall" in ctx.line(rung)
    assert ctx.line(rung).endswith(": above the band.")


@then(parsers.parse('the report counts "{rung}" as "{overall}" and says {blank:d} were ungradable'))
def ungradable(ctx: Ctx, rung: str, overall: str, blank: int) -> None:
    line = ctx.line(rung)
    assert overall in line, line
    assert f"30 of 30 episodes played, {blank} ungradable and counted as not passed" in line, line
    assert ctx.results[rung].complete
    assert ctx.results[rung].ungradable == blank


@then(parsers.parse('the report says "{rung}" is below the band'))
def below(ctx: Ctx, rung: str) -> None:
    assert ctx.line(rung).endswith(": below the band."), ctx.line(rung)


@then(
    parsers.parse(
        'the reason names "{rung}" as inside the band with its write-required tasks not known'
    )
)
def unknown_blocks(ctx: Ctx, rung: str) -> None:
    assert ctx.pick is not None
    assert f"rung {rung} is inside the band" in ctx.pick.why, ctx.pick
    assert "not known" in ctx.pick.why, ctx.pick
    # A larger rung is not picked over one that might have been the smallest.
    assert ctx.line("medium").endswith(": inside the band, with a write-required pass.")


@given(parsers.parse('a ladder spec naming the rung "{rung}"'))
def spec_naming(ctx: Ctx, rung: str) -> None:
    ctx.data = spec_data("small", rung)


@when(parsers.parse('it is loaded against the profiles "{a}" and "{b}"'))
def loaded(ctx: Ctx, a: str, b: str) -> None:
    found = load_ladder_spec(ctx.data, FILE, profiles=(a, b))
    assert isinstance(found, tuple), found
    ctx.refusal = found


@then(parsers.parse('it is refused at "{path}" naming "{text}"'))
def refused(ctx: Ctx, path: str, text: str) -> None:
    (problem,) = ctx.refusal
    assert (problem.path, problem.file, problem.code) == (path, FILE, "invalid_experiment")
    assert text in problem.message, problem
