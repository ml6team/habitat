"""Step definitions for features/plugins.feature (design notes 051 and 053)."""

from pathlib import Path

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from habitat_core.canonical import canonical_json
from habitat_core.envelope import EnvelopePolicy, harness_envelope_problems
from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    Envelope,
    Log,
    PluginApproved,
    PluginProposed,
    PluginTested,
)
from habitat_core.harness import HarnessProfile, HarnessSettings, profile_content, profile_id
from habitat_core.jsonl import Loaded, load
from habitat_core.plugins import (
    Plugin,
    Standing,
    plugin_from_source,
    plugin_id,
    plugin_profile,
    plugin_registry,
    source_problems,
    standings,
)
from habitat_core.problems import Problem
from habitat_core.state import check
from tests.factories import add
from tests.registry_logs import PERSON, SYSTEM, started

scenarios("plugins.feature")

ROOT = Path(__file__).resolve().parents[3]
SEED_FILE = ROOT / "fixtures" / "library-desk" / "plugins" / "argument_repair.py"
HARNESS = "habitat.dspy_react"
LEARNER = Actor(kind="learner", id="code_proposer")
OLD_LOGS = (
    ROOT / "fixtures" / "sample-run" / "events.jsonl",
    ROOT / "web" / "tests" / "fixtures" / "registry-run" / "events.jsonl",
    ROOT / "packages" / "habitat-core" / "tests" / "fixtures" / "model-run-before-121.jsonl",
)

SOURCES = {
    "imports os": "import os\n\ndef on_call(call, tool):\n    return None\n",
    "imports socket": "import socket\n\ndef on_call(call, tool):\n    return None\n",
    "imports subprocess": "import subprocess\n\ndef on_call(call, tool):\n    return None\n",
    "imports codecs from json": (
        "from json import codecs\n\ndef on_call(call, tool):\n    return None\n"
    ),
    "opens a file": "def on_call(call, tool):\n    text = 'x'\n    open('/etc/passwd')\n",
    "calls eval": "def on_call(call, tool):\n    text = 'x'\n    return eval(text)\n",
    "calls __import__": "def on_call(call, tool):\n    name = 'os'\n    __import__(name)\n",
    "reads an attribute named __class__": (
        "def on_call(call, tool):\n    found = call\n    return found.__class__\n"
    ),
    "reads a generator's frame": (
        "def on_call(call, tool):\n    found = (x for x in ())\n    other = 1\n"
        "    return found.gi_frame\n"
    ),
    "formats a string with format": (
        "def on_call(call, tool):\n    text = '{0}'\n    return text.format(call)\n"
    ),
    "runs a loop at the top of the module": (
        "for item in range(3):\n    pass\n\ndef on_call(call, tool):\n    return None\n"
    ),
}


class Ctx:
    def __init__(self) -> None:
        self.source = ""
        self.hooks: tuple[str, ...] = ("on_call",)
        self.plugin: Plugin | None = None
        self.problems: tuple[Problem, ...] = ()
        self.profiles: list[HarnessProfile] = []
        self.made: HarnessProfile | None = None
        self.log: Log = ()
        self.found: Standing | None = None
        self.policy = EnvelopePolicy(version=0)
        self.standings: dict[str, Standing] = {}
        self.envelope: tuple[str, ...] = ()
        self.refusal: Exception | None = None
        self.texts: list[str] = []
        self.loaded: list[Loaded] = []


@pytest.fixture
def ctx() -> Ctx:
    return Ctx()


def seed() -> Plugin:
    found = plugin_from_source("argument_repair", SEED_FILE.read_text(encoding="utf-8"))
    assert isinstance(found, Plugin), found
    return found


def other(name: str = "phone_format") -> Plugin:
    return Plugin(
        name=name, hooks=("on_call",), source="def on_call(call, tool):\n    return None\n"
    )


# --- The check ------------------------------------------------------------------------------


@given(parsers.parse("plugin source whose on_call {does}"))
def source_that(ctx: Ctx, does: str) -> None:
    ctx.source = SOURCES[does]


@given("plugin source that declares on_call but defines it with one parameter")
def one_parameter(ctx: Ctx) -> None:
    ctx.source = "def on_call(call):\n    return None\n"


@given(parsers.parse('the seed plugin "{name}" of the library desk'))
def seed_plugin(ctx: Ctx, name: str) -> None:
    assert name == "argument_repair"
    ctx.plugin = seed()
    ctx.source = ctx.plugin.source
    ctx.hooks = ctx.plugin.hooks


@when("the source is checked")
def checked(ctx: Ctx) -> None:
    ctx.problems = source_problems(
        Plugin(name="candidate", hooks=ctx.hooks, source=ctx.source)  # type: ignore[arg-type]
    )


@then(parsers.parse('it is refused under the rule "{rule}" naming line {line:d}'))
def refused_under(ctx: Ctx, rule: str, line: int) -> None:
    assert any(p.code == rule and p.line == line for p in ctx.problems), ctx.problems


@then("it has no problems")
def no_problems(ctx: Ctx) -> None:
    assert ctx.problems == ()


