"""Design note 174 (B174.4): a screen that fixes nothing says what it did not ask at."""

from dataclasses import dataclass

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.change_screen import ScreenReading, itself_words

scenarios("../features/screen_words.feature")

UNASKED = "the screen asks only at the located failures"


@dataclass
class Ctx:
    itself: ScreenReading | None = None
    words: str = ""


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


@given(parsers.parse("the start read against itself fixes {fixes:d} of {points:d} failure points"))
def start_itself(ctx: Ctx, fixes: int, points: int) -> None:
    ctx.itself = ScreenReading(
        points=(), fixes=fixes, breaks=0, asks_again=0, not_readable=0,
        failure_points=points, guard_points=0, surfaces=(), text="",
    )  # fmt: skip


@when(parsers.parse("the words are put together for a change that fixes {fixes:d} failure point"))
@when(parsers.parse("the words are put together for a change that fixes {fixes:d} failure points"))
def words_for(ctx: Ctx, fixes: int) -> None:
    assert ctx.itself is not None
    ctx.words = itself_words(ctx.itself, True, fixes=fixes)


@when("the words are put together with no change's count")
def words_alone(ctx: Ctx) -> None:
    assert ctx.itself is not None
    ctx.words = itself_words(ctx.itself, True)


@then("the words do not say what the screen did not ask at")
def no_unasked(ctx: Ctx) -> None:
    assert ctx.words
    assert UNASKED not in ctx.words


@then(parsers.parse('the words are "{text}"'))
def words_are(ctx: Ctx, text: str) -> None:
    assert ctx.words == text


@then(parsers.parse('the words end with "{text}"'))
def words_end(ctx: Ctx, text: str) -> None:
    assert ctx.words.endswith("; " + text)
