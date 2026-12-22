"""Bindings for features/ci.feature (design note 066): the CI workflow and the Makefile's
targets, read as files. No Docker, no network."""

from __future__ import annotations

import importlib.util
import re
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import yaml
from pytest_bdd import scenarios, then, when

scenarios("ci.feature")


def _mapping(value: object) -> Mapping[str, object]:
    return cast(Mapping[str, object], value) if isinstance(value, Mapping) else {}


def _list(value: object) -> list[object]:
    return cast(list[object], value) if isinstance(value, list) else []


def discovered(repo: Path) -> set[str]:
    """The projects `scripts/check.py` checks."""
    spec = importlib.util.spec_from_file_location(
        "habitat_check_script", repo / "scripts" / "check.py"
    )
    assert spec is not None
    assert spec.loader is not None
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return {str(p.relative_to(repo)) for p in script.projects()}


def jobs(repo: Path) -> Mapping[str, object]:
    workflow = yaml.safe_load((repo / ".github" / "workflows" / "ci.yml").read_text())
    return _mapping(_mapping(workflow).get("jobs"))


def matrix(job: object, key: str) -> list[str]:
    strategy = _mapping(_mapping(job).get("strategy"))
    return [str(v) for v in _list(_mapping(strategy.get("matrix")).get(key))]


def runs(job: object) -> str:
    return "\n".join(
        str(_mapping(step).get("run", "")) for step in _list(_mapping(job).get("steps"))
    )


def make_target(repo: Path, name: str) -> str:
    """The recipe of a Makefile target, joined over its continuation lines."""
    text = (repo / "Makefile").read_text()
    found = re.search(rf"^{re.escape(name)}:.*\n((?:\t.*\n)+)", text, re.MULTILINE)
    assert found is not None, name
    return found.group(1).replace("\\\n", " ")


def make_variable(repo: Path, name: str) -> str:
    found = re.search(rf"^{name} = (.*)$", (repo / "Makefile").read_text(), re.MULTILINE)
    assert found is not None, name
    return found.group(1)


@when("the CI workflow is read", target_fixture="workflow")
def read_workflow(repo: Path) -> Mapping[str, object]:
    return jobs(repo)


@then("every project the check script discovers is checked by a job")
def every_project(repo: Path, workflow: Mapping[str, object]) -> None:
    checked = set(matrix(workflow["python"], "project"))
    missing = discovered(repo) - checked
    assert not missing, f"not checked in CI: {sorted(missing)}"


@then("every app whose Dockerfile has a test stage is built by a job")
def every_image(repo: Path, workflow: Mapping[str, object]) -> None:
    staged = {
        path.parent.name
        for path in repo.glob("apps/*/Dockerfile")
        if re.search(r"^FROM .* AS test$", path.read_text(), re.MULTILINE)
    }
    assert staged
    assert set(matrix(workflow["images"], "app")) == staged
    assert "make container-test APPS=${{ matrix.app }}" in runs(workflow["images"])


@when("the container test target is read", target_fixture="recipe")
def read_container_target(repo: Path) -> str:
    return make_target(repo, "container-test")


@then("it builds only test stages, to the build cache")
def cache_only(repo: Path, recipe: str) -> None:
    assert "docker build --target test --output type=cacheonly" in recipe
    assert "AS test" in make_variable(repo, "TEST_STAGES")


@then("the image test of the repository checks builds to the build cache too")
def checks_cache_only(repo: Path) -> None:
    text = (repo / "checks" / "tests" / "test_containers_feature.py").read_text()
    assert '"--target","test","--output","type=cacheonly"' in re.sub(r"\s+", "", text)
