"""Design note 159 §3 (B159.35), found on the first live run: the diagnostic agent's model calls
carry a meter tag. A call without one, answered while a run is metered, stops that run."""

import dataclasses
from pathlib import Path

from habitat_core.meter import parse_tag
from habitat_core.traces import meter_tag_of

from habitat_control.dataset_cli import diagnostic_endpoints

from .fake_services import copy_reference, settings_for


def test_b15935_both_models_of_the_diagnostic_agent_send_the_harness_accounts_tag(
    tmp_path: Path,
) -> None:
    found = settings_for(copy_reference(tmp_path), tmp_path / "runs")
    keys = {role: f"hab-key-{role}" for role in found.workspace.models.roles}
    settings = dataclasses.replace(
        found, profile="workstation_fast", transport="gateway",
        gateway_url="http://gateway:3000", keys=keys,
    )  # fmt: skip
    model, second = diagnostic_endpoints(settings, "claude-code", "an experiment")
    assert model.role == "reflect.gepa@claude-code"
    # Design note 164: the second model reads on the agent's own route.
    assert second.role == "read.diagnostic"
    for endpoint in (model, second):
        tag = parse_tag(meter_tag_of(endpoint))
        assert tag is not None
        assert (tag.account, tag.work) == ("harness", "diagnose-an-experiment")
