"""Step definitions for features/session_envelope.feature (design note 065)."""

import json
import re
from pathlib import Path

import pytest
import yaml
from hypothesis import given as hypothesis_given
from hypothesis import strategies as st
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.envelope import (
    CHARS_PER_TOKEN,
    DepartmentOffer,
    EnvelopePolicy,
    SessionOffers,
    context_window,
    harness_envelope_problems,
    offered_tools,
    retrieval_bound,
    session_problems,
)
from habitat_core.episodes import EpisodeArchive, archive_digest
from habitat_core.harness import HarnessProfile, HarnessSettings
from habitat_core.roles import resolve
from habitat_core.workspace import ModelsManifest

from .workspaces import WORKSPACES

scenarios("session_envelope.feature")

HARNESS = "habitat.dspy_react"
ROOT = Path(__file__).resolve().parents[3]
MODELFILES = ROOT / "gateway" / "ollama"
TRAJECTORIES = ROOT / "fixtures" / "sample-run" / "trajectories"


class Ctx:
    def __init__(self) -> None:
        self.agent = "kai"
        self.offers: list[DepartmentOffer] = []
        self.window: int | None = None
        self.policy = EnvelopePolicy(version=0)
        self.problems: tuple[str, ...] = ()
        self.digests: list[tuple[str, str]] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def names(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r'"([^"]+)"', text))


def sessions(ctx: Ctx) -> SessionOffers:
    return SessionOffers(offers=tuple(ctx.offers), context_window=ctx.window)


def check(ctx: Ctx, settings: HarnessSettings, *, offers: bool = True) -> None:
    seed = HarnessProfile(agent=ctx.agent, harness=HARNESS)
    candidate = seed.model_copy(update={"settings": settings})
    ctx.problems = harness_envelope_problems(
        candidate, seed, ctx.policy, sessions=sessions(ctx) if offers else None
    )


# --- Given ---------------------------------------------------------------------------------


@given(parsers.parse('an agent "{agent}" with sessions in "{first}" and "{second}"'))
def agent_with_sessions(ctx: Ctx, agent: str, first: str, second: str) -> None:
    ctx.agent = agent


@given(
    parsers.re(
        r"(?P<department>\w+) offers (?P<tools>.+) with a policy of (?P<chars>\d+) characters"
    )
)
def own_offer(ctx: Ctx, department: str, tools: str, chars: str) -> None:
    ctx.offers.append(
        DepartmentOffer(department=department, tools=names(tools), policy_chars=int(chars))
    )


@given(
    parsers.re(
        r'(?P<department>\w+) on "(?P<variant>\w+)" offers (?P<tools>.+) with a policy of '
        r"(?P<chars>\d+) characters"
    )
)
def variant_offer(ctx: Ctx, department: str, variant: str, tools: str, chars: str) -> None:
    ctx.offers.append(
        DepartmentOffer(
            department=department,
            retrieval=variant,  # type: ignore[arg-type]
            tools=names(tools),
            policy_chars=int(chars),
        )
    )


@given(parsers.parse("a context window of {tokens:d} tokens"))
def window(ctx: Ctx, tokens: int) -> None:
    ctx.window = tokens


@given("no declared context window")
def no_window(ctx: Ctx) -> None:
    ctx.window = None


@given(parsers.parse("an envelope whose policy share is {share:f}"))
def share(ctx: Ctx, share: float) -> None:
    ctx.policy = EnvelopePolicy.model_validate(
        {"version": 0, "harness": {"limits": {"policy_share": share}}}
    )


# --- When ----------------------------------------------------------------------------------


@when(parsers.parse('a candidate of "{agent}" hides "{tool:w}"'))
def hides(ctx: Ctx, agent: str, tool: str) -> None:
    check(ctx, HarnessSettings(hidden_tools=(tool,)))


@when(parsers.parse('a candidate of "{agent}" notes the tool "{tool:w}"'))
def notes(ctx: Ctx, agent: str, tool: str) -> None:
    check(ctx, HarnessSettings(tool_notes={tool: "Use it with care."}))


