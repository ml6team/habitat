Feature: Trials and changes on the map (design note 146 §2, §4)
  A trial is the old way and the new way getting the same case, side by side in the lab. A
  learning change shows as the process changing: a step appears, moves or goes.

  Scenario: B146.14 the agent on trial sits at both lab benches
    Given a trial in progress
    When the map is shown
    Then the agent on trial is drawn at both lab benches
    And one is tagged "<name>, the old way" and the other "<name>, the new way"
    And each bench has the same case on it
    And the agent's own desk is empty
    And the lab's sign says "Active"

  Scenario: B146.14 after the trial the agent is one figure again
    Given a trial that has ended
    When the map is shown
    Then the agent is drawn once, where its state puts it
    And the lab's benches are empty

  Scenario: B146.18 a change that adds, moves or removes a step shows as the process changing
    Given a process and a change to it that was adopted
    When the map is shown after it
    Then the strip and the floor line show the changed process
    And a step that was added or moved is marked new, on the strip and on its zone's sign
    And its leg of the line is drawn in the colour of a change
    Given the change is on trial, not adopted
    Then the step is marked on trial and its leg is dashed
    And the process as it was stays as it was for every other step

  Scenario: B146.18 the change is read from the log
    Given a log with no change to a process
    Then every process shows as the environment declares it
    Given a log that records a change to a process on trial
    Then the map shows the process as the change makes it, its new step on trial
    Given the log then records the change adopted
    Then the step is marked new for the rest of the run
    Given the log records the trial withdrawn instead
    Then the process shows as it was before the trial
    And a change to a process the environment does not declare changes nothing

  Scenario: B146.18 a replay shows the process changing
    Given the back office's replay with a change to the payment release on trial, then adopted
    When the replay stands before the change
    Then the strip has three stations
    When it stands after the change is adopted
    Then the strip has four stations and the added one is marked new
    And the floor's sign of that step's zone carries the same mark
