Feature: A change set is screened at decisions, and every reading counts by task
  Under a spec's `harness.screen` a held-out reading counts one pair a task, a measurement's
  arm without the change is read from the environment's record when it holds it, and a change
  set can be asked at recorded decisions before it is played. The synthetic world's loops,
  through the runner, with what the executor was asked for recorded. Design note 166.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for kai, dev with a check of 5 plays against 10 reference plays

  # --- Part 3: every reading counts by task ----------------------------------------------------

  Scenario: B166.9 A spec without a screen reads its held-out replays by pair, as before
    Given a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's held-out verdict and its result name no task count
    And loop 1's result holds a p of 18 pairs won and none lost

  Scenario: B166.12 Under a screen the held-out replays are read one pair a task
    Given the spec screens its change sets
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's held-out verdict holds 18 pairs won and 3 tasks won, 0 lost and 0 tied
    And loop 1's result holds 3 tasks won, 0 lost and 0 tied, and the p of 3 tasks won and none lost
    And loop 1's result says "of 3 tasks won 3, lost 0, tied 0" and names no held-out task
    And loop 1's trial and pinned verdicts name no task count

  # --- Part 1: a change set is screened at recorded decisions ----------------------------------

  Scenario: B166.9 Without a screen in the spec no change set is screened
    Given a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1 recorded no screen of a change set
    And loop 1's clock has no stage "screen"

  Scenario: B166.9 Without a screen in the spec a screen the lab agent chooses is refused
    Given the lab agent chooses the moves
    And a context change for Kai that fixes its class on every task
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen
    When it runs 1 loop of the lab agent
    Then loop 1's move "screen" is refused, saying "harness.screen"
    And loop 1 recorded no screen of a change set

  Scenario: B166.4 A change set that fixes no failure point is not tried
    Given the spec screens its change sets
    And a context change for Kai that changes nothing
    When it runs 1 screened harness loop
    Then loop 1's screen reads 0 fixes
    And loop 1's result is "refused_at_screen", saying "fixes no failure point"
    And loop 1 played no replay
    And loop 1's moves "trial" and "run_loop" are skipped

  Scenario: B166.5 A change set that breaks a guard point is not tried, and its reading names the point
    Given the spec screens its change sets
    And a context change for Kai that fixes its class and breaks what it did right
    When it runs 1 screened harness loop
    Then loop 1's screen reads at least 1 fix and at least 1 break
    And each broken point's reading holds its task, its tool or kind, both arms' counts, the answers' classes and two answers
    And loop 1's result is "refused_at_screen", saying "broken at task"
    And loop 1 played no replay

  Scenario: B166.2 No guard point is of a held-out task
    Given the spec screens its change sets
    And Kai's tasks "t1, t3, t5, t7, t9" are in the learning partition and "t2, t4, t6, t8" held out
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's screen has guard points, none of a held-out task of Kai
    And every failure point of loop 1's screen is a failed learning task of its class

  Scenario: B166.3 A guard candidate the start answers right too seldom is not readable, and is not asked of the change
    Given the spec screens its change sets
    And Kai's start answers its task "t7" right about half the time at a decision
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's screen lists a point of task "t7" as not readable, with the start's count
    And the changed agent was asked at no point of task "t7"

  Scenario: B166.5 A change that proposes the write where the start made it asks again, and is tried
    Given the spec screens its change sets
    And a context change for Kai that fixes its class and proposes the writes it made before
    When it runs 1 screened harness loop
    Then loop 1's screen reads 0 breaks and at least 1 point that asks again
    And loop 1's trial was played

  Scenario: B166.1 A change set is screened before its trial, at no episode, and the result counts its tokens
    Given the spec screens its change sets
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's screen is recorded before its trial, with the change set's record
    And loop 1's screen reads at least 1 fix and 0 breaks
    And the reading gives each point its kind, its task and both arms' counts
    And loop 1's result's tokens hold the screen's
    And loop 1's clock has a stage "screen"
    And loop 1's fixed order recorded no move "screen"

  Scenario: B166.8 The changed agent is asked in rounds of five, a point only while its counts are open
    Given the spec screens its change sets with 10 asks
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then every point of loop 1's screen was asked of the change 5 times
    And the start was asked 10 times at each of its points

  Scenario: B166.7 The start's answers are asked once a configuration, and read from the record after
    Given the spec screens its change sets
    And the record holds a run of the same start that tried and measured Kai's class
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's screen asked the start at no point the record's screen asked
    And loop 1's reading holds the start's counts the record's screen read

  Scenario: B166.6 Under the lab agent a screen that breaks refuses nothing
    Given the lab agent chooses the moves
    And the spec screens its change sets
    And a context change for Kai that fixes its class and breaks what it did right
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop
    When it runs 1 loop of the lab agent
    Then the lab agent was offered the move "screen" after its implement, with its sizes
    And loop 1's move "screen" was made, with the reading and the change set's record
    And loop 1's moves "trial" and "run_loop" were made after it, neither refused
    And the lab agent's ask after the screen holds the reading in the change set's line

  Scenario: B166.6 The lab agent's sizes are its own, within the ceilings
    Given the lab agent chooses the moves
    And the spec screens its change sets
    And a context change for Kai that fixes its class on every task
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen asks=10 guard=1
    When it runs 1 loop of the lab agent
    Then loop 1's screen has 1 guard point

  Scenario: B166.4 The performance agent's next ask holds the reading
    Given the spec screens its change sets
    And a context change for Kai that changes nothing
    When it runs 2 screened harness loops
    Then the performance agent's ask in loop 2 holds loop 1's reading

  # --- Part 2: the arm without the change is read from the record ------------------------------

  Scenario: B166.9 Without a screen the arm without the change is played, whatever the record holds
    Given the record holds a run of the same start that tried and measured Kai's class
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's trial, held-out and pinned replays each played 2 configurations
    And none of loop 1's replays names a run its arm was read from

  Scenario: B166.11 With no such plays in the record both arms are played
    Given the spec screens its change sets
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's trial, held-out and pinned replays each played 2 configurations
    And none of loop 1's replays names a run its arm was read from

  Scenario: B166.11 A run of another baseline condition version is not read
    Given the spec screens its change sets
    And the record holds a run of another baseline condition version that tried and measured Kai's class
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's trial, held-out and pinned replays each played 2 configurations

  Scenario: B166.11 A record with fewer plays than a measurement asks is not read for it
    Given the spec screens its change sets
    And the record holds a run of the same start whose trial played 1 time a side
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's trial replay played 2 configurations
    And loop 1's held-out and pinned replays each played 1 configuration, the changed one

  Scenario: B166.10 The arm without the change is read from the record, and its record names the runs
    Given the spec screens its change sets
    And the record holds a run of the same start that tried and measured Kai's class
    And a context change for Kai that fixes its class on every task
    When it runs 1 screened harness loop
    Then loop 1's trial, held-out and pinned replays each played 1 configuration, the changed one
    And loop 1's trial, held-out and pinned records hold both arms, as many plays a side, and name the record's run
    And each arm read holds the record's plays of its tasks
    And loop 1's result holds the counts the record's run measured
