Feature: Experiment C through control: register, pilot, price, a round a replicate, read
  A spec with `mechanism` plays one change's five arms on the agent's learning tasks from the
  survey of a named run, and nothing else. Design note 173.

  Background:
    Given a synthetic world where Dev fails tasks 1 and 2 by a transfer, 3 by a wrong write and 4 by a tool error, and passes 5
    And Dev's tasks "1, 2, 3, 4, 5" are learning tasks and "6" is held out

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B173.9 A spec that chains C is refused when it is read
    Given a spec for C on Dev that is chained
    Then reading the spec is refused with "a mechanism is one unchained seed with no checkpoint"

  Scenario: B173.11 C on a run that holds no survey of Dev ends refused and plays nothing
    Given a spec for C on Dev whose source holds no survey
    When C runs
    Then the run ends with "refused: exp-source holds no survey of dev"
    And nothing was played

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B173.15 C registers its design before it plays anything
    Given a spec for C on Dev
    When C runs
    Then the first of C's records is its registration, naming 5 learning tasks and the missing family "handoff"
    And the pilot plays tasks "1, 3, 4, 5" with every arm before the design is priced

  Scenario: B173.16 Every round plays the same tasks with every arm, at the round's replicate
    Given a spec for C on Dev
    When C runs
    Then every round played each of its tasks once with each of the 5 arms, at its replicate
    And round 1 plays only task 2, the one the pilot left out

  Scenario: B173.17 Each main round is read, and the last reading's ending ends the run
    Given a spec for C on Dev
    When C runs
    Then a reading follows every main round, each saying "exploratory"
    And the run ends with the last reading's ending

  Scenario: B173.21 A run of C started again plays nothing again
    Given a spec for C on Dev
    When C runs twice
    Then each round was played once

  Scenario: B173.22 A price its pilot's plays' times contradict is made again when C resumes
    Given a spec for C on Dev
    When C runs and its attempt ends in round 1
    And the log shows the pilot's plays in flight from minute 0 to 30 in one attempt and 31 to 46 in the next
    And C runs again
    Then C is priced again from a pilot of 45 minutes, after its first price, which stays in the record