@then(parsers.parse('its hooks are "{hooks}"'))
def its_hooks(ctx: Ctx, hooks: str) -> None:
    assert ctx.plugin is not None
    assert ctx.plugin.hooks == tuple(hooks.split(", "))


# --- Ids and profiles -----------------------------------------------------------------------


@then("computing its id twice gives the same id")
def same_id(ctx: Ctx) -> None:
    assert ctx.plugin is not None
    assert plugin_id(ctx.plugin) == plugin_id(Plugin.model_validate(ctx.plugin.model_dump()))


@then("changing its source or its hooks changes the id")
def changed_id(ctx: Ctx) -> None:
    assert ctx.plugin is not None
    edited = ctx.plugin.model_copy(update={"source": ctx.plugin.source + "\n"})
    hooked = ctx.plugin.model_copy(update={"hooks": ("on_call", "on_result")})
    assert len({plugin_id(ctx.plugin), plugin_id(edited), plugin_id(hooked)}) == 3


@given(parsers.parse('the seed profile of "{agent}"'))
def seed_profile(ctx: Ctx, agent: str) -> None:
    ctx.profiles.append(HarnessProfile(agent=agent, harness=HARNESS))


@then("its canonical JSON has no plugins field")
def no_plugins_field(ctx: Ctx) -> None:
    profile = ctx.profiles[-1]
    assert "plugins" not in profile_content(profile)
    # The id of the same settings as written before Phase 8, without the field.
    before = canonical_json(
        {
            "agent": profile.agent,
            "harness": profile.harness,
            "settings": {
                "instructions_at": "system",
                "max_steps": 40,
                "repeat_limit": 3,
                "result_limit": 4000,
                "middleware": ["loop_guard"],
                "tool_notes": {},
                "hidden_tools": [],
                "sub_agents": [],
                "retrieval": None,
            },
        }
    )
    assert profile_content(profile) == before


@then("a profile naming a plugin has a plugins field and another id")
def plugins_field(ctx: Ctx) -> None:
    profile = ctx.profiles[-1]
    named = plugin_profile(profile, "argument_repair", plugin_id(seed()))
    assert '"plugins"' in profile_content(named)
    assert profile_id(named) != profile_id(profile)


@given(parsers.parse('the seed profile of "{agent}" with the middleware "{first}" and "{second}"'))
def profile_with(ctx: Ctx, agent: str, first: str, second: str) -> None:
    settings = HarnessSettings.model_validate({"middleware": [first, second]})
    ctx.profiles.append(HarnessProfile(agent=agent, harness=HARNESS, settings=settings))


@when(parsers.parse('the profile for the plugin "{name}" is made'))
def made(ctx: Ctx, name: str) -> None:
    ctx.made = plugin_profile(ctx.profiles[-1], name, plugin_id(seed()))


@then(parsers.parse('its middleware is "{name}" only'))
def middleware_only(ctx: Ctx, name: str) -> None:
    assert ctx.made is not None
    assert ctx.made.settings.middleware == (name,)


@then(parsers.parse('it names the plugin under "{name}"'))
def names_plugin(ctx: Ctx, name: str) -> None:
    assert ctx.made is not None
    assert ctx.made.settings.plugins == {name: plugin_id(seed())}


# --- The log's rules ------------------------------------------------------------------------


def registered(log: Log, plugin: Plugin) -> Log:
    event = ArtefactRegistered(artefact_id=plugin_id(plugin), kind="plugin", level=0, parents=())
    return add(log, event, SYSTEM)


def report_of(plugin: Plugin, passed: bool) -> PluginTested:
    return PluginTested(
        plugin=plugin.name,
        candidate=plugin_id(plugin),
        passed=passed,
        outcome="passed" if passed else "failed",
        suite="sha256:" + "5" * 64,
        cases=20,
        failed=0 if passed else 1,
        failures=() if passed else ("Repair never invents a value: added 'query'",),
        runtime="runsc",
        seconds=0.8,
    )


def last_test(log: Log) -> int:
    return max(e.seq for e in log if isinstance(e.payload, PluginTested))


@given("a run with the seed plugin registered")
def run_with_seed(ctx: Ctx) -> None:
    plugin = seed()
    log = registered(started(), plugin)
    ctx.log = add(
        log,
        PluginProposed(
            plugin=plugin.name, candidate=plugin_id(plugin), parent=None, improver="seed",
            round="seed",
        ),
        SYSTEM,
    )  # fmt: skip


@when("a person records a passing test of it")
def person_tests(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, report_of(seed(), True), PERSON)


@then(parsers.parse('the log is refused with "{code}"'))
def log_refused(ctx: Ctx, code: str) -> None:
    assert code in {p.code for p in check(ctx.log)}, check(ctx.log)


@given("the system recorded a failing test of it")
@when("the system records a failing test of it")
def system_fails(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, report_of(seed(), False), SYSTEM)


@when("the system records a passing test of it")
def system_passes(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, report_of(seed(), True), SYSTEM)


