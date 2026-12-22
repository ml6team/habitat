Feature: The clock of a loop
  A loop's times are read from the times of its run's events and from nothing a process
  measured: every second of its wall time is in one stage, stopped time is shown and not
  counted, and a rate's hours are the working time of its loops. Design note 159, "The clock
  of a loop".

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.100 A move an earlier attempt began keeps the time of every attempt
    Given a loop whose run starts at minute 0
    And the move trial is recorded at minute 10
    And the move run_loop is recorded at minute 143 with 1565 seconds in its record
    When the clock is read
    Then the stage run_loop is 133 minutes
    And the stages and the stopped time sum to the wall time of 143 minutes

  Scenario: B159.101 What a loop does between two moves is in the later move's stage
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 40 with 2340 seconds in its record
    And an episode is graded at minute 41
    And the move diagnose is recorded at minute 50 with 480 seconds in its record
    When the clock is read
    Then the stage observe is 40 minutes
    And the stage diagnose is 10 minutes
    And the stages and the stopped time sum to the wall time of 50 minutes

  Scenario: B159.101 A log with no move is one stage, and an empty log has no clock
    Given a loop whose run starts at minute 0
    And an episode is graded at minute 7
    When the clock is read
    Then the minutes by stage read "Minutes by stage: in_flight 7; 7 in all, none of them stopped"
    And an empty log has no clock

  Scenario: B159.102 Time after the last move is closing once the loop recorded its end
    Given a loop whose run starts at minute 0
    And the move track is recorded at minute 5
    And the loop's end is recorded at minute 5
    And an episode is graded at minute 35
    When the clock is read
    Then the stage closing is 30 minutes
    And the stages and the stopped time sum to the wall time of 35 minutes

  Scenario: B159.102 Time after the last move is in flight while the loop has no end
    Given a loop whose run starts at minute 0
    And the move implement is recorded at minute 5
    And an episode is graded at minute 65
    When the clock is read
    Then the stage in_flight is 60 minutes
    And the minutes by stage read "Minutes by stage: implement 5, in_flight 60; 65 in all, none of them stopped"

  Scenario: B159.103 Stopped time is in no stage and not in the working time
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 10
    And an episode is graded at minute 20
    And the loop is continued at minute 140 after 7200 seconds stopped
    And the move trial is recorded at minute 150
    When the clock is read
    Then the stage trial is 20 minutes
    And the stopped time is 120 minutes
    And the working time is 30 minutes
    And the stages and the stopped time sum to the wall time of 150 minutes
    And the minutes by stage read "Minutes by stage: observe 10, trial 20; 150 in all, 120 of them stopped and not counted"

  Scenario: B159.103 Stopped seconds are at most the time the log holds before them in the stage
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 10
    And the loop is continued at minute 12 after 7200 seconds stopped
    And the move trial is recorded at minute 20
    When the clock is read
    Then the stopped time is 2 minutes
    And the stage trial is 8 minutes

  Scenario: B159.103 A log without a continuation counts all of its wall time as work
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 10
    And an episode is graded at minute 20
    And the move trial is recorded at minute 150
    When the clock is read
    Then the stopped time is 0 minutes
    And the working time is 150 minutes

  # --- The stages ----------------------------------------------------------------------------

  Scenario: B159.105 The reference and the run after an adoption are a stage of their own
    Given a loop whose run starts at minute 0
    And the move trial is recorded at minute 10
    And the gate's verdict is recorded at minute 41
    And a run after the adoption is recorded at minute 83
    And the move run_loop is recorded at minute 83
    When the clock is read
    Then the stage run_loop is 31 minutes
    And the stage after_adoption is 42 minutes
    And the minutes by stage read "Minutes by stage: trial 10, run_loop 31, after_adoption 42; 83 in all, none of them stopped"

  Scenario: B159.105 A run_loop that adopted nothing has no stage after it
    Given a loop whose run starts at minute 0
    And the move trial is recorded at minute 10
    And the gate's verdict is recorded at minute 41
    And the move run_loop is recorded at minute 42
    When the clock is read
    Then the stage run_loop is 32 minutes
    And there is no stage after_adoption

  Scenario: B159.105 Stopped time inside the run after an adoption is taken from that stage
    Given a loop whose run starts at minute 0
    And the gate's verdict is recorded at minute 30
    And an episode is graded at minute 40
    And the loop is continued at minute 100 after 3600 seconds stopped
    And a run after the adoption is recorded at minute 120
    And the move run_loop is recorded at minute 120
    When the clock is read
    Then the stage run_loop is 30 minutes
    And the stage after_adoption is 30 minutes
    And the stopped time is 60 minutes

  Scenario: B159.106 Choosing holds what the lab agent's asks took, at most the move's time
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 10 chosen in 120 seconds
    And the move diagnose is recorded at minute 11 chosen in 300 seconds
    When the clock is read
    Then the stage observe is 8 minutes
    And the stage diagnose is 0 minutes
    And the stage choosing is 3 minutes

  Scenario: B159.108 The stages are listed in the order of the moves, with what is no move after them
    Given a loop whose run starts at minute 0
    And the move trial is recorded at minute 1.5
    And the move observe is recorded at minute 3.5 chosen in 30 seconds
    And the move review is recorded at minute 4.5
    And the move unknown is recorded at minute 5
    And the loop's end is recorded at minute 5
    And an episode is graded at minute 6
    When the clock is read
    Then the minutes by stage read "Minutes by stage: observe 1.5, trial 1.5, review 1, unknown 0.5, choosing 0.5, closing 1; 6 in all, none of them stopped"

  Scenario: B159.108 A stage that is no move is left out when it rounds to nothing
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 2
    And the move index is recorded at minute 2
    And the loop's end is recorded at minute 2.0001
    When the clock is read
    Then the minutes by stage read "Minutes by stage: observe 2, index 0; 2 in all, none of them stopped"

  # --- The rate ------------------------------------------------------------------------------

  Scenario: B159.107 The rate's hours are the working time of its loops
    Given a clocked loop of 90 minutes, 30 of them stopped, that adopted a change with a gain of 40 points
    And a clocked loop of 60 minutes, 0 of them stopped, that adopted nothing
    And a clocked loop of 30 minutes with no move
    When the rate over the clocked loops is computed
    Then the rate is 40 points in 2.5 hours of work with 0.5 hours stopped, 16 an hour
    And the rate counts 1 hit of 2 loops
    And the rate's words hold "40 points in 2.5 hours of work, 0.5 stopped and not counted"

  Scenario: B159.107 A rate with nothing stopped says so
    Given a clocked loop of 60 minutes, 0 of them stopped, that adopted a change with a gain of 30 points
    When the rate over the clocked loops is computed
    Then the rate's words hold "30 points in 1 hours of work, none stopped"

  Scenario: B159.107 Loop time is read from the clock, the run after an adoption included
    Given a loop whose run starts at minute 0
    And the move observe is recorded at minute 40
    And the move diagnose is recorded at minute 50
    And the move plan is recorded at minute 52
    And the move implement is recorded at minute 54
    And the move trial is recorded at minute 64
    And the gate's verdict is recorded at minute 94
    And a run after the adoption is recorded at minute 134
    And the move run_loop is recorded at minute 134 with 60 seconds in its record
    And the move track is recorded at minute 135
    When the rate of that loop is computed, with a result
    Then the loop time is 84 minutes

  # --- Old logs ------------------------------------------------------------------------------

  Scenario: B159.111 A loop recorded before the clock is read from its events' times
    Given the events of a loop in the shape of the first experiment's loop 1
    When the clock is read
    Then its moves' own seconds sum to 94.98 minutes
    And the stage run_loop is 48.82 minutes
    And the stage after_adoption is 84.55 minutes
    And the stages and the stopped time sum to the wall time of 203.54 minutes

  Scenario: B159.103 B159.111 A continuation is an event of the log, and a move's record is as it was
    Given the log of a loop continued after 90 seconds, its moves recorded without the clock's fields
    When its clock is read from the log
    Then the stopped time is 1.5 minutes
    And the continuation's record names the loop and its 90 stopped seconds
