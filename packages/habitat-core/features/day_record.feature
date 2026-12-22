Feature: A town day records the harness profile and plugins each agent ran
  Each agent's bundle in `DayStarted` names its harness profile and that profile's plugins,
  and every floor episode names the profile, so a replay says which version of the loop
  produced a day's outcomes. Design note 066.

  Scenario: B066.1 Logs recorded before note 066 still verify and replay
    Given the logs recorded before note 066
    When they are loaded
    Then every hash verifies
    And the sample run's days replay as recorded

  Scenario: B066.4 A bundle without a profile records neither field
    Given the reference floor
    When a day opens
    Then no bundle in DayStarted holds a profile or plugins field

  Scenario: B066.4 A day records each agent's profile and its plugins
    Given the reference floor
    And "ava" runs profile "a" with the plugin "argument_repair" at "b"
    And "ben" runs profile "c" with no plugins
    When a day opens
    Then the bundle of "ava" in DayStarted names profile "a" and the plugin "argument_repair" at "b"
    And the bundle of "ben" in DayStarted names profile "c" and holds no plugins field

  Scenario: B066.5 A floor episode names its agent's profile
    Given the reference floor
    And "ava" runs profile "a" with no plugins
    When a day runs with every case passing
    Then every episode "ava" started names the harness of profile "a"
    And no episode of another agent names a harness

  Scenario: B066.5 A day with profiles replays from its log
    Given the reference floor
    And "ava" runs profile "a" with no plugins
    When a day runs with every case passing
    Then replaying the run from its log reproduces it
