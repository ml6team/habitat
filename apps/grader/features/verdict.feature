Feature: The grader computes every verdict itself
  The verdict compares the replay of recorded calls with the gold replay. A
  runtime that reports a state the recorded calls do not produce raises a
  tamper alarm instead of a verdict. Design note 007.

  Scenario: B007.1 A mismatched snapshot is a tamper alarm, not a verdict
    Given the replay of the recorded calls gives hash "aaa"
    And the runtime reported hash "bbb"
    When the verdict is decided
    Then a tamper alarm is raised with both hashes
    And there is no pass or fail

  Scenario: B007.2 The agent's claim is not evidence
    Given an episode whose agent says the task is complete
    But the replayed database differs from gold
    When the verdict is decided
    Then the episode fails

  Scenario: B007.3 A judge never decides
    Given a task whose reward basis includes NL_ASSERTION
    And every other check passed
    But the judge-scored assertion failed
    When the episode is graded under the gate basis "DB, ACTION"
    Then it passes
    And the judge result is reported separately

  Scenario: B007.3 A gate basis that includes the judge is refused
    When a gate basis "DB, NL_ASSERTION" is declared
    Then it is refused

  Scenario: B007.8 Only the gate basis decides
    Given a task with DB, ACTION and COMMUNICATE checks
    And the DB and ACTION checks passed
    But the COMMUNICATE check failed
    When the episode is graded under the gate basis "DB, ACTION"
    Then it passes
    And the COMMUNICATE result is reported in its own column

  Scenario: B007.6 Matching hashes pass
    Given recorded, gold and reported hashes are equal
    When the verdict is decided
    Then the episode passes on basis DB
