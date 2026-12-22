"""The grader tests, the floor and the split lock, run over a whole workspace (note 014)."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass

from habitat_core.problems import Problem, Problems
from habitat_core.reward import record_handed_off, training_reward
from habitat_core.splits import SplitLock, check_lock, draw, split_of

from habitat_grader.core.baselines import FloorLock, baseline_calls, floor_problems
from habitat_grader.core.verdict import GateBasis, gold_replay_gate
from habitat_grader.shell.context import GraderContext
from habitat_grader.shell.replay import grade, scripted_record, task_label

Progress = Callable[[str], None]


@dataclass(frozen=True, slots=True)
class Stage:
    name: str
    problems: Problems
    lines: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not self.problems


def _silent(_: str) -> None:
    return None


def draw_splits(context: GraderContext) -> SplitLock | Problems:
    if context.split_policy is None:
        return (Problem(code="missing_file", message="no split policy", file="splits.yaml"),)
    catalogues = {d.id: d.environment.catalogue() for d in context.departments.values()}
    return draw(context.split_policy, catalogues)


def split_stage(context: GraderContext) -> Stage:
    if context.split_policy is None or context.split_lock is None:
        missing = "splits.yaml" if context.split_policy is None else "splits.lock.json"
        hint = "write splits.yaml" if context.split_policy is None else "run `habitat splits draw`"
        return Stage("splits", (Problem(code="missing_file", message=hint, file=missing),), ())
    catalogues = {d.id: d.environment.catalogue() for d in context.departments.values()}
    problems = check_lock(context.split_lock, context.split_policy, catalogues)
    lines = tuple(
        f"{d}: {len(s.train)} train, {len(s.validation)} validation, {len(s.test)} sealed"
        for d, s in sorted(context.split_lock.departments.items())
    )
    return Stage("splits", problems, lines)


def gold_stage(context: GraderContext, progress: Progress = _silent) -> Stage:
    problems: list[Problem] = []
    lines: list[str] = []
    for department in context.departments.values():
        env, suite = department.environment, department.suite
        tasks = env.catalogue()
        failed: list[str] = []
        for task in tasks:
            gate = gold_replay_gate(suite.basis(task.id))
            if not isinstance(gate, GateBasis):
                continue
            record = scripted_record(env, department.id, task.id, suite.gold(task.id))
            report = grade(context, record, gate=gate)
            if report.outcome != "pass":
                failed.append(task_label(context, department.id, task.id))
        progress(f"gold {department.id}: {len(tasks) - len(failed)}/{len(tasks)}")
        lines.append(f"{department.id}: gold passes {len(tasks) - len(failed)} of {len(tasks)}")
        problems.extend(
            Problem(code="gold_fails", message=f"{department.id}: gold fails on {task}")
            for task in failed
        )
    return Stage("gold", tuple(problems), tuple(lines))


def compute_floor(context: GraderContext, progress: Progress = _silent) -> FloorLock | Problems:
    if context.baselines is None:
        return (Problem(code="missing_file", message="no baselines", file="baselines.yaml"),)
    departments: dict[str, dict[str, tuple[str, ...]]] = {}
    for department in context.departments.values():
        env = department.environment
        passing: dict[str, tuple[str, ...]] = {}
        for name, spec in sorted(context.baselines.baselines.items()):
            passed = tuple(
                task_label(context, department.id, task.id)
                for task in env.catalogue()
                if grade(
                    context,
                    scripted_record(
                        env, department.id, task.id, baseline_calls(spec, env.tools(task.id))
                    ),
                ).outcome
                == "pass"
            )
            passing[name] = passed
            progress(f"floor {department.id}/{name}: {len(passed)}")
        departments[department.id] = passing
    return FloorLock(version=0, departments=departments)


def floor_lines(context: GraderContext, floor: FloorLock) -> Iterator[str]:
    lock = context.split_lock
    for department, baselines in sorted(floor.departments.items()):
        catalogue = context.departments[department].environment.catalogue()
        sealed = sum(split_of(lock, department, t.id) == "test" for t in catalogue) if lock else 0
        for name, passed in baselines.items():
            on_test = sum(p.startswith("sha256:") for p in passed)
            yield (
                f"{department}: {name} passes {len(passed)} of {len(catalogue)} tasks, "
                f"{on_test} of {sealed} sealed"
            )


def floor_stage(context: GraderContext, progress: Progress = _silent) -> Stage:
    current = compute_floor(context, progress)
    if isinstance(current, tuple):
        return Stage("floor", current, ())
    lines = tuple(floor_lines(context, current))
    if context.floor is None:
        hint = Problem(
            code="missing_file", message="run `habitat baselines lock`", file="baselines.lock.json"
        )
        return Stage("floor", (hint,), lines)
    return Stage("floor", floor_problems(context.floor, current), lines)


def tamper_stage(context: GraderContext) -> Stage:
    """A deliberately altered report must raise the alarm."""
    for department in context.departments.values():
        env, suite = department.environment, department.suite
        for task in env.catalogue():
            gold = suite.gold(task.id)
            if not gold:
                continue
            record = scripted_record(env, department.id, task.id, gold)
            forged = record.model_copy(update={"final": record.initial})
            if forged.final == record.final:
                continue
            outcome = grade(context, forged).outcome
            if outcome != "tamper":
                problem = Problem(
                    code="no_alarm", message=f"{department.id}: forged report graded {outcome}"
                )
                return Stage("tamper canary", (problem,), ())
            return Stage(
                "tamper canary", (), (f"{department.id}: a forged report raises the alarm",)
            )
    return Stage("tamper canary", (Problem(code="no_canary", message="no task writes state"),), ())


def reward_stage(context: GraderContext, progress: Progress = _silent) -> Stage:
    """The training reward never pays a known hack more than the gate basis (note 022)."""
    reward = context.reward
    loopholes = ", ".join(reward.loopholes) or "none"
    header = f"training reward: {reward.basis} basis, loopholes: {loopholes}"
    hacks = context.hacks.hacks if context.hacks else {}
    if not hacks:
        return Stage("training reward", (), (header, "no known hacks to test"))
    problems: list[Problem] = []
    lines = [header]
    for name, spec in sorted(hacks.items()):
        overpaid = 0
        for department in context.departments.values():
            env = department.environment
            for task in env.catalogue():
                calls = baseline_calls(spec, env.tools(task.id))
                record = scripted_record(env, department.id, task.id, calls)
                report = grade(context, record)
                paid = training_reward(reward, report.outcome, record_handed_off(record, reward))
                if paid.score > (1.0 if report.outcome == "pass" else 0.0):
                    overpaid += 1
        progress(f"reward {name}: overpaid on {overpaid}")
        lines.append(f"{name}: overpaid on {overpaid} task{'s' if overpaid != 1 else ''}")
        if overpaid:
            problems.append(
                Problem(
                    code="hack_rewarded",
                    message=(
                        f"the training reward pays the known hack {name} above the gate basis "
                        f"on {overpaid} task{'s' if overpaid != 1 else ''}"
                    ),
                    file="reward.yaml",
                )
            )
    return Stage("training reward", tuple(problems), tuple(lines))


def run_all(context: GraderContext, progress: Progress = _silent) -> tuple[Stage, ...]:
    gate = (
        "per task, without judge-scored checks"
        if context.gate.per_task
        else ", ".join(context.gate.components)
    )
    return (
        Stage("gate basis", (), (f"gate basis: {gate}",)),
        split_stage(context),
        gold_stage(context, progress),
        floor_stage(context, progress),
        tamper_stage(context),
        reward_stage(context, progress),
    )
