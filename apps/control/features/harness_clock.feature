Feature: The clock of a loop of the harness
  A loop's finding, its recorded minutes, its result's seconds, the rate and the run's last
  line are read from the times of the run's events by one function. A move taken up again by
  a later attempt keeps the time of every attempt, and the time no attempt was running is
  recorded, shown and not counted. Design note 159, "The clock of a loop" (B159.100 to
  B159.109), in the synthetic world, on a clock that only the plays and the agents' asks move.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And the telecom's tasks t1, t3, t5, t7, t9 in the learning partition and t2, t4, t6, t8 in the held-out partition
    And the airline's tasks 0, 3, 5, 7, 10, 11 in the learning partition and 1, 4, 9, 12 in the held-out partition
    And a context change for Kai that fixes its class on every task
    And a harness spec for dev, kai

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B159.100 A run_loop taken up again keeps the time of the attempt that began it
    When it runs 1 clocked loop that is stopped before the held-out replays, stays stopped 120 minutes and is run again
    Then loop 1's run_loop move holds only the seconds of the attempt that recorded it
    And loop 1's finding gives run_loop the minutes of its pinned set's play and of its held-out replays
    And loop 1's finding gives after_adoption the minutes of the reference's and the run after's plays
    And loop 1 made no move twice

  Scenario: B159.103 B159.104 The time no attempt was running is recorded, shown and not counted
    When it runs 1 clocked loop that is stopped before the held-out replays, stays stopped 120 minutes and is run again
    Then loop 1 recorded 1 continuation, of 120 minutes
    And loop 1's finding says "120 of them stopped and not counted"
    And loop 1's finding's stages and its stopped minutes sum to its wall minutes
    And loop 1's recorded minutes are its wall minutes less 120
    And loop 1's finding states the rate over its working hours, 2 stopped and not counted

  Scenario: B159.104 A first attempt and a finished run record no continuation
    When it runs 1 clocked loop, and its finished run is run again
    Then loop 1 recorded 0 continuations, of 0 minutes
    And the second run added nothing to loop 1's log

  Scenario: B159.101 The stages of a loop's finding sum to its wall time
    When it runs 2 clocked loops
    Then loop 1's finding lists the stages observe, index, diagnose, plan, implement, trial, run_loop, after_adoption, track
    And loop 1's finding's stages and its stopped minutes sum to its wall minutes
    And loop 2's finding's stages and its stopped minutes sum to its wall minutes
    And loop 1's recorded minutes are its wall minutes less 0
    And loop 1's finding says "none of them stopped"

  # --- One clock for every figure ------------------------------------------------------------

  Scenario: B159.108 The tracker's figures and the result hold the clock's figures
    When it runs 1 clocked loop
    Then the tracker was given loop 1's stages up to its ask, as its finding has them, and 0 stopped minutes
    And loop 1's result's seconds are the loop's working time up to its record

  Scenario: B159.109 A finding states the rate with the clock up to the loop's end
    When it runs 2 clocked loops
    Then each loop's finding states the rate of the loops' clocks read up to its last event before its end
    And loop 2's finding states more hours of work than loop 1's

  Scenario: B159.109 The last line of the chain's last loop counts the final checkpoint
    When it runs 1 clocked loop
    Then the chain's end played the final checkpoint after loop 1's end
    And loop 1's last line states the rate of its clock read up to its last event before its stop
    And loop 1's last line states more hours of work than its finding

  Scenario: B159.109 An experiment run's end states its loops' working hours
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 1 experiment runs
    When it runs 1 clocked loop under the lab agent
    Then loop 1's finding lists choosing with the minutes the lab agent's asks took
    And the experiment run's end states the hours of its loop's clock read up to that event

  Scenario: B159.110 An experiment run's row reads each loop's clock up to its latest recorded mark
    When it runs 2 clocked loops
    Then the experiment run's row would start at loop 1's first event and end at loop 2's stop
    And its hours would be the hours of loop 2's last line
    And an event after a loop's latest move, continuation, end or stop would add nothing to them
