"""The grader's command line (design notes 014 and 017).

    python -m habitat_grader validate --workspace DIR [--department D]
    python -m habitat_grader splits draw --workspace DIR
    python -m habitat_grader baselines lock --workspace DIR

`draw` and `lock` write into the workspace's constitution: a person reviews and commits
the result.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from habitat_core.problems import Problems

from habitat_grader.shell import selftest
from habitat_grader.shell.context import FLOOR_FILE, GraderContext, load_context
from habitat_grader.shell.logs import quieten_tau


def _echo(line: str) -> None:
    print(line, flush=True)


def _fail(problems: Problems) -> int:
    for problem in problems:
        print(problem.render(), file=sys.stderr)
    return 2


def _context(workspace: Path, department: str | None) -> GraderContext | Problems:
    context = load_context(workspace.resolve())
    if isinstance(context, tuple) or department is None:
        return context
    if department not in context.departments:
        from habitat_core.problems import Problem

        return (Problem(code="unknown_department", message=f"no department {department!r}"),)
    departments = {department: context.departments[department]}
    return GraderContext(
        root=context.root,
        workspace=context.workspace,
        departments=departments,
        gate=context.gate,
        split_policy=context.split_policy,
        split_lock=context.split_lock,
        baselines=context.baselines,
        floor=context.floor,
    )


def _write(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")


def validate(args: argparse.Namespace) -> int:
    context = _context(args.workspace, args.department)
    if isinstance(context, tuple):
        return _fail(context)
    passed = True
    for stage in selftest.run_all(context, progress=_echo if args.verbose else selftest._silent):  # pyright: ignore[reportPrivateUsage]
        mark = "ok  " if stage.passed else "FAIL"
        _echo(f"{mark}  {stage.name}")
        for line in stage.lines:
            _echo(f"      {line}")
        for problem in stage.problems[:20]:
            _echo(f"      {problem.render()}")
        passed = passed and stage.passed
    return 0 if passed else 1


def splits_draw(args: argparse.Namespace) -> int:
    context = _context(args.workspace, None)
    if isinstance(context, tuple):
        return _fail(context)
    lock = selftest.draw_splits(context)
    if isinstance(lock, tuple):
        return _fail(lock)
    path = context.constitution / "splits.lock.json"
    _write(path, lock.model_dump(mode="json"))
    for department, split in sorted(lock.departments.items()):
        _echo(f"{department}: {len(split.train)}/{len(split.validation)}/{len(split.test)}")
    _echo(f"wrote {path}: a constitution file; review and commit it")
    return 0


def baselines_lock(args: argparse.Namespace) -> int:
    context = _context(args.workspace, None)
    if isinstance(context, tuple):
        return _fail(context)
    if context.split_lock is None:
        _echo("draw the splits first: `habitat splits draw`")
        return 2
    floor = selftest.compute_floor(context, progress=_echo)
    if isinstance(floor, tuple):
        return _fail(floor)
    path = context.constitution / FLOOR_FILE
    _write(path, floor.model_dump(mode="json"))
    for line in selftest.floor_lines(context, floor):
        _echo(line)
    _echo(f"wrote {path}: a constitution file; review and commit it")
    return 0


def tools_lock(args: argparse.Namespace) -> int:
    """Design note 076: the agent-side tools each department's badge grants."""
    from habitat_core.tool_grants import TOOL_LOCK_FILE

    from habitat_grader.shell.tool_lock import tool_lock

    context = _context(args.workspace, None)
    if isinstance(context, tuple):
        return _fail(context)
    lock = tool_lock(context)
    path = context.constitution / TOOL_LOCK_FILE
    _write(path, lock.model_dump(mode="json"))
    for department, tools in sorted(lock.departments.items()):
        _echo(f"{department}: {len(tools)} tools")
    _echo(f"wrote {path}: a constitution file; review the tools it grants and commit it")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="habitat-grader")
    commands = root.add_subparsers(dest="command", required=True)
    check = commands.add_parser("validate", help="Run the grader tests on a workspace.")
    check.add_argument("--workspace", type=Path, required=True)
    check.add_argument("--department")
    check.add_argument("--verbose", action="store_true")
    check.set_defaults(run=validate)
    splits = commands.add_parser("splits").add_subparsers(dest="action", required=True)
    drawn = splits.add_parser("draw", help="Draw splits.lock.json from splits.yaml.")
    drawn.add_argument("--workspace", type=Path, required=True)
    drawn.set_defaults(run=splits_draw)
    baselines = commands.add_parser("baselines").add_subparsers(dest="action", required=True)
    locked = baselines.add_parser("lock", help="Lock the floor into baselines.lock.json.")
    locked.add_argument("--workspace", type=Path, required=True)
    locked.set_defaults(run=baselines_lock)
    tools = commands.add_parser("tools").add_subparsers(dest="action", required=True)
    granted = tools.add_parser("lock", help="Lock the agent-side tools into tools.lock.json.")
    granted.add_argument("--workspace", type=Path, required=True)
    granted.set_defaults(run=tools_lock)
    return root


def main(argv: list[str] | None = None) -> int:
    quieten_tau(os.environ)
    args = parser().parse_args(argv)
    return int(args.run(args))


if __name__ == "__main__":
    sys.exit(main())
