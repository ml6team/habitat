@docker
Feature: A loop of the harness in the environment's record
  A loop's moves, its plan, its change set and its result are rows of the derived `harness`
  tables, written by the events they are derived from and rebuilt from the log; a held-out
  task's uses are counted once a held-out replay; control reads a class's tasks on both
  partitions. Design note 159, step 3 (B159.51, B159.68, B159.73).

  Background:
    Given a loop of the harness that adopted a change set for Kai, played in the synthetic world
    And the telecom's tasks t1, t3, t5 in the learning partition and t2, t4, t6 in the held-out partition of the record

  Scenario: B159.73 A loop's records and moves are derived rows, with what each answers
    When the loop's log is appended to the record
    Then "harness.records" holds its diagnoses, its plan, its change set and its result, each with its experiment run and loop
    And the plan answers the diagnosis, the change set the plan and the result the change set, with the verdict "adopted"
    And "harness.moves" holds its eight moves in order, each with its tool, reason, seconds and tokens
    And "harness.experiment_runs" holds experiment run 1 with 1 loop, a gain of 100 points, its clock's hours and the moves' tokens

  Scenario: B159.73 The derived rows are rebuilt from the log
    When the loop's log is appended to the record
    And the run's derived rows are rebuilt
    Then the records, the moves and the experiment run are the same as before

  Scenario: B159.68 A held-out task's uses are counted once a held-out replay
    When the loop's log is appended to the record
    Then the held-out tasks the loop measured have 1 use each, and a learning task none
    When the run's derived rows are rebuilt
    Then the held-out tasks the loop measured have 1 use each, and a learning task none

  Scenario: B159.51 Control reads a class's tasks at a department on each partition
    Given a graded step at the telecom for tasks t1, t2, t3, t4, t5, t6, the even ones failed, and one at the airline
    When control reads the tasks of the class query that selects every step's case, at the telecom
    Then the learning tasks are t1, t3, t5, each with 1 case that passed, and the held-out tasks t2, t4, t6, each with 1 case and none passed
