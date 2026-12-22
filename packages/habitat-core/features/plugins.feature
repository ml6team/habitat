Feature: Plugins are content-addressed code, checked before it runs, tested by the system and approved by a person
  A plugin holds one module's source, its name, the protocol, the sandbox entry point and its
  hooks. Its source passes an AST check before any of it runs. Only the system records a test;
  only a person approves; a profile may add an unapproved plugin only in a quarantined round.
  Design notes 051 and 053.

  Scenario Outline: B051.1 Source that reaches outside its allow-list is refused before it runs
    Given plugin source whose on_call <does>
    When the source is checked
    Then it is refused under the rule "<rule>" naming line <line>

    Examples:
      | does                                  | rule      | line |
      | imports os                            | import    | 1    |
      | imports socket                        | import    | 1    |
      | imports subprocess                    | import    | 1    |
      | imports codecs from json              | import    | 1    |
      | opens a file                          | name      | 3    |
      | calls eval                            | name      | 3    |
      | calls __import__                      | name      | 3    |
      | reads an attribute named __class__    | attribute | 3    |
      | reads a generator's frame             | attribute | 4    |
      | formats a string with format          | attribute | 3    |
      | runs a loop at the top of the module  | statement | 1    |

  Scenario: B051.1 A declared hook must be a top-level function of two parameters
    Given plugin source that declares on_call but defines it with one parameter
    When the source is checked
    Then it is refused under the rule "hooks" naming line 1

  Scenario: B051.1 The seed plugin passes the check
    Given the seed plugin "argument_repair" of the library desk
    When the source is checked
    Then it has no problems
    And its hooks are "on_call"

  Scenario: B051.11 Plugin ids are content addresses
    Given the seed plugin "argument_repair" of the library desk
    Then computing its id twice gives the same id
    And changing its source or its hooks changes the id

  Scenario: B051.11 A profile without plugins keeps the id it had before Phase 8
    Given the seed profile of "robin"
    Then its canonical JSON has no plugins field
    And a profile naming a plugin has a plugins field and another id

  Scenario: B051.1 A plugin's profile replaces the built-in middleware of its name
    Given the seed profile of "robin" with the middleware "argument_repair" and "loop_guard"
    When the profile for the plugin "argument_repair" is made
    Then its middleware is "loop_guard" only
    And it names the plugin under "argument_repair"

  Scenario: B053.2 Only the system records a plugin test
    Given a run with the seed plugin registered
    When a person records a passing test of it
    Then the log is refused with "test_by_system_only"

  Scenario: B053.1 Only a person approves a plugin, and only on a passing test of the same plugin
    Given a run with the seed plugin registered
    And the system recorded a failing test of it
    When a person approves it citing that test
    Then the log is refused with "approval_needs_passing_test"
    When the system approves it citing that test
    Then the envelope is refused saying only a human may record it

  Scenario: B053.1 A plugin event names a registered plugin artefact
    Given a run with the seed plugin registered
    When the system records a test of an unregistered plugin
    Then the log is refused with "unknown_artefact"

  Scenario: B053.9 Standings follow tests and approvals
    Given a run with the seed plugin registered
    Then its standing is "proposed"
    When the system records a failing test of it
    Then its standing is "failed"
    When the system records a passing test of it
    Then its standing is "tested"
    When a person approves it citing that test
    Then its standing is "approved"

  Scenario: B053.3 The envelope refuses a profile that adds an unapproved plugin outside a round
    Given the seed plugin with the standing "tested"
    When a candidate profile adding it is checked against the seed profile
    Then the envelope refuses it naming "not approved by a person"
    When the same candidate is checked for a quarantined round
    Then the envelope accepts it

  Scenario: B053.3 A candidate keeping its incumbent's plugins is not re-checked
    Given an incumbent profile naming a plugin nobody's standings know
    When a candidate that keeps that plugin and turns on retry_before_reply is checked without standings
    Then the envelope accepts it
    When a candidate adding another plugin is checked without standings
    Then the envelope refuses it naming "not approved by a person"

  Scenario: B053.5 A round may add only a plugin that passed its suite
    Given the seed plugin with the standing "failed"
    When a candidate profile adding it is checked for a quarantined round
    Then the envelope refuses it naming "has not passed its suite"

  Scenario: B053.13 Logs written before Phase 8 still verify
    Given the reference registry log written before Phase 8
    When it is loaded
    Then every hash verifies
