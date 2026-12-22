"""Step definitions for features/model_arms.feature (design note 123 §1)."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.model_arms import Resolved, resolve_choices
from habitat_core.problems import Problem
from habitat_core.workspace import ModelsManifest

scenarios("model_arms.feature")

ROOT = Path(__file__).resolve().parents[3]
# Each folder of experiment specs, with the workspace whose models they name: the tests' own
# specs name the reference workspace's.
SPEC_FOLDERS = (
    (ROOT / "examples" / "commerce-demo", ROOT / "examples" / "commerce-demo"),
    (ROOT / "fixtures" / "commerce-demo-tests", ROOT / "examples" / "commerce-demo"),
    (ROOT / "fixtures" / "library-desk", ROOT / "fixtures" / "library-desk"),
)
MODEL_KINDS = ("frontier", "layers", "comparison", "configuration_frontier")


class Ctx:
    def __init__(self) -> None:
        self.models: dict[str, Any] = {
            "version": 0,
            "backends": {"ollama": {"kind": "ollama", "base_url_env": "OLLAMA_BASE_URL"}},
            "roles": ["agent.gus.triage", "agent.gus.resolve", "customer.retail"],
            "profiles": {},
            "options": {},
        }
        self.spec: dict[str, Any] = {}
        self.found: Resolved | tuple[Problem, ...] | None = None
        self.files: list[tuple[Path, dict[str, Any], Path]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def quoted(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


def route(model: str, level: str) -> dict[str, Any]:
    return {"backend": "ollama", "model": model, "reasoning_effort": level}


@given(parsers.parse('a profile "{profile}" whose agent route is "{model}" at reasoning "{level}"'))
def profile(ctx: Ctx, profile: str, model: str, level: str) -> None:
    ctx.models["profiles"][profile] = {"agent.*": route(model, level), "*": route("e4b", "none")}
    ctx.models["profiles"]["fast"] = {"*": route(model, level)}


@given(parsers.parse("options {listing}"))
def options(ctx: Ctx, listing: str) -> None:
    for name, model, level in re.findall(r'"([^"]+)" on "([^"]+)" at "([^"]+)"', listing):
        ctx.models["options"].setdefault("local_fast", {})[name] = route(model, level)


@given(parsers.parse('another option "{name}" on "{model}" at "{level}"'))
def another(ctx: Ctx, name: str, model: str, level: str) -> None:
    ctx.models["options"]["local_fast"][name] = route(model, level)


def frontier(roles: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "version": 0,
        "kind": "frontier",
        "profile": "local_fast",
        "agent": "gus",
        "department": "retail",
        "roles": roles,
        "budget": {"eur": 1.0},
    }


@given(parsers.parse('a frontier file that lists options "{first}" and "{second}"'))
def with_options(ctx: Ctx, first: str, second: str) -> None:
    ctx.spec = frontier([{"role": "resolve", "options": [first, second]}])


@given(
    parsers.re(
        r'a frontier file whose baseline is "(?P<model>[^"]+)" at "(?P<level>[^"]+)" and whose '
        r"models are (?P<listing>.+)"
    )
)
def with_models(ctx: Ctx, model: str, level: str, listing: str) -> None:
    models: dict[str, list[str]] = {}
    pairs = re.findall(r'"([^"]+)" at "([^"]+)"(?: and "([^"]+)"(?! at))?', listing)
    for name, first, again in pairs:
        models.setdefault(name, []).extend([first, *([again] if again else [])])
    ctx.spec = frontier(
        [{"role": "resolve", "baseline": {"model": model, "reasoning": level}, "models": models}]
    )


@when(parsers.parse('it is resolved for the profile "{run_profile}"'))
def resolved(ctx: Ctx, run_profile: str) -> None:
    manifest = ModelsManifest.model_validate(ctx.models)
    ctx.found = resolve_choices(ctx.spec, manifest, run_profile, "experiments/x.yaml")


def problems(ctx: Ctx) -> str:
    assert isinstance(ctx.found, tuple), ctx.found
    assert ctx.found, "nothing was refused"
    return " ".join(p.render() for p in ctx.found)


@then(parsers.parse("it is refused naming {names}"))
def refused(ctx: Ctx, names: str) -> None:
    text = problems(ctx)
    for name in quoted(names):
        assert name in text, text


def resolution(ctx: Ctx) -> Resolved:
    assert isinstance(ctx.found, Resolved), ctx.found
    return ctx.found


@then(parsers.parse('the role\'s options are "{first}" and "{second}"'))
def role_options(ctx: Ctx, first: str, second: str) -> None:
    data = resolution(ctx).data
    assert isinstance(data, dict)
    (role,) = data["roles"]  # type: ignore[index]
    assert role == {"role": "resolve", "options": [first, second]}


@then(
    parsers.parse(
        'the arm table holds the baseline, "{first}" and "{second}", each with its model, '
        "reasoning level and a route digest"
    )
)
def arm_table(ctx: Ctx, first: str, second: str) -> None:
    arms = resolution(ctx).arms
    assert [a.option for a in arms] == [None, first, second]
    assert [(a.model, a.reasoning) for a in arms] == [
        ("qwen4b", "none"),
        ("qwen2b", "none"),
        ("e4b", "low"),
    ]
    assert all(a.digest.startswith("sha256:") for a in arms)
    assert len({a.digest for a in arms}) == 3


@then("the baseline arm has no option")
def baseline_arm(ctx: Ctx) -> None:
    assert resolution(ctx).arms[0].option is None


@given("the reference workspaces' experiment files")
def reference(ctx: Ctx) -> None:
    for folder, root in SPEC_FOLDERS:
        for path in sorted((folder / "constitution" / "experiments").glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            ctx.files.append((path, data, root))


@then("each one that names models resolves on its own profile")
def each_resolves(ctx: Ctx) -> None:
    checked = 0
    for path, data, root in ctx.files:
        if not isinstance(data, dict) or data.get("kind") not in MODEL_KINDS:
            continue
        manifest = ModelsManifest.model_validate(
            yaml.safe_load((root / "models.yaml").read_text(encoding="utf-8"))
        )
        found = resolve_choices(data, manifest, data["profile"], path.name)
        assert isinstance(found, Resolved), (path.name, found)
        checked += 1
    assert checked >= 5


@then("none names an option label")
def no_labels(ctx: Ctx) -> None:
    for path, data, _ in ctx.files:
        assert "options:" not in path.read_text(encoding="utf-8"), path.name
        del data
