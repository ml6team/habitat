Feature: Control climbs a code candidate up the testing ladder
  Static checks, the people's suite, sealed properties, a replay with a differential diff and
  canaries, cheapest first, through the sandbox; each climb recorded as `PluginRungs` by the
  system. The workspace's composite tool and guard pass. Design note 109 §6.

  Scenario: B109.2 A candidate that fails its suite climbs no further
    Given a candidate of "lookup_before_write" that refuses every write
    When control climbs it up the ladder
    Then the climb stops at the suite naming a failing case
    And no replay or canary ran
    And PluginRungs is recorded by the system

  Scenario: B109.11 The composite tool passes every offline rung
    Given the workspace's plugin "find_order"
    When control climbs it up the ladder
    Then it passes the static, suite, sealed, replay and canary rungs

  Scenario: B109.11 The guard passes every offline rung
    Given the workspace's plugin "lookup_before_write"
    When control climbs it up the ladder
    Then it passes the static, suite, sealed, replay and canary rungs

  Scenario: B109.6 A guard that refuses an allow-case fails the canaries
    Given a candidate of "lookup_before_write" that also refuses "get_user_details", which its suite never calls
    And a recorded passing train episode on another task that called "get_user_details"
    When control climbs it up the ladder
    Then it passes the static, suite, sealed and replay rungs
    And it fails the canary rung as a phantom guardrail
