"""Design note 122 §4: a variant's customer style is appended to the τ user simulator's
instructions after the task's scenario, never replacing them."""

from habitat_pack_tau.customer import CHANNEL, STAY, simulator_instructions


def test_the_style_follows_the_scenario() -> None:
    found = simulator_instructions("Ask to cancel order 7.", "Impatient; short sentences.")
    assert found.startswith(f"{CHANNEL}\n\nAsk to cancel order 7.")
    assert found.endswith("Impatient; short sentences.")
    assert "\n\n" in found


def test_without_a_style_the_scenario_and_the_stay_clause_are_all() -> None:
    assert (
        simulator_instructions("Ask to cancel order 7.", None)
        == f"{CHANNEL}\n\nAsk to cancel order 7.\n\n{STAY}"
    )
    assert (
        simulator_instructions("Ask to cancel order 7.", "  ")
        == f"{CHANNEL}\n\nAsk to cancel order 7.\n\n{STAY}"
    )