@when("a person approves it citing that test")
def person_approves(ctx: Ctx) -> None:
    plugin = seed()
    approval = PluginApproved(
        plugin=plugin.name, candidate=plugin_id(plugin), test=last_test(ctx.log), reason="read it"
    )
    ctx.log = add(ctx.log, approval, PERSON)


@when("the system approves it citing that test")
def system_approves(ctx: Ctx) -> None:
    plugin = seed()
    approval = PluginApproved(
        plugin=plugin.name, candidate=plugin_id(plugin), test=last_test(ctx.log), reason="auto"
    )
    try:
        ctx.log = add(ctx.log, approval, SYSTEM)
    except ValueError as error:
        ctx.refusal = error


@then("the envelope is refused saying only a human may record it")
def human_only(ctx: Ctx) -> None:
    assert ctx.refusal is not None
    assert "may only be recorded by a human" in str(ctx.refusal)


@when("the system records a test of an unregistered plugin")
def unregistered_test(ctx: Ctx) -> None:
    ctx.log = add(ctx.log, report_of(other(), True), SYSTEM)


@then(parsers.parse('its standing is "{standing}"'))
def standing_is(ctx: Ctx, standing: str) -> None:
    assert check(ctx.log) == ()
    assert standings(plugin_registry(ctx.log))[plugin_id(seed())] == standing


# --- Clearance in the envelope --------------------------------------------------------------


def adding(plugin: Plugin) -> HarnessProfile:
    return plugin_profile(
        HarnessProfile(agent="robin", harness=HARNESS), plugin.name, plugin_id(plugin)
    )


@given(parsers.parse('the seed plugin with the standing "{standing}"'))
def seed_standing(ctx: Ctx, standing: Standing) -> None:
    ctx.standings = {plugin_id(seed()): standing}


@when("a candidate profile adding it is checked against the seed profile")
def check_against_seed(ctx: Ctx) -> None:
    ctx.envelope = harness_envelope_problems(
        adding(seed()), HarnessProfile(agent="robin", harness=HARNESS), ctx.policy, ctx.standings
    )


@when("the same candidate is checked for a quarantined round")
@when("a candidate profile adding it is checked for a quarantined round")
def check_quarantined(ctx: Ctx) -> None:
    ctx.envelope = harness_envelope_problems(
        adding(seed()),
        HarnessProfile(agent="robin", harness=HARNESS),
        ctx.policy,
        ctx.standings,
        quarantined=True,
    )


@then(parsers.parse('the envelope refuses it naming "{text}"'))
def envelope_refuses(ctx: Ctx, text: str) -> None:
    assert any(text in problem for problem in ctx.envelope), ctx.envelope


@then("the envelope accepts it")
def envelope_accepts(ctx: Ctx) -> None:
    assert ctx.envelope == ()


@given("an incumbent profile naming a plugin nobody's standings know")
def incumbent_with_plugin(ctx: Ctx) -> None:
    ctx.profiles.append(adding(other()))


@when(
    "a candidate that keeps that plugin and turns on retry_before_reply is checked without "
    "standings"
)
def keeps_plugin(ctx: Ctx) -> None:
    incumbent = ctx.profiles[-1]
    middleware = (*incumbent.settings.middleware, "retry_before_reply")
    candidate = incumbent.model_copy(
        update={"settings": incumbent.settings.model_copy(update={"middleware": middleware})}
    )
    ctx.envelope = harness_envelope_problems(candidate, incumbent, ctx.policy)


@when("a candidate adding another plugin is checked without standings")
def adds_another(ctx: Ctx) -> None:
    incumbent = ctx.profiles[-1]
    candidate = plugin_profile(incumbent, "argument_repair", plugin_id(seed()))
    ctx.envelope = harness_envelope_problems(candidate, incumbent, ctx.policy)


# --- Old logs -------------------------------------------------------------------------------


@given("the reference registry log written before Phase 8")
def old_logs(ctx: Ctx) -> None:
    ctx.texts = [path.read_text(encoding="utf-8") for path in OLD_LOGS]


@when("it is loaded")
def it_loads(ctx: Ctx) -> None:
    for text in ctx.texts:
        found = load(text)
        assert isinstance(found, Loaded), found
        ctx.loaded.append(found)


@then("every hash verifies")
def hashes(ctx: Ctx) -> None:
    assert len(ctx.loaded) == len(OLD_LOGS)
    assert all(isinstance(e, Envelope) for found in ctx.loaded for e in found.log)


def test_the_reference_workspaces_carry_the_same_seed_plugin_and_suite() -> None:
    """The library desk and commerce-demo both seed `argument_repair` (note 051), and both hold
    its suite in the constitution (note 052): one plugin, one suite, two copies."""
    desk, town = ROOT / "fixtures" / "library-desk", ROOT / "examples" / "commerce-demo"
    for relative in (
        "plugins/argument_repair.py",
        "constitution/plugins/argument_repair/argument_repair.feature",
        "constitution/plugins/argument_repair/properties.feature",
    ):
        assert (desk / relative).read_text() == (town / relative).read_text(), relative
