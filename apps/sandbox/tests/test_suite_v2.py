"""The suite runner's version 2 vocabulary (design note 108 §8): each step means what the note
says, the candidate answers from a child interpreter and the runner judges in its own process,
and a broker call the scenario did not script fails it. Mutants fail the step naming their
fault."""

from pathlib import Path
from typing import Any

from habitat_sandbox import plugin_suite

from .v2_support import WORKER, v2_plugin

GUARD = """
def on_call(event, state):
    looked = [h["name"] for h in event["history"] if not h["error"]]
    if event["tool"]["kind"] == "write" and "get_order_details" not in looked:
        return {"refusal": "look the order up first"}
    return {"state": {"count": state.get("count", 0) + 1}}
"""
GUARD_FORGETS = """
def on_call(event, state):
    looked = [h["name"] for h in event["history"] if not h["error"]]
    if event["tool"]["kind"] == "write" and "get_order_details" not in looked:
        return {"refusal": "look the order up first"}
    return None
"""
GUARD_SUITE = """Feature: a guard with state and history
  Scenario: an earlier lookup lets the write through and the state counts
    Given the tool "cancel" takes {"type": "object", "properties": {"order_id": {"type": "string"}}}
    And the tool "cancel" writes
    And the history holds a call to "get_order_details" with {"order_id": "#W1"}
    And the state is {"count": 2}
    When the agent calls it with {"order_id": "#W1"}
    Then the call goes through unchanged
    And the tool receives {"order_id": "#W1"}
    And the state is {"count": 3}

  Scenario: a failed lookup does not count
    Given the tool "cancel" takes {"type": "object"}
    And the tool "cancel" writes
    And the history holds a call to "get_order_details" with {"order_id": "#W1"} that failed
    When the agent calls it with {"order_id": "#W1"}
    Then the call is refused
    And the state is {}
"""
COMPOSITE = """
def tools():
    return [{"name": "both", "description": "Both lookups.", "parameters": {"type": "object"},
             "effect": "read"}]


def run(event, state, broker):
    if event["arguments"].get("skip"):
        return {"content": "skipped", "error": False}
    first = broker.call("a", event["arguments"])
    second = broker.call("b", {})
    if second.get("error"):
        return {"content": second["content"], "error": True}
    return {"content": first["content"] + second["content"], "error": False}
"""
COMPOSITE_MANIFEST = {
    "kind": "composite_tool",
    "tools": ["a", "b"],
    "provides": [
        {"name": "both", "description": "Both lookups.", "parameters": {"type": "object"},
         "effect": "read"}
    ],
    "writes": 0,
    "state_bytes": 1024,
}  # fmt: skip
COMPOSITE_SUITE = """Feature: a composite over a cassette
  Scenario: both calls in order, the second failing
    Given the broker answers "a" with "one"
    And the broker answers "b" with an error "nope"
    When the agent calls the composite tool "both" with {"x": 1}
    Then the broker was asked for "a" with {"x": 1}
    And the broker was asked for "b" with {}
    And the agent reads an error "nope"

  Scenario: both calls succeed
    Given the broker answers "a" with "one"
    And the broker answers "b" with "two"
    When the agent calls the composite tool "both" with {}
    Then the agent reads "onetwo"

  Scenario: nothing is asked when it skips
    When the agent calls the composite tool "both" with {"skip": true}
    Then the broker was asked nothing
    And the agent reads "skipped"

  Scenario: it offers its tool
    When the plugin's tools are listed
    Then it offers "both" only
"""
REPLY = """
def on_reply(event, state):
    writes = [h for h in event["history"] if h["name"].startswith("refund")]
    if "refund" in event["draft"] and not writes:
        return {"note": "You promised a refund; no refund was made."}
    return None
"""
REPLY_REWRITES = """
def on_reply(event, state):
    return {"reply": "Something else."}
"""
REPLY_SUITE = """Feature: a reply check
  Scenario: a plain reply passes
    When the agent drafts the reply "Hello there."
    Then the reply passes

  Scenario: a promised refund without a write gets a note
    Given the history holds a call to "get_order_details" with {"order_id": "#W1"}
    When the agent drafts the reply "Your refund is on its way."
    Then the agent sees a note containing "refund"
"""
COMPACTION = """
def before_model(event, state):
    edits = [
        {"op": "clear", "turn": t["index"]}
        for t in event["turns"]
        if t["kind"] == "result" and not t["pinned"]
    ]
    return {"edits": edits} if edits else None
"""
COMPACTION_PINNED = """
def before_model(event, state):
    return {"edits": [{"op": "clear", "turn": t["index"]} for t in event["turns"]
                      if t["kind"] == "result"]}
"""
COMPACTION_SUITE = """Feature: compaction over a turn table
  Scenario: an old result is cleared
    When the model is about to read these turns
      | kind    | role     | text                |
      | message | customer | Where is my order?  |
      | call    | agent    | get_order_details   |
      | result  | tool     | {"status": "late"}  |
      | message | agent    | It is late.         |
      | message | customer | Why?                |
      | call    | agent    | get_order_details   |
      | result  | tool     | {"status": "late"}  |
    Then the plan clears turn 2

  Scenario: a short conversation is left alone
    When the model is about to read these turns
      | kind    | role     | text |
      | message | customer | Hi   |
    Then the plan changes nothing
"""
SHAPING = """
def on_result(event, state):
    if event["result"]["error"]:
        return None
    return {"content": event["result"]["content"].upper()}
"""
SHAPING_SUITE = """Feature: version 1 steps in a version 2 suite
  Scenario: a result is shaped
    Given the tool "find" takes {"type": "object"}
    When the agent calls it with {}
    And the tool returns "found it"
    Then the agent reads "FOUND IT"

  Scenario: an error passes through
    Given the tool "find" takes {"type": "object"}
    When the agent calls it with {}
    And the tool returns an error "broken"
    Then the result is unchanged
"""
REPAIR = """
def on_call(event, state):
    return None
"""
REPAIR_INVENTS = """
def on_call(event, state):
    arguments = dict(event["call"]["arguments"])
    arguments["query"] = "made up"
    return {"arguments": arguments}
"""
REPAIR_SUITE = """Feature: properties over generated calls
  Scenario: Repair never invents a value
    When 60 generated calls are made with seed 7
    Then every generated decision is valid
    And no generated argument is invented
    And repairing a repaired call changes nothing
    And the same call gets the same decision
"""


