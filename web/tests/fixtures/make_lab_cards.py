"""Generate the Overview's lab card fixtures (design note 055, amendment of 21 Oct 2026).

`/api/runs` and `/api/baselines` as control would answer them for a workspace with:

- a dev run, the one on screen, 9 episodes graded;
- a layer experiment, finished: baseline 4 of 10, final 7 of 10, a sealed measurement, and
  ten graded episodes on two contexts that a scripted judge scored;
- a comparison pinned to `retail` v1, its prompt layer graduated;
- the measurements of `retail` v2's condition and, older, of v1's;
- the `retail` lineage at version 2, measured on 3 tasks of 5 with one failed item, one flag
  not waived and sentinel replays from two experiments; version 1 measured on 2 tasks;
- a `telecom` lineage with no version.

The logs come from habitat-core's own test builders, and the answers from the pure
projections the endpoints serve (`run_card`, `baselines_view`), so the fixture has the API's
shape by construction. Every name and number is fictional.

    uv run --project apps/control python web/tests/fixtures/make_lab_cards.py

With `--data DIR`, it also writes the logs (all but the dev run's) into DIR as a data volume,
each dated a day back, so control can serve them for a preview beside real runs.
"""

import os
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "habitat-core"))

from habitat_core.baseline import (  # noqa: E402
    AgentSetup,
    BaselineContent,
    ConditionKey,
    ConditionSettings,
    Configuration,
    HeldOutSource,
    Lineage,
    LineageSettings,
    NeededTask,
    Scan,
    adoption,
    baseline_accounts,
    baselines_view,
    condition_id,
    lineage,
)
from habitat_core.events import (  # noqa: E402
    Actor,
    envelope_json,
    BaselineVersionAdopted,
    ComparisonArmStopped,
    ConditionFlagged,
    ConditionItemRecorded,
    DepartmentRef,
    EpisodeCompleted,
    EpisodeGraded,
    EpisodeStarted,
    EvaluationScored,
    Log,
    Payload,
    RunStarted,
    SentinelRecorded,
    TaskQueued,
    append,
)
from habitat_core.floor_types import UsageTotals  # noqa: E402
from habitat_core.pools import DrawSpec  # noqa: E402
from habitat_core.runs import RunsView, run_card  # noqa: E402

from habitat_control.core.run_detail import run_detail  # noqa: E402
from habitat_core.town import default_layout  # noqa: E402

from tests.lab_logs import finished_run, run_started  # noqa: E402
from tests.test_comparison_run import registered, start  # noqa: E402

PROFILE = "local_smoke"
SYSTEM = Actor(kind="system", id="control")
PERSON = Actor(kind="human", id="a-person")


def digest(mark: str) -> str:
    return "sha256:" + (mark * 64)[:64]


def content(context: str) -> BaselineContent:
    return BaselineContent(
        configuration=Configuration(
            agents={"gus": AgentSetup(context=digest(context), harness=digest("h"), model="lite")},
            organisation=digest("o"),
        ),
        scan=Scan(
            pack=digest("p"), catalogue=digest("1"), tools=digest("t"), people={},
            customer_route="customer@local", grader="grader-1", reward_basis="db_state",
        ),
    )  # fmt: skip


def add(log: Log, payload: Payload, actor: Actor = SYSTEM) -> Log:
    at = log[-1].at + timedelta(minutes=1) if log else datetime(2026, 10, 15, 9, 0, tzinfo=UTC)
    return append(log, run=log[0].run if log else "baselines", at=at, actor=actor, payload=payload)


def adopt(log: Log, new: BaselineContent, cites: tuple[str, ...]) -> Log:
    found = lineage(log, "retail")
    assert isinstance(found, Lineage)
    adopted = adoption(found, new, "new_scan", cites=cites)
    assert isinstance(adopted, BaselineVersionAdopted), adopted
    return add(log, adopted, PERSON)


def task(task_id: str) -> NeededTask:
    return NeededTask(department="retail", task_id=task_id, task_digest=f"sha256:task-{task_id}")


def lineages() -> ConditionSettings:
    return ConditionSettings(
        baselines={
            name: LineageSettings(
                department=name, agent="gus", held_out=HeldOutSource(split="evaluation"),
                draw=DrawSpec(seed=1, size=5, block=5),
            )
            for name in ("retail", "telecom")
        }
    )  # fmt: skip


