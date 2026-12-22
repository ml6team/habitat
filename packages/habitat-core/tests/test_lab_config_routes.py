"""Design note 132 §8 (B132.7): a lab configuration's id holds the routes it resolves to."""

from habitat_core.lab_types import LabConfig, lab_config_id


def test_two_configurations_equal_but_for_their_routes_differ() -> None:
    low = LabConfig(context="sha256:c", routes="sha256:low")
    none = LabConfig(context="sha256:c", routes="sha256:none")
    assert lab_config_id(low) != lab_config_id(none)


def test_a_configuration_without_routes_keeps_its_recorded_id() -> None:
    config = LabConfig(context="sha256:c")
    assert "routes" not in config.model_dump(mode="json")
    assert lab_config_id(config) == lab_config_id(LabConfig.model_validate({"context": "sha256:c"}))
