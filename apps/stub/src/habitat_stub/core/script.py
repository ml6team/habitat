"""What the stub answers, as data it loads (design note 068). Pure.

A script maps each model name to a persona: an agent, a customer or a text model. Each
persona has its lines and its timing. A calibration (note 088) gives a persona recorded
samples, each a call's latency with its output and thinking tokens, and the characters per
token of the roles it stands in for. The script's throttle rate, capacity and cache settings
apply to every model.
"""

from typing import Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

STOP: Final = "###STOP###"
Step = Literal["call", "say"]


class Value(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Timing(Value):
    """A call's latency in seconds: drawn uniformly from [low, high], or from `recorded`
    latencies when there are any."""

    low: float = Field(default=1.0, ge=0)
    high: float = Field(default=3.0, ge=0)
    recorded: tuple[float, ...] = ()

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.high < self.low:
            raise ValueError("high must not be below low")
        if any(r < 0 for r in self.recorded):
            raise ValueError("recorded latencies are not negative")
        return self


class Sample(Value):
    """One recorded call (note 088): its latency in seconds, every billed output token
    (thinking included, as OpenAI's `completion_tokens` counts them) and the thinking part."""

    latency: float = Field(ge=0)
    output_tokens: int = Field(ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _reasoning_within_output(self) -> Self:
        if self.reasoning_tokens > self.output_tokens:
            raise ValueError("reasoning tokens are part of the output tokens")
        return self


class Persona(Value):
    """How one model answers. An agent follows `plan` on resolve prompts, saying `lines` in
    turn and `closing` once they are spent; a customer says `lines` in turn, then `closing`
    (τ's stop marker); a text model answers `lines[0]`. With `samples`, each call takes one
    recorded sample's latency and output tokens instead of `timing` and the answer's length."""

    kind: Literal["agent", "customer", "text"]
    timing: Timing = Timing()
    lines: tuple[str, ...] = Field(min_length=1)
    closing: str = Field(min_length=1)
    plan: tuple[Step, ...] = ()
    # Design note 127 §4: what a customer writes when a journey's visit asks for its handover
    # note after the conversation.
    handover: str = "Visited the company; the errand is handled and nothing is open."
    # Gemini bills thinking as output; M2b measures it per role.
    reasoning_tokens: int = Field(default=0, ge=0)
    # Design note 088: a calibration's recorded calls, and the recorded tokenizer's ratio.
    samples: tuple[Sample, ...] = ()
    chars_per_token: float | None = Field(default=None, gt=0)


class StubScript(Value):
    version: Literal[0] = 0
    seed: int = 0
    # Share of calls answered 429, and the calls in flight above which every call is.
    throttle_rate: float = Field(default=0.0, ge=0, le=1)
    capacity: int | None = Field(default=None, ge=1)
    throttle_seconds: float = Field(default=0.05, ge=0)
    # Implicit prefix caching: from 4,096 tokens per prompt.
    chars_per_token: float = Field(default=4, gt=0)
    cache_block_tokens: int = Field(default=128, ge=1)
    cache_min_tokens: int = Field(default=4096, ge=0)
    models: dict[str, Persona] = Field(min_length=1)


AGENT_LINES: Final = (
    "Thanks for reaching out. Could you tell me your name and zip code?",
    "Thank you. Let me look into that for you.",
    "I have checked the details on my side.",
    "Is there anything else I can help you with?",
)
CUSTOMER_LINES: Final = (
    "Hi, I need some help with my account.",
    "My name is Alex Morgan and my zip code is 12345.",
    "I would like to change something about my order.",
    "Yes, please go ahead.",
    "Thank you, that is all.",
)


def default_script(timing: Timing | None = None) -> StubScript:
    """The script the stub ships with: about 15 calls per τ episode (note 068)."""
    found = timing or Timing()
    agent = Persona(
        kind="agent",
        timing=found,
        plan=("call", "say", "call", "say", "call", "say"),
        lines=AGENT_LINES,
        closing="Thank you for contacting us. Goodbye.",
    )
    text = Persona(kind="text", timing=found, lines=("Noted.",), closing="Noted.")
    return StubScript(
        models={
            "stub-agent": agent,
            # Design note 099: the larger model a model option names, played by the same
            # persona and priced as that model, so offline an option changes the cost only.
            "stub-agent-flash": agent,
            "stub-customer": Persona(
                kind="customer", timing=found, lines=CUSTOMER_LINES, closing=STOP
            ),
            "stub-text": text,
            "stub-person": text,
            # The `test` profile's model name, so a test-profile stack answers too.
            "fake-model": text,
        }
    )
