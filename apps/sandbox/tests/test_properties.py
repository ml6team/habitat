"""Property tests for B006.1 (hardened command line) and B006.9 (policy hash)."""

from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from habitat_sandbox.core import SandboxSpec, docker_argv, policy_hash, validate

from .strategies import (
    FIELD_STRATEGIES,
    assert_hardened,
    call_ids,
    commands,
    docker_options,
    valid_specs,
)


@given(valid_specs)
def test_generated_specs_are_valid(spec: SandboxSpec) -> None:
    assert validate(spec, allow_runc=True) == ()


@settings(max_examples=300)
@given(valid_specs, call_ids, commands)
def test_b006_1_command_line_is_always_hardened(
    spec: SandboxSpec, call_id: str, command: tuple[str, ...]
) -> None:
    argv = docker_argv(spec, call_id, command)
    assert argv[-len(command) :] == command
    assert_hardened(docker_options(argv, spec, command))


@given(valid_specs)
def test_b006_9_equal_specs_have_equal_hashes(spec: SandboxSpec) -> None:
    twin = SandboxSpec.model_validate(spec.model_dump())
    assert twin == spec
    assert policy_hash(twin) == policy_hash(spec)


@settings(max_examples=300)
@given(valid_specs, st.sampled_from(sorted(FIELD_STRATEGIES)), st.data())
def test_b006_9_changing_any_field_changes_the_hash(
    spec: SandboxSpec, field: str, data: st.DataObject
) -> None:
    current: Any = getattr(spec, field)
    other: Any = data.draw(FIELD_STRATEGIES[field].filter(lambda value: value != current))
    changed = spec.model_copy(update={field: other})
    assert policy_hash(changed) != policy_hash(spec)


def test_every_spec_field_has_a_strategy() -> None:
    assert set(FIELD_STRATEGIES) == set(SandboxSpec.model_fields)