def episodes(passes: int, fails: int, log: Log | None = None, judged: bool = False) -> Log:
    """Graded episodes, each queued, started, graded and completed; appended to `log` when
    given, else in a run of their own. With `judged`, the first half run on the baseline's
    context and the rest on the final one, and a scripted judge scores both rubrics."""
    log = add((), run_started(PROFILE)) if log is None else log
    for index, outcome in enumerate(["pass"] * passes + ["fail"] * fails):
        graded = EpisodeGraded(
            episode_id=f"e{index}", agent="ava", department="retail", task_id=str(index),
            outcome=outcome, basis=("db",), checks=(), reported=(), termination="agent_stop",
            governed=True, trajectory=digest(str(index % 10)),
        )  # type: ignore[arg-type]  # fmt: skip
        total = passes + fails
        context = digest("c" if index < total // 2 else "d") if judged else None
        started = EpisodeStarted(
            agent="ava", department="retail", task_id=str(index), split="evaluation", seed=0,
            episode_id=f"e{index}", context=context, harness=digest("h") if judged else None,
            model="flash-lite" if judged else None,
        )  # fmt: skip
        completed = EpisodeCompleted(
            agent="ava", department="retail", task_id=str(index), passed=outcome == "pass",
            reward_basis=("db",), episode_id=f"e{index}",
            usage=UsageTotals(
                calls=12, input_tokens=18_000 + 900 * index, cached_input_tokens=6_000,
                output_tokens=1_400,
            ),
        )  # fmt: skip
        queued = TaskQueued(department="retail", task_id=str(index))
        log = add(add(add(add(log, queued), started), graded), completed)
        if judged:
            for rubric, score in (("completion", 0.9 if outcome == "pass" else 0.3), ("quality", 0.7)):
                log = add(
                    log,
                    EvaluationScored(
                        episode_id=f"e{index}", agent="ava", department="retail",
                        task_id=str(index), rubric=rubric, rubric_digest=digest("r"),
                        judge="scripted-judge", host="scripted", score=score,
                    ),
                )  # fmt: skip
    return log


def measured(
    log: Log, condition: str, version: int, tasks: int, failed: tuple[tuple[int, int], ...]
) -> Log:
    """Two repeats of each of `tasks` tasks recorded for `version`'s condition."""
    for number in range(tasks):
        for repeat in range(2):
            recorded = ConditionItemRecorded(
                condition=condition, baseline="retail", version=version, profile=PROFILE,
                part="held_out", department="retail", task_id=str(number),
                task_digest=task(str(number)).task_digest, repeat=repeat, block=0,
                episode_id=f"bc{version}-{number}-{repeat}", run=f"baseline-retail-v{version}",
                trajectory=digest("j"),
                outcome="fail" if (number, repeat) in failed else "pass",
                tokens=(), cost_usd=0.08,
            )  # fmt: skip
            log = add(log, recorded)
    return log


def baselines_log() -> Log:
    opened = RunStarted(
        run_id="baselines", workspace="tau-town", profile=PROFILE, seed=0,
        departments=(DepartmentRef(id="retail", name="Web shop", domain="retail"),), agents=(),
        layout=default_layout(("retail",)),
    )  # fmt: skip
    log = adopt(add((), opened), content("c"), ("scan:seed",))
    first = lineage(log, "retail")
    assert isinstance(first, Lineage) and first.current is not None
    log = measured(log, condition_id(first.current.behaviour_id, PROFILE), 1, 2, failed=())
    log = adopt(log, content("d"), ("scan:second",))
    found = lineage(log, "retail")
    assert isinstance(found, Lineage) and found.current is not None
    key = ConditionKey(behaviour_id=found.current.behaviour_id, profile=PROFILE)
    condition = condition_id(key.behaviour_id, key.profile)
    log = measured(log, condition, 2, 3, failed=((0, 1),))
    log = add(log, ConditionFlagged(condition=condition, fields=("prompts",)))
    for run in ("exp-a", "exp-b"):
        for number in range(3):
            replay = SentinelRecorded(
                condition=condition, run=run, department="retail", task_id=str(number),
                episode_id=f"{run}-s{number}", passed=True, condition_passed=(True, number != 0),
            )  # fmt: skip
            log = add(log, replay)
    return log


OUT = ROOT / "web" / "tests" / "fixtures" / "lab-cards"


def moved(log: Log, run: str, hours: float) -> Log:
    """The same events as the run `run`, `hours` later, so the cards order by last change."""
    found: Log = ()
    for envelope in log:
        found = append(
            found, run=run, at=envelope.at + timedelta(hours=hours), actor=envelope.actor,
            payload=envelope.payload,
        )  # fmt: skip
    return found


def main() -> None:
    baselines = baselines_log()
    accounts = baseline_accounts(baselines)
    stop = ComparisonArmStopped(
        layer="prompt", block=0, decision="graduated", tasks=5, wins=5, losses=0, p_better=0.98
    )
    # A run's log opens with `RunStarted`; the comparison test's log starts at its registration.
    comparison = add((), run_started(PROFILE))
    for envelope in start(registered()):
        comparison = add(comparison, envelope.payload)
    comparison = episodes(8, 2, add(comparison, stop))
    runs = (
        ("dev-local_smoke-20261021T093744", moved(episodes(0, 9), "dev", 40)),
        ("baseline-retail-v2", moved(episodes(5, 1), "baseline-retail-v2", 30)),
        ("cmp-s0-prompt", moved(comparison, "cmp-s0-prompt", 20)),
        ("exp-layers-test-layers-s0", moved(episodes(7, 3, finished_run(), judged=True), "exp-layers-test-layers-s0", 10)),
        ("baseline-retail-v1", moved(episodes(4, 0), "baseline-retail-v1", 5)),
    )
    cards = tuple(run_card(run, log, accounts) for run, log in runs)
    view = RunsView(following=runs[0][0], runs=cards)
    tasks = {"retail": tuple(task(str(n)) for n in range(5))}
    found = baselines_view(baselines, lineages(), PROFILE, tasks)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "runs.json").write_text(view.model_dump_json(indent=2) + "\n")
    (OUT / "baselines.json").write_text(found.model_dump_json(indent=2) + "\n")
    # `/api/runs/{run}` for each run, the drill-down (B055.21).
    details = OUT / "details"
    details.mkdir(exist_ok=True)
    for (run, log), found_card in zip(runs, cards, strict=True):
        detail = run_detail(found_card, log, following=run == view.following)
        (details / f"{run}.json").write_text(detail.model_dump_json(indent=2) + "\n")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(cards)} runs, {len(found.baselines)} lineages")
    if "--data" in sys.argv:
        data = Path(sys.argv[sys.argv.index("--data") + 1])
        logs = (*runs[1:], ("baselines", baselines))
        for hours, (run, log) in enumerate(logs, start=24):
            path = data / run / "events.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(envelope_json(e) + "\n" for e in log))
            past = time.time() - hours * 3600
            os.utime(path, (past, past))
        print(f"wrote {len(logs)} logs into {data}")


if __name__ == "__main__":
    main()
