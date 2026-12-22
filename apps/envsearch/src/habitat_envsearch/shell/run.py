"""One environment round: the baseline once per task, then each arm in order (note 027).
The result names what the designer's model used (design note 100), and why the search stopped
early when the meter refused a designer call or its key's gateway budget is spent (design note
103): the search then ends with what it found so far. A request that asks for it proposes the
usable variant nearest the band when none lies in it (design note 144, B144.32)."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

from habitat_core.environment import curriculum, nearest_to_band
from habitat_core.lab_types import RoundStop
from habitat_core.learning import (
    STOPS,
    ArmResult,
    Proposal,
    SearchPolicy,
    SearchRequest,
    SearchResult,
)

from habitat_envsearch.core.search import Budget, Node, Rollouts, node, summary
from habitat_envsearch.shell.arms import (
    Progress,
    TaskSearch,
    run_abmcts,
    run_bandit,
    run_designer,
)
from habitat_envsearch.shell.jobs import SearchStopped
from habitat_envsearch.shell.ports import Designer, Evaluator, TaskView


def _brief(task: TaskView) -> str:
    return next((d.opening for d in task.baseline.digests if d.opening), "")


def _search_task(
    found: TaskSearch,
    arm: SearchPolicy,
    request: SearchRequest,
    designer: Designer | None,
    produced: list[Node],
) -> None:
    """One arm on one task; a designing arm's variants join `produced` for the bandit."""
    task_id = found.task.task_id
    if arm == "bandit":
        pool = [node(v, None, "planted", 0) for v in request.pool if v.task_id == task_id]
        run_bandit(found, [*produced, *pool], request.seed)
        return
    for planted in (v for v in request.pool if v.task_id == task_id):
        found.evaluate(planted, None, "planted")
    if designer is None:
        raise ValueError(f"the {arm} arm needs a designer model")
    if arm == "designer":
        run_designer(found, designer, request.band)
    else:
        run_abmcts(found, designer, request.seed)
    produced.extend(found.nodes)


def _arm_result(
    arm: SearchPolicy, nodes: list[Node], designs: int, request: SearchRequest
) -> ArmResult:
    proposals = (
        ()
        if arm == "bandit"
        else tuple(Proposal(variant=n.variant, parent=n.parent, operator=n.operator) for n in nodes)
    )
    scored = summary(nodes)
    chosen = curriculum(scored, request.band, request.keep)
    outside = False
    if not chosen and request.nearest_outside_band:
        # B144.32: every learning loop's environment step must propose a change.
        chosen = nearest_to_band(scored, request.band, request.keep)
        outside = bool(chosen)
    return ArmResult(
        arm=arm, proposals=proposals, curriculum=chosen, designs=designs, outside_band=outside
    )


def baselines(evaluator: Evaluator, tasks: Sequence[str], k: int) -> dict[str, Rollouts]:
    """B137.14: every target's baseline rollouts at once, in the targets' order."""
    if not tasks:
        return {}

    def one(task: str) -> Rollouts:
        return evaluator.rollouts(task, None, k, "baseline")

    with ThreadPoolExecutor(max_workers=len(tasks), thread_name_prefix="baseline") as pool:
        found = list(pool.map(one, tasks))
    return dict(zip(tasks, found, strict=True))


def search(
    request: SearchRequest,
    designer: Designer | None,
    evaluator: Evaluator,
    progress: Progress = lambda _: None,
) -> SearchResult:
    k = request.budget.k
    tasks: dict[str, TaskView] = {}
    for task_id, baseline in baselines(evaluator, request.tasks, k).items():
        view = TaskView(department=request.department, task_id=task_id, brief="", baseline=baseline)
        tasks[task_id] = view.model_copy(update={"brief": _brief(view)})
        progress(f"baseline {task_id}: {baseline.passes}/{baseline.gradable}")
    produced: dict[str, list[Node]] = {task_id: [] for task_id in request.tasks}
    results: list[ArmResult] = []
    stopped: RoundStop | None = None
    for arm in request.arms:
        nodes: list[Node] = []
        designs = 0
        for task_id, task in tasks.items():
            found = TaskSearch(
                task=task,
                arm=arm,
                budget=Budget(rollouts=request.budget.rollouts, designs=request.budget.designs),
                k=k,
                evaluator=evaluator,
                progress=progress,
            )
            try:
                _search_task(found, arm, request, designer, produced[task_id])
            except SearchStopped as stop:  # B103.4, B103.5: never a scored rollout
                stopped = STOPS[stop.refused.cause]
                progress(f"{arm} {task_id}: search stopped: {stop.refused.text}")
            nodes.extend(found.nodes)
            designs += found.budget.spent_designs
            if stopped is not None:
                break
        results.append(_arm_result(arm, nodes, designs, request))
        progress(f"{arm}: {len(nodes)} variants, curriculum {len(results[-1].curriculum)}")
        if stopped is not None:
            break
    return SearchResult(
        arms=tuple(results), usage=designer.usage() if designer else (), stopped=stopped
    )
