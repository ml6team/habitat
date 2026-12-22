@docker
Feature: The check of the processes in the environment's record
  An experiment run's derived row says "verified" of checked gains only: an adoption without
  a check adds nothing until a check covers it, and nothing once a check reverted it. The
  check's time is in the row's hours. Design note 162 (B162.14, B162.16, B162.17).

  Scenario: B162.17 A provisional gain is not in the row until the end check covers it
    Given two checked loops of the harness, the first adopting a change set for Kai
    When loop 1's log is appended to the record
    Then "harness.experiment_runs" holds a verified gain of 0 points
    When loop 2's log is appended to the record
    Then "harness.experiment_runs" holds a verified gain of 100 points
    And its hours are its loops' working time by their clocks, the end check included
    When each run's derived rows are rebuilt
    Then "harness.experiment_runs" holds a verified gain of 100 points

  Scenario: B162.16 A reverted loop's gain is not in the row
    Given two checked loops of the harness, the first adopting a change set for Kai that breaks another visit
    When loop 1's log is appended to the record
    And loop 2's log is appended to the record
    Then "harness.experiment_runs" holds a verified gain of 0 points
