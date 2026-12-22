"""B138.29 (design note 138 §4, note 109's amendment of 20 Oct 2026): a generated plugin that
climbed the ladder in a run, its suite rung skipped because no people's suite names it, plays
in that run's quarantined episodes and screens without a person's approval; outside them it
still needs one.

The overnight run of 20 Nov 2026: learning loop 3's harness step wrote such a plugin, and its
screen refused it ("has not passed its suite, or failed the ladder, in this run") three
times, because only a suite test, never a passed climb, made a plugin `tested`."""

from habitat_core.events import (
    Actor,
    ArtefactRegistered,
    Log,
    PluginProposed,
    PluginRungs,
    RungRecord,
)
from habitat_core.plugins import plugin_clearance_problems, plugin_registry, standings
from tests.factories import add
from tests.registry_logs import started

CANDIDATE = "sha256:" + "a" * 64
LEARNER = Actor(kind="learner", id="coding_agent")
SKIPPED = (
    "no people's suite names order_item_id_guard: skipped inside the experiment (design note "
    "138 §4); a person's approval is still needed before it leaves it"
)


def climbed(passed: bool) -> Log:
    log = add(
        started(), ArtefactRegistered(artefact_id=CANDIDATE, kind="plugin", level=0, parents=())
    )
    log = add(
        log,
        PluginProposed(
            plugin="order_item_id_guard", candidate=CANDIDATE, parent=None,
            improver="coding_agent", round="lab-s2-2-harness-a1",
        ),
        LEARNER,
    )  # fmt: skip
    rungs = (
        RungRecord(rung="static", passed=True),
        RungRecord(rung="suite", passed=True, reasons=(SKIPPED,)),
        RungRecord(rung="sealed", passed=passed),
    )
    return add(
        log,
        PluginRungs(
            plugin="order_item_id_guard", candidate=CANDIDATE, passed=passed,
            rungs=rungs if not passed else (*rungs, RungRecord(rung="replay", passed=True),
                                            RungRecord(rung="canary", passed=True)),
            round="lab-s2-2-harness-a1",
        ),
    )  # fmt: skip


def test_a_plugin_that_climbed_the_ladder_stands_tested_in_its_run() -> None:
    found = standings(plugin_registry(climbed(True)))
    assert found[CANDIDATE] == "tested"
    names = {"order_item_id_guard": CANDIDATE}
    assert plugin_clearance_problems(names, {}, found, quarantined=True) == ()


def test_outside_a_quarantined_run_it_still_needs_a_person() -> None:
    found = standings(plugin_registry(climbed(True)))
    names = {"order_item_id_guard": CANDIDATE}
    refused = plugin_clearance_problems(names, {}, found, quarantined=False)
    assert refused
    assert "not approved by a person" in refused[0]


def test_a_plugin_that_failed_a_rung_stands_failed() -> None:
    found = standings(plugin_registry(climbed(False)))
    assert found[CANDIDATE] == "failed"
    names = {"order_item_id_guard": CANDIDATE}
    assert plugin_clearance_problems(names, {}, found, quarantined=True)
