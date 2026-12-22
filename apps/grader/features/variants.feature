Feature: The grader replays episodes on variants from the unwrapped environment
  Setup calls are replayed from reset, blocked calls are skipped, and the environment's own
  result is what replay must reproduce. Nothing a component did to its copy of the state can
  reach the verdict. Design note 026.

  Scenario: B026.4 A touched episode gets the verdict of the unwrapped environment
    Given an episode on task "t1" in which the agent cancelled order "o1" and a rule touched its copy of the state
    And the same calls recorded without a variant
    When both are graded
    Then both pass with the same checks

  Scenario: B026.8 A variant that already holds gold's effects is ungradable
    Given an episode on task "t1" on a variant whose setup cancels order "o1", in which the agent did nothing
    When it is graded
    Then the outcome is ungradable because the variant makes the task a no-op

  Scenario: B026.9 Setup is replayed from reset and must reach the recorded start
    Given an episode on task "t1" on a variant whose setup cancels order "o2", in which the agent cancelled order "o1"
    When it is graded
    Then it passes
    When the record's setup is changed to cancel nothing and it is graded again
    Then the outcome is a tamper alarm naming the setup

  Scenario: B026.10 A blocked call is skipped, and must not have changed the state
    Given an episode on task "t1" in which a cancel of order "o2" was blocked and the agent then cancelled order "o1"
    When it is graded
    Then it passes
    When the blocked entry's after digest is changed and the record is graded again
    Then the outcome is a tamper alarm naming call 0

  Scenario: B026.11 A replaced observation keeps the environment's result for replay
    Given an episode on task "t1" in which a look at order "o1" was shown as "status unclear" and the agent cancelled order "o1"
    When it is graded
    Then it passes
    When the entry's result is changed to the shown text and the record is graded again
    Then the outcome is a tamper alarm naming call 0

  Scenario: B027.2 A variant that keeps gold from running is unsolvable, and the answer names no gold
    Given a variant of task "t1" whose rules block every cancel
    When the grader checks whether it is solvable
    Then it is not solvable, because gold calls stayed blocked
    And the answer names no tool call or argument

  Scenario: D10 A variant of a task with a COMMUNICATE check is graded with the gold-replay gate
    Given a shop whose tasks also check what the agent told the customer
    And a variant of task "t1" whose rules block the first cancel only
    When the grader checks whether it is solvable
    Then it is solvable

  Scenario: B027.2 A variant that blocks gold once is solvable with a retry
    Given a variant of task "t1" whose rules block the first cancel only
    When the grader checks whether it is solvable
    Then it is solvable