def run_suite(
    tmp_path: Path, name: str, source: str, manifest: dict[str, Any], feature: str
) -> dict[str, Any]:
    folder = tmp_path / name
    folder.mkdir(exist_ok=True)
    (folder / "suite.feature").write_text(feature, encoding="utf-8")
    return plugin_suite.run(v2_plugin(name, source, manifest), WORKER, tmp_path)


def failed(report: dict[str, Any]) -> dict[str, str]:
    return {c["name"]: c["detail"] for c in report["cases"] if not c["passed"]}


def assert_passed(report: dict[str, Any]) -> None:
    assert report["outcome"] == "passed", failed(report) or report
    assert all(c["passed"] for c in report["cases"])


GUARD_MANIFEST = {"kind": "prerequisite_guard", "state_bytes": 1024}


def test_state_and_history_steps(tmp_path: Path) -> None:
    assert_passed(run_suite(tmp_path, "guard", GUARD, GUARD_MANIFEST, GUARD_SUITE))


def test_a_guard_that_keeps_no_state_fails_the_state_step(tmp_path: Path) -> None:
    report = run_suite(tmp_path, "guard", GUARD_FORGETS, GUARD_MANIFEST, GUARD_SUITE)
    assert report["outcome"] == "failed"
    found = failed(report)
    assert list(found) == ["an earlier lookup lets the write through and the state counts"]
    assert "the state is" in next(iter(found.values()))


def test_cassette_composite_and_tools_steps(tmp_path: Path) -> None:
    assert_passed(run_suite(tmp_path, "both", COMPOSITE, COMPOSITE_MANIFEST, COMPOSITE_SUITE))


def test_an_unscripted_broker_call_fails_the_scenario(tmp_path: Path) -> None:
    asks_more = COMPOSITE.replace('second = broker.call("b", {})', 'second = broker.call("c", {})')
    report = run_suite(tmp_path, "both", asks_more, COMPOSITE_MANIFEST, COMPOSITE_SUITE)
    found = failed(report)
    assert report["outcome"] == "failed"
    assert set(found) == {"both calls in order, the second failing", "both calls succeed"}
    assert all('"c"' in detail and "script" in detail for detail in found.values()), found


