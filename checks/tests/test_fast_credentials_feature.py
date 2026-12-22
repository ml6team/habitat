"""Bindings for features/fast_credentials.feature (design note 089).

They read `compose.yaml` (with its `include`s) merged with `compose.fast.yaml` the way compose
merges an override (environment by name, secrets and volumes added), and expand `make up`
with `make -n`; no Docker engine is needed.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then

scenarios("fast_credentials.feature")

SECRET = "gcp-adc"
GATEWAY = "agentgateway"
RENDERER = "gateway-config"
GCLOUD_DIRS = (".config/gcloud", "gcloud/")


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _items(value: object) -> Sequence[object]:
    if isinstance(value, list):
        return cast(list[object], value)
    return () if value is None else (value,)


def _environment(spec: Mapping[str, object]) -> dict[str, str]:
    raw = spec.get("environment")
    if isinstance(raw, Mapping):
        return {str(k): str(v) for k, v in cast(Mapping[str, object], raw).items()}
    return {
        str(entry).split("=", 1)[0]: str(entry).split("=", 1)[1] if "=" in str(entry) else ""
        for entry in _items(raw)
    }


def _names(entries: object) -> tuple[str, ...]:
    return tuple(
        entry if isinstance(entry, str) else str(_mapping(entry).get("source", ""))
        for entry in _items(entries)
    )


@dataclass(frozen=True, slots=True)
class Service:
    environment: Mapping[str, str]
    secrets: tuple[str, ...]
    volumes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Stack:
    services: Mapping[str, Service]
    secrets: Mapping[str, Mapping[str, object]]


Specs = dict[str, Mapping[str, object]]


def _document(path: Path) -> tuple[Specs, Specs]:
    data = _mapping(yaml.safe_load(path.read_text()))
    services = {str(k): _mapping(v) for k, v in _mapping(data.get("services")).items()}
    secrets = {str(k): _mapping(v) for k, v in _mapping(data.get("secrets")).items()}
    for entry in _items(data.get("include")):
        included = entry if isinstance(entry, str) else _mapping(entry).get("path")
        for relative in _items(included):
            more, more_secrets = _document((path.parent / str(relative)).resolve())
            services = {**services, **more}
            secrets = {**secrets, **more_secrets}
    return services, secrets


def merged(base: Path, override: Path) -> Stack:
    services, secrets = _document(base)
    extra, extra_secrets = _document(override)
    found: dict[str, Service] = {}
    for name in {*services, *extra}:
        first, second = services.get(name, {}), extra.get(name, {})
        found[name] = Service(
            environment={**_environment(first), **_environment(second)},
            secrets=tuple(
                dict.fromkeys((*_names(first.get("secrets")), *_names(second.get("secrets"))))
            ),
            volumes=tuple(
                str(v) if isinstance(v, str) else str(_mapping(v).get("source", ""))
                for v in (*_items(first.get("volumes")), *_items(second.get("volumes")))
            ),
        )
    return Stack(services=found, secrets={**secrets, **extra_secrets})


@dataclass
class Ctx:
    stack: Stack | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def stack_of(ctx: Ctx) -> Stack:
    assert ctx.stack is not None
    return ctx.stack


@given("the compose stack with compose.fast.yaml")
def fast_stack(ctx: Ctx, repo: Path) -> None:
    ctx.stack = merged(repo / "compose.yaml", repo / "compose.fast.yaml")


@then(parsers.parse('only "{service}" lists the "{secret}" secret'))
def only_lists(ctx: Ctx, service: str, secret: str) -> None:
    holders = [name for name, s in stack_of(ctx).services.items() if secret in s.secrets]
    assert holders == [service]


@then(parsers.parse('only "{service}" sets "{variable}", to "{value}"'))
def only_sets(ctx: Ctx, service: str, variable: str, value: str) -> None:
    setting = {
        name: s.environment[variable]
        for name, s in stack_of(ctx).services.items()
        if variable in s.environment
    }
    assert setting == {service: value}


@then("no service mounts a gcloud directory")
def no_gcloud(ctx: Ctx) -> None:
    for name, service in stack_of(ctx).services.items():
        assert not any(d in v for v in service.volumes for d in GCLOUD_DIRS), name


@then(
    parsers.parse(
        'the "{secret}" secret\'s file is built from HABITAT_ADC_FILE or HOME, never a path in '
        "the checkout"
    )
)
def outside(ctx: Ctx, secret: str) -> None:
    source = str(stack_of(ctx).secrets[secret]["file"])
    assert source.startswith("${HABITAT_ADC_FILE:-${HOME}/"), source
    assert not source.startswith((".", "/")), source


@then(parsers.parse('its default is under "{directory}"'))
def default_under(ctx: Ctx, directory: str) -> None:
    source = str(stack_of(ctx).secrets[SECRET]["file"])
    assert f"${{HOME}}/{directory}/" in source


@then(parsers.parse('"{service}" requires "{variable}"'))
def requires(ctx: Ctx, service: str, variable: str) -> None:
    value = stack_of(ctx).services[service].environment[variable]
    assert value.startswith(f"${{{variable}:?"), value


@then(
    parsers.parse('no service but "{first}" and "{second}" sets a variable starting "{a}" or "{b}"')
)
def no_google_elsewhere(ctx: Ctx, first: str, second: str, a: str, b: str) -> None:
    for name, service in stack_of(ctx).services.items():
        if name in (first, second):
            continue
        assert not [v for v in service.environment if v.startswith((a, b))], name


def _up(repo: Path, profile: str) -> str:
    if shutil.which("make") is None:
        pytest.skip("make is not installed")
    found = subprocess.run(
        ["make", "-n", "-C", str(repo), "up", f"PROFILE={profile}"],
        capture_output=True,
        text=True,
        check=True,
    )
    return next(line for line in found.stdout.splitlines() if " up -d " in line)


@then(
    parsers.parse('the Makefile\'s stack files add compose.fast.yaml when PROFILE is "{profile}"')
)
def makefile_fast(repo: Path, profile: str) -> None:
    assert "-f compose.fast.yaml" in _up(repo, profile)


@then(parsers.parse('not for the profiles "{a}", "{b}" and "{c}"'))
def makefile_others(repo: Path, a: str, b: str, c: str) -> None:
    for profile in (a, b, c):
        assert "compose.fast.yaml" not in _up(repo, profile), profile
