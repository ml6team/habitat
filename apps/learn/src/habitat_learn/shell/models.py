# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false
# pyright: reportMissingTypeStubs=false, reportUnknownArgumentType=false
"""The reflection models: one role each, reached through DSPy's LiteLLM engine (note 023).

A round builds its models through `Models`, which keeps every model it built with its
endpoint's role. DSPy records each call a model answered in that model's history, with the
usage its provider reported; the round puts the sum per role on its result (design note 100).

Design note 159 (B159.42): with a token cap, `Models` refuses a model's next call once the
models it built have used the cap, before the call is sent. The cap is any agent's: a run
builds its models through `Models(tokens=...)` and reads `capped` when it ends.

Design note 103: with the round's job API, `Models` asks control to admit every reflection call
before it is made, with its size and the round's count so far; a refusal stops the round. A
call the gateway refuses for its key's budget stops the round too, never retried or scored.
"""

from collections.abc import Callable
from typing import Any, Protocol

import dspy
from habitat_core.domain import ModelEndpoint
from habitat_core.episodes import Usage
from habitat_core.learning import AdmitRequest, JobRefused

from habitat_learn.core.admission import (
    admit_request,
    budget_refusal,
    max_output,
    prompt_text,
)
from habitat_learn.core.attempts import stopped_at_limit
from habitat_learn.core.usage import round_usage, tokens_of
from habitat_learn.shell.jobs import RoundStopped

Prompt = str | list[dict[str, Any]]


class TextModel(Protocol):
    """GEPA's reflection model: a prompt (text or chat messages) in, the reply text out."""

    def __call__(self, prompt: Prompt) -> str: ...


class Admission(Protocol):
    """Control's job API as a model call sees it (design note 103): returns when the call is
    admitted, raises `RoundStopped` when it is refused."""

    def admit(self, request: AdmitRequest) -> None: ...


class GatewayBudgetSpent(RoundStopped):
    """The gateway answered a reflection call 429 with the budget marker (design note 103,
    B103.5): the role's key is past its budget. The call is not retried, and like control's
    refusal it derives from BaseException, so GEPA cannot score it; the round stops with
    `stopped: gateway_budget` and the candidates of its finished iterations."""

    def __init__(self, role: str, answer: str) -> None:
        super().__init__(
            JobRefused(
                cause="gateway_budget",
                text=f"the gateway refused a {role} call, its key's budget is spent: "
                f"{answer[:200]}",
            )
        )


class TokenCapError(Exception):
    """A model call refused because the run's models have used its token cap (design note
    159, B159.42). The call was not sent."""

    def __init__(self, cap: int, used: int) -> None:
        super().__init__(f"token cap of {cap} reached: {used} tokens used, the call is not sent")
        self.cap = cap
        self.used = used


def language_model(endpoint: ModelEndpoint) -> dspy.LM:
    params: dict[str, Any] = dict(endpoint.params)
    return dspy.LM(
        model=endpoint.model,
        api_base=endpoint.base_url,
        api_key=endpoint.api_key or "unused",
        cache=False,
        engine="litellm",
        **params,
    )


def text_model(lm: Any) -> TextModel:
    """GEPA's reflection model over `lm`: a prompt (text or chat messages) in, the reply text
    out."""

    def call(prompt: Prompt) -> str:
        outputs = lm(prompt) if isinstance(prompt, str) else lm(messages=prompt)
        first = outputs[0] if outputs else ""
        return str(first.get("text", "")) if isinstance(first, dict) else str(first)

    return call


class Models:
    """Every language model a round builds, with its endpoint's role (design note 100).
    `build` makes the model for an endpoint: DSPy's LiteLLM engine, or a stand-in in tests.
    `admission` is the round's job API (design note 103); none for a caller without one, whose
    calls are made unadmitted, as before. `tokens` is the cap on the input and output tokens of
    every model built here together (design note 159, B159.42); none for no cap."""

    def __init__(
        self,
        build: Callable[[ModelEndpoint], Any] = language_model,
        admission: Admission | None = None,
        tokens: int | None = None,
    ) -> None:
        self._build = build
        self._admission = admission
        self._tokens = tokens
        self._built: list[tuple[str, Any]] = []
        # The first call the cap refused; none while no call was.
        self.capped: TokenCapError | None = None

    def lm(self, endpoint: ModelEndpoint) -> Any:
        found = self._build(endpoint)
        self._built.append((endpoint.role, found))
        if self._tokens is not None:
            self._cap(found, self._tokens)
        return found

    def tokens_used(self) -> int:
        """The input and output tokens of every call of every model built so far."""
        return tokens_of(self.usage())

    def _cap(self, lm: Any, cap: int) -> None:
        """B159.42: `lm` refusing a call once the models built here have used `cap` tokens.
        The check runs where the model sends its request (`forward`, and `aforward` for an
        asynchronous caller), so a refused call reaches no provider and leaves no history
        entry. Calls in flight at once are each checked against what was used when they
        began, so a batch may pass the cap by its own size."""

        def check() -> None:
            used = self.tokens_used()
            if used >= cap:
                refused = TokenCapError(cap, used)
                if self.capped is None:
                    self.capped = refused
                raise refused

        forward, aforward = lm.forward, getattr(lm, "aforward", None)

        def capped_forward(*args: Any, **kwargs: Any) -> Any:
            check()
            return forward(*args, **kwargs)

        lm.forward = capped_forward
        if aforward is not None:

            async def capped_aforward(*args: Any, **kwargs: Any) -> Any:
                check()
                return await aforward(*args, **kwargs)

            lm.aforward = capped_aforward

    def usage(self) -> tuple[Usage, ...]:
        """Every call of every model built so far, summed per role, from DSPy's histories."""
        return round_usage((role, list(lm.history)) for role, lm in self._built)

    def cut_off(self, role: str) -> bool:
        """Design note 138 (B138.2, B138.3): whether the last call of the newest model built
        for `role` stopped at its token limit, read from DSPy's history."""
        for found, lm in reversed(self._built):
            if found == role:
                history = list(getattr(lm, "history", ()))
                return bool(history) and stopped_at_limit(history[-1])
        return False

    def reflection(
        self, endpoint: ModelEndpoint, text: Callable[[Any], TextModel] = text_model
    ) -> TextModel:
        """GEPA's reflection model on `endpoint`, `text` over the model built for it (B103.4,
        B103.5). Before every call the job API is asked with the role, the prompt's estimated
        input, the maximum output and what this role's calls used so far; a refused call is
        never made. A call the gateway refuses for its key's budget raises
        `GatewayBudgetSpent`."""
        call = text(self.lm(endpoint))
        limit = max_output(endpoint.params)

        def reflect(prompt: Prompt) -> str:
            if self._admission is not None:
                used = next((u for u in self.usage() if u.role == endpoint.role), None)
                self._admission.admit(
                    admit_request(endpoint.role, prompt_text(prompt), limit, used)
                )
            try:
                return call(prompt)
            except Exception as error:
                answer = budget_refusal(error)
                if answer is None:
                    raise
                raise GatewayBudgetSpent(endpoint.role, answer) from error

        return reflect
