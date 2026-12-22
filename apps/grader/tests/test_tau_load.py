"""The gold-replay check discriminates: doing nothing fails, a tampered report alarms."""

from pathlib import Path

import pytest

pytestmark = pytest.mark.tau


def test_doing_nothing_fails_where_gold_writes(tau_data_dir: Path) -> None:
    from habitat_grader.core.verdict import GateBasis, Graded, gold_replay_gate, grade_episode
    from habitat_grader.shell import tau_load

    domain = "retail"
    task = next(
        t
        for t in tau_load.load_tasks(domain)
        if tau_load.task_basis(t) == ("DB", "NL_ASSERTION") and tau_load.gold_calls(t)
    )
    gold = tau_load.fresh_environment(domain, task)
    tau_load.execute_live(gold, tau_load.gold_calls(task))
    idle = tau_load.fresh_environment(domain, task)
    assert tau_load.state_digest(gold) != tau_load.state_digest(idle)

    gate = gold_replay_gate(tau_load.task_basis(task))
    assert isinstance(gate, GateBasis)
    outcome = grade_episode(
        recorded=tau_load.state_digest(idle),
        gold=tau_load.state_digest(gold),
        reported=tau_load.state_digest(idle),
        checks=(),
        task_basis=tau_load.task_basis(task),
        gate=gate,
    )
    assert isinstance(outcome, Graded)
    assert outcome.verdict.passed is False


def test_a_report_the_recorded_calls_do_not_produce_is_an_alarm(tau_data_dir: Path) -> None:
    from habitat_core.domain import TamperAlarm

    from habitat_grader.core.verdict import GateBasis, declare_gate_basis, grade_episode
    from habitat_grader.shell import tau_load

    task = tau_load.load_tasks("airline")[1]
    replay = tau_load.replay_gold_as_episode("airline", task)
    untouched = tau_load.state_digest(tau_load.fresh_environment("airline", task))
    gate = declare_gate_basis("task")
    assert isinstance(gate, GateBasis)
    outcome = grade_episode(
        recorded=replay.recorded,
        gold=replay.gold,
        reported=untouched if untouched != replay.recorded else "forged",
        checks=replay.checks,
        task_basis=replay.task_basis,
        gate=gate,
    )
    assert isinstance(outcome, TamperAlarm)
