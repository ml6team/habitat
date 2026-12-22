"""Step definitions for features/stack_e2e.feature (design note 121). `docker`: they drive a
running stack on the `test` profile with the library desk (`make up PROFILE=test
WORKSPACE=fixtures/library-desk`) through `scripts/stack_e2e.py`, which calls no hosted model,
and skip, naming the reason, when no such stack runs."""

import os
import subprocess
from pathlib import Path

import pytest
from pytest_bdd import given, scenarios, then, when

pytestmark = pytest.mark.docker

scenarios("stack_e2e.feature")

PROJECT = os.environ.get("COMPOSE_PROJECT_NAME", "habitat")


class Ctx:
    def __init__(self) -> None:
        self.output = ""
        self.code: int | None = None


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def running(repo: Path) -> set[str]:
    found = subprocess.run(
        ["docker", "compose", "-p", PROJECT, "ps", "--status", "running", "--services"],
        cwd=repo, capture_output=True, text=True, check=False,
    )  # fmt: skip
    if found.returncode != 0:
        pytest.skip(f"docker compose is not available: {found.stderr.strip()[:200]}")
    return set(found.stdout.split())


def script(ctx: Ctx, repo: Path, *arguments: str) -> None:
    found = subprocess.run(
        ["uv", "run", "--script", "scripts/stack_e2e.py", "--project", PROJECT,
         "--profile", "test", *arguments],
        cwd=repo, capture_output=True, text=True, check=False, timeout=3600,
    )  # fmt: skip
    ctx.code = found.returncode
    ctx.output = found.stdout + found.stderr


def workspace_name(repo: Path) -> str:
    """The name in the running stack's `habitat.yaml`, as control mounts it."""
    found = subprocess.run(
        ["docker", "compose", "-p", PROJECT, "exec", "-T", "control", "cat",
         "/workspace/habitat.yaml"],
        cwd=repo, capture_output=True, text=True, check=False,
    )  # fmt: skip
    names = [
        line.split(":", 1)[1].strip()
        for line in found.stdout.splitlines()
        if line.startswith("name:")
    ]
    return names[0] if names else ""


@given('the stack on the "test" profile with the library desk')
def stack_up(repo: Path) -> None:
    services = running(repo)
    if "control" not in services or "scripted-model" not in services:
        pytest.skip(
            "no stack on the test profile: make up PROFILE=test WORKSPACE=fixtures/library-desk"
        )
    if workspace_name(repo) != "library-desk":
        pytest.skip(
            "the stack runs another workspace: make up PROFILE=test WORKSPACE=fixtures/library-desk"
        )


@given('the stack on the "test" profile with the library desk and a person job on')
def stack_up_with_person(repo: Path) -> None:
    stack_up(repo)


@when("a layers experiment with a prompt and a harness layer is submitted as a job")
def submitted(ctx: Ctx, repo: Path) -> None:
    script(ctx, repo, "--only", "layers", "--restart", "control")


@when("control is restarted while a step's round is running")
def restarted(ctx: Ctx) -> None:
    assert "restarting control in the middle of a step's round" in ctx.output, ctx.output


@then("the lab job resumes and finishes")
def finishes(ctx: Ctx) -> None:
    assert "the lab job: done" in ctx.output, ctx.output[-3000:]
    assert "the lab job was not interrupted" not in ctx.output


@then("the run holds each proposal, evaluation and step once")
def once(ctx: Ctx) -> None:
    assert "recorded twice" not in ctx.output, ctx.output[-3000:]


@then("the meter's total for the run equals the sum of its steps")
def spend(ctx: Ctx) -> None:
    assert ctx.code == 0, ctx.output[-3000:]


@when("a person runs a context gate in supervised mode on a candidate the layers run proposed")
def gated(ctx: Ctx, repo: Path) -> None:
    script(ctx, repo, "--only", "gate", "--person", "scripted")


@then("the person job answered the gate's request")
def answered(ctx: Ctx) -> None:
    assert "the simulated person answers the gate's request: done" in ctx.output, ctx.output


@then("the job list says no gate waits for a person")
def none_waits(ctx: Ctx) -> None:
    assert ctx.code == 0, ctx.output[-3000:]
