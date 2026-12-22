Feature: A town day names the profile and plugins each agent runs from the workspace run
  The floor reads each agent's active harness profile from the workspace run, as it reads
  its context, and records the profile's id and plugins in the agent's bundle. Design
  note 066.

  Scenario: B066.4 A synthetic day records the active profile and its plugins
    Given the reference workspace with fake services
    And "ava"'s active harness in the workspace run names the plugin "argument_repair"
    When a synthetic town day runs
    Then the bundle of "ava" in the day's DayStarted names her active profile and its plugin
    And every episode "ava" started that day names her active profile

  Scenario: B066.4 An agent with no active profile records none
    Given the reference workspace with fake services
    When a synthetic town day runs
    Then no bundle in the day's DayStarted holds a profile
