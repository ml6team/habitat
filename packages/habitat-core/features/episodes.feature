Feature: Episode records are hash-chained and checked
  The environment runtime logs every tool call with the states before and after; the
  grader replays that log, and the event log records the verdict once per episode.
  Design notes 013 and 016.

  Scenario: B013.9 An edited call is caught by the chain
    Given a call log of three calls
    When the result of call 1 is edited
    Then the chain check names call 1

  Scenario: B013.9 A state gap between calls is caught
    Given a call log of three calls
    When call 2 claims a different state before it
    Then the chain check names call 2

  Scenario: B016.8 A verdict for an episode that never started is reported
    Given a run with an open task and no episode started
    When a verdict is recorded for it
    Then the log check reports "episode_not_started"

  Scenario: B016.8 A second verdict for the same episode is reported
    Given a run with an episode that is already graded
    When a second verdict is recorded for it
    Then the log check reports "graded_twice"

  Scenario: B016.6 A graded episode leaves a clean log
    Given a run with an open task and no episode started
    When the episode is started, graded and completed
    Then the log check reports nothing

  Scenario: B069.1 Two episodes of the same task run at once when each has an id
    Given a run with an open task and no episode started
    When two episodes of it start with ids "e1" and "e2"
    And "e2" is graded and completed before "e1"
    Then the log check reports nothing

  Scenario: B069.1 A second verdict naming the same id is reported
    Given a run with an open task and no episode started
    When two episodes of it start with ids "e1" and "e2"
    And "e1" is graded twice
    Then the log check reports "graded_twice"

  Scenario: B069.1 A verdict naming an id that never started is reported
    Given a run with an open task and no episode started
    When two episodes of it start with ids "e1" and "e2"
    And "e3" is graded
    Then the log check reports "episode_not_started"

  Scenario: B071.6 An episode start recorded before the new fields keeps its hash
    Given an episode start recorded without an id or a profile
    When it is loaded again
    Then its hash is unchanged
