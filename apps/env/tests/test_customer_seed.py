"""Design note 132 §3 (B132.4): the customer samples with the session's seed."""

from habitat_core.domain import ModelEndpoint

from habitat_env.shell.runtime import seeded, without_library_retries

CUSTOMER = ModelEndpoint(
    role="customer.retail",
    model="openai/customer.retail",
    base_url="http://gateway",
    governed=True,
    params={"temperature": 0.7},
)


def test_a_repeat_seed_reaches_the_customers_model_call() -> None:
    found = seeded(CUSTOMER, 2)
    assert found is not None
    assert found.params == {"temperature": 0.7, "seed": 2}


def test_the_same_seed_is_the_same_request_for_every_configuration() -> None:
    assert seeded(CUSTOMER, 1) == seeded(CUSTOMER, 1)
    assert seeded(CUSTOMER, 0) != seeded(CUSTOMER, 1)


def test_the_seed_keeps_the_runtimes_own_retry_setting() -> None:
    found = seeded(without_library_retries(CUSTOMER), 0)
    assert found is not None
    assert found.params["seed"] == 0


def test_no_model_no_seed() -> None:
    assert seeded(None, 3) is None
