"""Step definitions for features/episode_code.feature (design note 130 §7). Pure."""

from pytest_bdd import given, parsers, scenarios, then

from habitat_core.episode_code import source_digest

scenarios("episode_code.feature")


class Ctx:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}


@given(
    parsers.parse('the source files "{a}" holding "{x}" and "{b}" holding "{y}"'),
    target_fixture="ctx",
)
def files(a: str, x: str, b: str, y: str) -> Ctx:
    ctx = Ctx()
    ctx.files = {a: x.encode(), b: y.encode()}
    return ctx


@then("their digest is the same in either order")
def order(ctx: Ctx) -> None:
    reversed_files = dict(reversed(list(ctx.files.items())))
    assert source_digest(ctx.files) == source_digest(reversed_files)


@then(parsers.parse('it changes when "{name}" holds "{text}"'))
def content(ctx: Ctx, name: str, text: str) -> None:
    assert source_digest({**ctx.files, name: text.encode()}) != source_digest(ctx.files)


@then(parsers.parse('it changes when "{name}" is named "{other}"'))
def renamed(ctx: Ctx, name: str, other: str) -> None:
    moved = {other if k == name else k: v for k, v in ctx.files.items()}
    assert source_digest(moved) != source_digest(ctx.files)
