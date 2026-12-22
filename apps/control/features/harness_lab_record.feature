Feature: The lab agent's moves and experiment runs in the environment's record
  Under `harness.lab` a move's derived row holds the lab agent's reason and arguments and its
  experiment run's real number; an experiment run's row holds the strategy version it ran on
  and why it ended; a review is a record. All are rebuilt from the log. Design note 159, steps
  4 and 5 (B159.81, B159.90, B159.92, B159.95, B159.97).

  Background:
    Given an experiment of two experiment runs of one loop, played in the synthetic world, whose lab agent has a diagnosis reviewed, has a move refused and revises its strategy in the second
    And the telecom's tasks t1, t3, t5 in the learning partition and t2, t4, t6 in the held-out partition of the record

  Scenario: B159.90 A move's row holds the lab agent's reason, its arguments and its experiment run
    When the experiment's logs are appended to the record
    Then "harness.moves" holds every move of each loop under its experiment run, in order
    And each row holds the move's reason, the lab agent's arguments, and its seconds and tokens with the choosing
    And the refused move's row holds why it was refused
    And the row of the move chosen after two refused proposals holds them, and no other row any

  Scenario: B159.95 An experiment run's row holds its strategy and why it ended
    When the experiment's logs are appended to the record
    Then "harness.experiment_runs" holds experiment run 1 on strategy 1 and experiment run 2 on strategy 2
    And each holds why it ended, its loop, its clock's hours and its moves' tokens

  Scenario: B159.92 A review is a record that answers what it reviewed
    When the experiment's logs are appended to the record
    Then "harness.records" holds the review with its verdict, answering the diagnosis

  Scenario: B159.90 The derived rows are rebuilt from the logs
    When the experiment's logs are appended to the record
    And each run's derived rows are rebuilt
    Then the records, the moves and the experiment runs are the same as before
