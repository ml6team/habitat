"""Usage with the hosted models' shape: input, cached input and output tokens (note 068).
Pure.

Tokens are estimated from characters. Cached input models implicit prefix caching: the
prompt in blocks, each named by the digest of the whole prefix up to its end; the leading
blocks seen before for the same model are cached, counted only from the minimum. A
calibrated persona (note 088) counts at its recorded characters per token and reports a
recorded sample's output and thinking tokens.
"""

import hashlib
import math
from collections.abc import Container

from pydantic import Field

from habitat_stub.core.script import Persona, Sample, StubScript, Value


def tokens(text: str, chars_per_token: float) -> int:
    return math.ceil(len(text) / chars_per_token)


def persona_script(script: StubScript, persona: Persona) -> StubScript:
    """The script as one persona counts: at its recorded characters per token, if any."""
    if persona.chars_per_token is None:
        return script
    return script.model_copy(update={"chars_per_token": persona.chars_per_token})


def prefix_blocks(text: str, script: StubScript) -> tuple[str, ...]:
    """The digest of every whole block's prefix, in order."""
    size = max(1, round(script.cache_block_tokens * script.chars_per_token))
    digest = hashlib.sha256()
    found: list[str] = []
    for start in range(0, len(text) - size + 1, size):
        digest.update(text[start : start + size].encode("utf-8"))
        found.append(digest.copy().hexdigest())
    return tuple(found)


def cached_tokens(blocks: tuple[str, ...], seen: Container[str], script: StubScript) -> int:
    """Leading blocks seen before, in tokens; none below the cache's minimum."""
    leading = 0
    for block in blocks:
        if block not in seen:
            break
        leading += 1
    cached = leading * script.cache_block_tokens
    return cached if cached >= script.cache_min_tokens else 0


class Usage(Value):
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)

    def openai(self) -> dict[str, object]:
        """The OpenAI usage object LiteLLM and the rollout read."""
        return {
            "prompt_tokens": self.input_tokens,
            "completion_tokens": self.output_tokens,
            "total_tokens": self.input_tokens + self.output_tokens,
            "prompt_tokens_details": {"cached_tokens": self.cached_input_tokens},
            "completion_tokens_details": {"reasoning_tokens": self.reasoning_tokens},
        }


def usage(
    prompt: str,
    answer: str,
    cached: int,
    reasoning: int,
    script: StubScript,
    sample: Sample | None = None,
) -> Usage:
    """Input from the prompt; output from the answer and the persona's thinking, or, for a
    calibrated persona, the recorded sample's output and thinking tokens (note 088)."""
    total = tokens(prompt, script.chars_per_token)
    return Usage(
        input_tokens=total,
        cached_input_tokens=min(cached, total),
        output_tokens=(
            sample.output_tokens
            if sample is not None
            else tokens(answer, script.chars_per_token) + reasoning
        ),
        reasoning_tokens=sample.reasoning_tokens if sample is not None else reasoning,
    )
