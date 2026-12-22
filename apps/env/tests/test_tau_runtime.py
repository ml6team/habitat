"""B013 with τ: every gold trajectory, played through the runtime, reaches the gold state.

Agent-side gold calls go through the MCP handler's path (`Runtime.call_tool`), customer-side
calls through the human seat, so the runtime's own session code is what is exercised.
"""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from habitat_core.episodes import chain_problems

pytestmark = pytest.mark.tau

REFERENCE = Path(__file__).resolve().parents[3] / "examples" / "commerce-demo"


def test_b013_gold_through_the_runtime_reaches_gold(tau_data_dir: Path) -> None:
    from habitat_env.shell.config import load_runtime
    from habitat_env.shell.runtime import CustomerInput, Runtime, SessionRequest

    runtime = load_runtime(REFERENCE, sealed_token="gate")
    assert isinstance(runtime, Runtime)
    failures: list[str] = []

    async def play(department: Any, task_id: str) -> None:
        env = department.environment
        suite = department.module.evaluation(env)
        request = SessionRequest(department=department.id, task_id=task_id, counterpart="human")
        opened = await runtime.open(request, token="gate")
        for call in suite.gold(task_id):
            if call.side == "agent":
                await runtime.call_tool(opened.session_id, department.id, call.name, call.arguments)
            else:
                given = CustomerInput(tool=call.name, arguments=call.arguments)
                await runtime.customer(opened.session_id, given)
        record = await runtime.close(opened.session_id, "agent_closed")
        gold = env.reset(task_id, 0)
        for call in suite.gold(task_id):
            gold = env.step(gold, call).state
        if record.final != gold.digest or chain_problems(record.calls, record.initial):
            failures.append(f"{department.id}/{task_id}")

    async def all_tasks() -> int:
        count = 0
        for department in runtime.departments.values():
            for task in department.environment.catalogue():
                await play(department, task.id)
                count += 1
        return count

    played = asyncio.run(all_tasks())
    assert played == 375
    assert failures == []
