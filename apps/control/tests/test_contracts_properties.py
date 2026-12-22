"""Laws of the contract run's spend cap (design note 087): B087.2 as a property. It reads
the reference workspace and `gateway/contracts.yaml` from the checkout."""

import functools
from dataclasses import dataclass
from pathlib import Path

import pytest
from habitat_core.workspace import Workspace
from habitat_sdk.workspace import load_workspace
from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_control.core import contracts as core
from habitat_control.shell import contracts as shell

REPO = Path(__file__).resolve().parents[3]
REFERENCE = REPO / "examples" / "commerce-demo"

pytestmark = pytest.mark.checkout


@dataclass(frozen=True)
class Fixtures:
    workspace: Workspace
    prompts: core.ProbePrompts
    contracts: core.Contracts
    probes: tuple[core.Probe, ...]


@functools.cache
def fixtures() -> Fixtures:
    """Read from the checkout when a test runs, not when the module is collected: an image's
    test stage collects this module and deselects it as `checkout`."""
    workspace = load_workspace(REFERENCE)
    assert isinstance(workspace, Workspace), workspace
    prompts = shell.load_prompts()
    plan = shell.plan_probes(workspace, REFERENCE, "fast", prompts)
    assert isinstance(plan, core.ProbePlan), plan
    contracts = shell.load_contracts(REPO / "gateway" / "contracts.yaml")
    return Fixtures(workspace, prompts, contracts, plan.probes)


@settings(max_examples=80, deadline=None)
@given(
    st.floats(0, 0.6, allow_nan=False),
    st.floats(0.05, 1.0, allow_nan=False),
    st.floats(0.0, 1.0, allow_nan=False),
)
def test_b087_2_the_recorded_spend_never_passes_the_cap(
    cap: float, input_share: float, output_share: float
) -> None:
    """Whatever the cap, and whatever answers within their probe's bounds, the run's
    recorded spend stays within it, and every sent call's cost is within its worst case."""

    def send(probe: core.Probe) -> core.Reply:
        prompt = max(1, int(core.input_bound(probe) * input_share))
        output = int(probe.max_tokens * output_share)
        usage = {"prompt_tokens": prompt, "completion_tokens": output}
        body = {
            "choices": [{"message": {"role": "assistant", "content": '{"score": 1}'}}],
            "usage": {**usage, "total_tokens": prompt + output},
        }
        return core.Reply(status=200, body=body, seconds=0.1)

    found = fixtures()
    run = core.run_probes(
        found.probes,
        send,
        prices=found.workspace.prices,
        contracts=found.contracts,
        cap=cap,
        prompts=found.prompts,
    )
    assert run.spent <= cap + 1e-9
    for verdict in run.verdicts:
        if verdict.kind == "call" and verdict.sent:
            assert verdict.cost is not None
            assert verdict.worst_case is not None
            assert verdict.cost <= verdict.worst_case + 1e-12
