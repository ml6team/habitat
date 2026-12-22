Feature: The harness's events are read as rows of evidence
  A survey is the source and the first observation, a later observe is an observation of the
  configuration it was played on, and a replay is an experiment's arm. Design note 167.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.1 Held-out replays of earlier experiments add no case to the source
    Given a survey of "dev" with 11 learning visits, 6 failed at a transfer
    And 9 experiments' replays of 3 held-out tasks, each failed at a transfer
    When the events are read as evidence
    Then the source snapshot holds 11 cases
    And the register counts 9 uses of each of the 3 held-out groups
    And no held-out group is fresh

  Scenario: B167.2 A survey's held-out visit is in no learner view
    Given a survey of "dev" with 11 learning visits, 6 failed at a transfer
    And the survey also played 2 held-out tasks
    When the events are read as evidence
    Then the learner view lists 11 cases and counts 2 held out

  Scenario: B167.14 A survey recorded without its configuration is current for none
    Given a survey of "dev" recorded without its configuration
    When the events are read as evidence
    Then the residual of "transfer" for "dev" reads "stale"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.23 Experiment 9, from its events: the symptom vanished after the adoption
    Given a survey of "dev" with 11 learning visits, 6 failed at a transfer
    And a survey of "kai" with 13 learning visits, 7 failed at a transfer
    And an adoption that changes the configuration of "dev"
    And a later observe of "dev" with 11 visits: 5 wrong writes, 1 missing write, 1 communication
    When the events are read as evidence
    Then the symptom of the survey's failed visits is "transfer"
    And the residual of "transfer" for "dev" reads "vanished"
    And the residual of "transfer" for "kai" reads "reproduces"
    And the residual's text says "in 0 of 11 current plays; 7 failed otherwise (wrong_write 5, communication 1, missing_write 1)"

  Scenario: B167.15 An arm read from the record is not counted twice
    Given a survey of "dev" with 11 learning visits, 6 failed at a transfer
    And a replay of 3 held-out tasks whose arm without the change was read from the record
    When the events are read as evidence
    Then the history holds 3 replicates
