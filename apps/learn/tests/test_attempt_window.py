"""Design note 138, amended 25 Oct 2026: an attempt's prompts fit the 4B's window. A playbook
change reads only the analysis's evidence, and the coding loop's chat clips its older
observations; loop 2's first playbook attempt sent 14,652 tokens to a 16,384-token model."""

from habitat_learn.core.attempts import PROMPT_LIMIT
from habitat_learn.shell.attempt_round import CLIPPED_OBSERVATION, fitted


def test_the_coding_chat_is_clipped_to_the_budget_oldest_first() -> None:
    messages: list[dict[str, object]] = [
        {"role": "system", "content": "s" * 2000},
        {"role": "user", "content": "brief " * 400},
        *({"role": "user", "content": "x" * 12_000} for _ in range(6)),
    ]
    found = fitted(messages)
    total = sum(len(str(m["content"])) for m in found)
    assert total <= PROMPT_LIMIT + 2 * 12_000
    assert found[0] == messages[0]
    assert found[1] == messages[1]
    assert found[-1] == messages[-1]
    assert found[-2] == messages[-2]
    assert len(str(found[2]["content"])) <= CLIPPED_OBSERVATION + 20


def test_a_chat_within_the_budget_is_left_whole() -> None:
    messages: list[dict[str, object]] = [{"role": "user", "content": "short"} for _ in range(5)]
    assert fitted(messages) == messages