@when(parsers.parse('a candidate of "{agent}" chooses the retrieval "{variant:w}"'))
def chooses(ctx: Ctx, agent: str, variant: str) -> None:
    check(ctx, HarnessSettings.model_validate({"retrieval": variant}))


@when(
    parsers.parse('a candidate of "{agent}" chooses the retrieval "{variant}" and notes the tool '
                  '"{tool}"')
)  # fmt: skip
def chooses_and_notes(ctx: Ctx, agent: str, variant: str, tool: str) -> None:
    check(
        ctx,
        HarnessSettings.model_validate(
            {"retrieval": variant, "tool_notes": {tool: "Search the policy first."}}
        ),
    )


@when(
    parsers.parse('a candidate of "{agent}" chooses the retrieval "{variant}" and hides the tool '
                  '"{tool}"')
)  # fmt: skip
def chooses_and_hides(ctx: Ctx, agent: str, variant: str, tool: str) -> None:
    check(ctx, HarnessSettings.model_validate({"retrieval": variant, "hidden_tools": [tool]}))


@when(parsers.parse('a candidate of "{agent}" hides "{first}" and "{second}"'))
def hides_two(ctx: Ctx, agent: str, first: str, second: str) -> None:
    check(ctx, HarnessSettings(hidden_tools=(first, second)))


@when(parsers.parse('a candidate of "{agent}" hides "{hidden}" and notes the tool "{tool}"'))
def hides_and_notes(ctx: Ctx, agent: str, hidden: str, tool: str) -> None:
    check(ctx, HarnessSettings(hidden_tools=(hidden,), tool_notes={tool: "Search."}))


@when(parsers.parse('a candidate of "{agent}" hides "{tool}" and the offers are not given'))
def hides_unchecked(ctx: Ctx, agent: str, tool: str) -> None:
    check(ctx, HarnessSettings(hidden_tools=(tool,)), offers=False)


# --- Then ----------------------------------------------------------------------------------


@then(parsers.parse('the envelope names "{text}"'))
def envelope_names(ctx: Ctx, text: str) -> None:
    assert any(text in problem for problem in ctx.problems), ctx.problems


@then("the envelope names nothing")
def envelope_names_nothing(ctx: Ctx) -> None:
    assert ctx.problems == ()


# --- The reference workspaces' windows ------------------------------------------------------


def num_ctx_by_model() -> dict[str, int]:
    """Each Modelfile's model name (its `ollama create` line) to its `num_ctx`."""
    found: dict[str, int] = {}
    for path in sorted(MODELFILES.glob("*.Modelfile")):
        text = path.read_text()
        name = re.search(r"^#   ollama create (\S+) -f ", text, re.MULTILINE)
        window = re.search(r"^PARAMETER num_ctx (\d+)$", text, re.MULTILINE)
        assert name is not None, path.name
        assert window is not None, path.name
        found[name.group(1)] = int(window.group(1))
    return found


@when("the reference workspaces' models are read", target_fixture="manifests")
def read_models() -> dict[str, ModelsManifest]:
    return {
        name: ModelsManifest.model_validate(yaml.safe_load((root / "models.yaml").read_text()))
        for name, root in WORKSPACES.items()
    }


@then("every Ollama agent route and option declares its Modelfile's num_ctx as its window")
def windows_declared(manifests: dict[str, ModelsManifest]) -> None:
    windows = num_ctx_by_model()
    checked = 0
    for name, manifest in manifests.items():
        ollama = {b for b, backend in manifest.backends.items() if backend.kind == "ollama"}
        agents = tuple(r for r in manifest.roles if r.startswith("agent."))
        for profile, routes in manifest.profiles.items():
            if not any(route.backend in ollama for route in routes.values()):
                continue
            for role in agents:
                pattern = resolve(role, tuple(routes))
                assert pattern is not None, (name, profile, role)
                route = routes[pattern]
                assert route.model in windows, (name, profile, role, route.model)
                assert context_window(manifest, profile, role) == windows[route.model], (
                    name,
                    profile,
                    role,
                )
                checked += 1
        for profile, options in manifest.options.items():
            for option, route in options.items():
                if route.backend not in ollama:
                    continue
                assert route.model in windows, (name, profile, option, route.model)
                assert route.context_window == windows[route.model], (name, profile, option)
                checked += 1
    assert checked > 0


