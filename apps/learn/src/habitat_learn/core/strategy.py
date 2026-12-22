"""The strategy's part in an agent's instructions (design note 159, "How steps 4 and 5 are
built": B159.97). Pure.

The lab agent's strategy is a text with one part an agent. Control sends an agent's part with
its ask; it is added to that agent's instructions under one heading. With no part the
instructions are the agent's own, unchanged.
"""

from typing import Final

HEADING: Final = "From the lab agent's strategy"


def with_strategy(instructions: str, strategy: str) -> str:
    """B159.97: the agent's instructions with the strategy's part for it under the heading;
    the instructions as they are when the part is empty."""
    part = strategy.strip()
    if not part:
        return instructions
    return f"{instructions}\n\n{HEADING}:\n{part}"
