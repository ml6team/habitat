Feature: The town engine runs working days from demand, allocation and executors
  A pure step function advances the clock, draws arrivals from each department's train tasks,
  lets the regime allocate, starts and completes cases, and records everything as events.
  Executors give each case its outcome. Design note 031.

  Scenario: B031.1 Demand queues train tasks only
    Given a floor whose departments have train, validation and sealed tasks
    When a day of demand is drawn
    Then every queued task is a train task

  Scenario: B031.2 A day keeps the floor's invariants
    Given the reference floor under the dispatcher regime with a scripted executor
    When a day runs
    Then no case starts twice and every started case was queued
    And no agent holds two cases and no seat holds two agents
    And no case starts after closing time
    And the log has no problems

  Scenario: B031.3 An agent sent to another room walks under its badges first
    Given the reference floor with a flooded retail queue under the dispatcher regime
    When a day runs
    Then every agent that walked to retail holds the retail badge
    And each of their cases started the walk's minutes after the move, at a seat that was free

  Scenario: B031.4 The same inputs give the same day
    Given the reference floor under the dispatcher regime with a scripted executor
    When a day runs twice with the same seed
    Then the two logs are equal

  Scenario: B031.5 Regimes see the same case stream
    Given the reference floor with a scripted executor
    When a day runs under the fixed regime and under the dispatcher regime with the same seed
    Then both days queued the same cases at the same minutes

  Scenario: B031.6 A handoff lands on the review desk
    Given the reference floor with a scripted executor whose first case hands off
    When a day runs
    Then CaseHandedOff is recorded before that case's EpisodeCompleted
    And the review desk holds one case file

  Scenario: B031.7 Batch outcomes complete after their minutes, live outcomes when they arrive
    Given a case started at minute 10 with a batch outcome of 12 minutes
    When the clock reaches minute 22
    Then the case completes at minute 22
    Given a live case started at minute 10
    When its outcome arrives at minute 15
    Then the case completes at minute 15

  Scenario: B031.8 A day opens with its bundles and its floor
    Given the reference floor
    When a day opens
    Then DayStarted precedes every placement and carries every agent's bundle and the layout
    And the local time shown 90 minutes later is "10:30"

  Scenario: B031.9 The same task may be queued twice as two cases
    Given a log in which retail task 5 is queued as two cases
    When it is checked
    Then it has no problems
    Given a log in which one case is started twice
    When it is checked
    Then the check names the second start

  Scenario Outline: B031.10 A live episode's minutes come from its record
    When an episode with <messages> messages and <calls> tool calls is timed
    Then it takes <minutes> minutes

    Examples:
      | messages | calls | minutes |
      | 0        | 0     | 3       |
      | 6        | 3     | 8       |
      | 10       | 5     | 13      |
