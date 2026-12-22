"""The screen asks the rollout's `/step` again when it answers 503 (B141.6: "a model, a tool
route or the sandbox that cannot be reached answers 503, which the caller may ask again").

The overnight run of 20 Nov 2026: learning loop 3's harness step screened a generated plugin
with 24 asks in flight against a sandbox pool of four; the pool refused the sessions it had
no sandbox for, the rollout answered 503, and the screen failed the step three times."""

import httpx
import pytest

from habitat_control.shell.lab_stack import post_step

URL = "http://rollout/step"


def answering(codes: list[int]) -> tuple[httpx.Client, list[int]]:
    seen: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        del request
        code = codes[min(len(seen), len(codes) - 1)]
        seen.append(code)
        return httpx.Response(code, json={"detail": "ServiceUnavailableError: busy"})

    return httpx.Client(transport=httpx.MockTransport(handle)), seen


def test_a_busy_rollout_is_asked_again_until_it_answers() -> None:
    client, seen = answering([503, 503, 200])
    slept: list[float] = []
    answer, _ = post_step(client, URL, {}, timeout=1.0, waits=(1.0, 2.0, 3.0), sleep=slept.append)
    assert answer.status_code == 200
    assert seen == [503, 503, 200]
    assert slept == [1.0, 2.0]


def test_a_rollout_busy_past_every_wait_answers_its_last_503() -> None:
    client, seen = answering([503])
    slept: list[float] = []
    answer, _ = post_step(client, URL, {}, timeout=1.0, waits=(1.0, 2.0), sleep=slept.append)
    assert answer.status_code == 503
    assert len(seen) == 3
    assert slept == [1.0, 2.0]


@pytest.mark.parametrize("code", [200, 409, 422, 500])
def test_any_other_answer_is_not_asked_again(code: int) -> None:
    client, seen = answering([code, 200])
    answer, _ = post_step(client, URL, {}, timeout=1.0, waits=(1.0,), sleep=lambda _: None)
    assert answer.status_code == code
    assert seen == [code]


def test_a_decisions_time_is_its_answered_ask_not_the_wait_for_a_sandbox() -> None:
    """Design note 143: a decision's time is read where it acts. The waits for a sandbox are
    the pool's, not the agent's: a plugin screened behind a busy pool read 98.8 s a decision
    against 40.4 (20 Nov 2026)."""
    client, _ = answering([503, 503, 200])
    ticks = iter([0.0, 1.0, 10.0, 11.0, 30.0, 34.5])
    answer, seconds = post_step(
        client, URL, {}, timeout=1.0, waits=(5.0, 5.0), sleep=lambda _: None,
        clock=lambda: next(ticks),
    )  # fmt: skip
    assert answer.status_code == 200
    assert seconds == 4.5