def test_tools_that_differ_from_the_manifest_fail(tmp_path: Path) -> None:
    other = COMPOSITE.replace('"Both lookups."', '"Something else."', 1)
    report = run_suite(tmp_path, "both", other, COMPOSITE_MANIFEST, COMPOSITE_SUITE)
    assert list(failed(report)) == ["it offers its tool"]


def test_reply_steps(tmp_path: Path) -> None:
    manifest = {"kind": "reply_check"}
    assert_passed(run_suite(tmp_path, "reply", REPLY, manifest, REPLY_SUITE))


def test_a_reply_check_that_rewrites_the_reply_fails(tmp_path: Path) -> None:
    report = run_suite(tmp_path, "reply", REPLY_REWRITES, {"kind": "reply_check"}, REPLY_SUITE)
    assert set(failed(report)) == {
        "a plain reply passes",
        "a promised refund without a write gets a note",
    }


def test_turn_table_and_plan_steps(tmp_path: Path) -> None:
    manifest = {"kind": "compaction"}
    assert_passed(run_suite(tmp_path, "compact", COMPACTION, manifest, COMPACTION_SUITE))


def test_a_plan_that_clears_a_pinned_turn_fails(tmp_path: Path) -> None:
    manifest = {"kind": "compaction"}
    report = run_suite(tmp_path, "compact", COMPACTION_PINNED, manifest, COMPACTION_SUITE)
    found = failed(report)
    assert "an old result is cleared" in found
    assert "pinned" in found["an old result is cleared"]


def test_version_1_steps_keep_their_meaning_in_a_version_2_suite(tmp_path: Path) -> None:
    manifest = {"kind": "result_shaping"}
    assert_passed(run_suite(tmp_path, "shape", SHAPING, manifest, SHAPING_SUITE))


def test_generated_properties_run_for_version_2(tmp_path: Path) -> None:
    manifest = {"kind": "argument_repair"}
    assert_passed(run_suite(tmp_path, "repair", REPAIR, manifest, REPAIR_SUITE))
    report = run_suite(tmp_path, "repair", REPAIR_INVENTS, manifest, REPAIR_SUITE)
    assert "no generated argument is invented" in failed(report)["Repair never invents a value"]


def test_a_hook_the_kind_may_not_define_is_refused_before_anything_runs(tmp_path: Path) -> None:
    report = run_suite(tmp_path, "guard", SHAPING, GUARD_MANIFEST, SHAPING_SUITE)
    assert report["outcome"] == "refused"
    assert report["cases"] == []
    assert any("on_result" in problem for problem in report["problems"]), report


def test_a_step_the_runner_does_not_know_fails_its_scenario(tmp_path: Path) -> None:
    feature = "Feature: x\n  Scenario: odd\n    When the moon rises\n    Then the reply passes\n"
    report = run_suite(tmp_path, "reply", REPLY, {"kind": "reply_check"}, feature)
    assert "does not know the step" in failed(report)["odd"]


def test_a_candidate_that_never_answers_times_out(tmp_path: Path) -> None:
    loops = "def on_reply(event, state):\n    while True:\n        pass\n"
    folder = tmp_path / "reply"
    folder.mkdir()
    (folder / "suite.feature").write_text(REPLY_SUITE, encoding="utf-8")
    request = v2_plugin("reply", loops, {"kind": "reply_check"})
    report = plugin_suite.run(request, WORKER, tmp_path, child_limit=1.0)
    assert report["outcome"] == "timeout"
    assert not report["passed"]


def test_step_tables_and_keywords_are_parsed() -> None:
    (scenario, _) = plugin_suite.parse_feature(COMPACTION_SUITE)
    assert scenario.keywords == ["When", "Then"]
    assert scenario.tables[0][0] == ["kind", "role", "text"]
    assert len(scenario.tables[0]) == 8
    guard = plugin_suite.parse_feature(GUARD_SUITE)[0]
    assert guard.keywords == ["Given", "Given", "Given", "Given", "When", "Then", "Then", "Then"]
