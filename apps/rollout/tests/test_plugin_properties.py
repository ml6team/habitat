"""The seed plugin is a faithful port of the built-in middleware (design note 051, B051.8)."""

from hypothesis import given, settings
from pydantic import JsonValue

from habitat_rollout.core.harness import argument_repair
from habitat_rollout.core.loop import ProposedCall
from habitat_rollout.core.plugins import Passed, Shaped, applied_call

from .plugin_fakes import hook_of, seed_plugin
from .test_harness_properties import calls

ON_CALL = hook_of(seed_plugin().source, "on_call")


@settings(max_examples=300)
@given(calls())
def test_b051_8_the_seed_plugin_repairs_exactly_as_the_built_in_middleware(
    call: tuple[dict[str, JsonValue], dict[str, JsonValue]],
) -> None:
    arguments, schema = call
    proposed = ProposedCall(name="tool", arguments=arguments)
    tool = {"name": "tool", "description": "", "parameters": schema, "kind": "read"}
    answer = ON_CALL({"name": "tool", "arguments": arguments}, tool)
    applied = applied_call(proposed, answer, None)  # type: ignore[arg-type]
    expected = argument_repair(arguments, schema)
    if isinstance(applied, Passed):
        assert expected == arguments
    else:
        assert isinstance(applied, Shaped)
        assert applied.call.arguments == expected