@then("every local profile routes to at most two distinct models")
def two_models(manifests: dict[str, ModelsManifest]) -> None:
    # Note 122: the host's Ollama keeps two models loaded (OLLAMA_MAX_LOADED_MODELS=2).
    checked = 0
    for name, manifest in manifests.items():
        ollama = {b for b, backend in manifest.backends.items() if backend.kind == "ollama"}
        for profile, routes in manifest.profiles.items():
            models = {route.model for route in routes.values() if route.backend in ollama}
            if models:
                assert len(models) <= 2, (name, profile, sorted(models))
                checked += 1
    assert checked > 0


# --- Recorded summaries ----------------------------------------------------------------------


@given("a summary recorded before note 065")
def recorded_summary(ctx: Ctx) -> None:
    ctx.digests = [
        (path.stem, path.read_text(encoding="utf-8"))
        for path in sorted(TRAJECTORIES.glob("*.json"))
    ]
    assert ctx.digests


@when("it is loaded and dumped again")
def dumped(ctx: Ctx) -> None:
    ctx.digests = [
        (name, archive_digest(EpisodeArchive.model_validate(json.loads(text))))
        for name, text in ctx.digests
    ]


@then("its digest is unchanged")
def digest_unchanged(ctx: Ctx) -> None:
    assert all(digest == f"sha256:{name}" for name, digest in ctx.digests), ctx.digests


# --- Properties ------------------------------------------------------------------------------

TOOLS = st.sampled_from(("find_user", "get_order", "cancel_order", "grep", "KB_search", "x"))


@hypothesis_given(
    hidden=st.frozensets(TOOLS, max_size=4),
    noted=st.frozensets(TOOLS, max_size=4),
    window_tokens=st.integers(min_value=1024, max_value=2_000_000),
    retrieval=st.sampled_from((None, "bm25", "full_kb")),
)
def test_b065_a_profile_is_inside_exactly_when_its_names_are_offered_and_its_policy_fits(
    hidden: frozenset[str], noted: frozenset[str], window_tokens: int, retrieval: str | None
) -> None:
    """Law: no problem iff every name is offered under the choice and each applied variant's
    policy is within the bound."""
    offers = SessionOffers(
        offers=(
            DepartmentOffer(
                department="retail",
                tools=("find_user", "get_order", "cancel_order"),
                policy_chars=6699,
            ),
            DepartmentOffer(department="banking", tools=("grep",), policy_chars=5746),
            DepartmentOffer(
                department="banking", retrieval="bm25", tools=("KB_search",), policy_chars=5734
            ),
            DepartmentOffer(
                department="banking", retrieval="full_kb", tools=(), policy_chars=866_655
            ),
        ),
        context_window=window_tokens,
    )
    settings = HarnessSettings.model_validate(
        {
            "hidden_tools": sorted(hidden),
            "tool_notes": dict.fromkeys(noted, "note"),
            "retrieval": retrieval,
        }
    )
    known = set(offered_tools(offers, settings.retrieval))
    bound = retrieval_bound(window_tokens, 0.5)
    applied = [o for o in offers.offers if retrieval is not None and o.retrieval == retrieval]
    fits = all(o.policy_chars <= bound for o in applied)
    expected_clean = (hidden | noted) <= known and fits
    assert (session_problems(settings, offers, 0.5) == ()) == expected_clean
    assert bound == int(window_tokens * CHARS_PER_TOKEN * 0.5)
