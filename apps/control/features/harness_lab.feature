Feature: The lab agent chooses a loop's moves
  Under a spec's `harness.lab`, control asks the lab agent before each move for the next move,
  its arguments and its reason, checks the move, makes it with step 3's own functions and
  records it. Control makes `index` and `track` itself. A stretch of loops is an experiment
  run, and the strategy the lab agent follows has a version. Design note 159, steps 4 and 5
  (B159.81 to B159.84, B159.90 to B159.99), in the synthetic world, whose lab agent chooses
  the fixed order's next move unless a scenario scripts it.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And the telecom's tasks t1, t3, t5, t7, t9 in the learning partition and t2, t4, t6, t8 in the held-out partition
    And the airline's tasks 0, 3, 5, 7, 10, 11 in the learning partition and 1, 4, 9, 12 in the held-out partition
    And a context change for Kai that fixes its class on every task
    And a lab agent's spec for dev, kai with 2 loops an experiment run and 2 experiment runs

  Scenario: B159.80 The demo's lab agent experiment loads beside the fixed order's
    When the demo's harness experiments are loaded
    Then "harness-commerce-workstation-1" names no lab agent
    And "harness-commerce-lab-workstation-1" names a lab agent with 3 loops an experiment run, 1 experiment run and 12 moves a loop
    And the two differ in nothing else
    And the lab agent's experiment is loaded with version 1 of the workspace's strategy

  # --- A move is asked for, checked, made and recorded ---------------------------------------

  Scenario: B159.90 The lab agent is asked before every move and control makes index and track
    When the experiment plays 1 loop
    Then loop 1's moves are "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
    And the lab agent was asked 6 times in loop 1
    And every move the lab agent chose in loop 1 holds its reason, its arguments and what choosing took
    And loop 1's index and track moves hold no choice
    And every move of loop 1 is of experiment run 1
    And loop 1's ask for move 1 holds the goals, version 1 of the strategy and the legal moves "observe, end_experiment_run, stop"

  Scenario: B159.81 A move that is not legal is recorded as refused and the lab agent is asked again
    Given the lab agent chooses in loop 1: trial change_set=abcdef123456
    When the experiment plays 1 loop
    Then loop 1's moves start "trial!, observe, index, diagnose"
    And loop 1's move 1 was refused saying "names no change set"
    And loop 1's ask for move 2 says the move before was refused because "names no change set"
    And no executor call was made for loop 1's move 1

  Scenario: B159.81 A move that is no move at all is recorded with its name
    Given the lab agent chooses in loop 1: deploy target=production
    When the experiment plays 1 loop
    Then loop 1's moves start "unknown!, observe"
    And loop 1's move 1 was refused saying "is not a move"
    And loop 1's move 1 holds the argument move "deploy"

  Scenario: B159.81 Two refused moves in a row end the loop
    Given the lab agent chooses in loop 1: trial change_set=abcdef123456; deploy
    When the experiment plays 1 loop
    Then loop 1's moves are "trial!, unknown!"
    And loop 1's finding says "The lab agent chose no legal move"

  Scenario: B159.82 A lab agent that fails has the fixed order's next move made in its place
    Given the lab agent fails at choice 2 of loop 1
    When the experiment plays 1 loop
    Then loop 1's moves are "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
    And loop 1's diagnose move says it was made in the lab agent's place, with the error
    And the lab agent was asked 6 times in loop 1

  Scenario: B159.82 After three failures the lab agent is not asked again in the experiment run
    Given the lab agent fails at every choice of loop 1
    When the experiment plays 1 loop
    Then loop 1's moves are "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
    And the lab agent was asked 3 times in loop 1
    And loop 1's result is "adopted"

  Scenario: B160.71 Proposals the lab server refused are kept on the move that was chosen, and are no moves
    Given the lab agent's run for choice 2 of loop 1 had 2 proposals refused
    When the experiment plays 1 loop
    Then loop 1's moves are "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
    And loop 1's diagnose move holds the 2 refused proposals, in order, and no other move holds one
    And the lab agent was asked 6 times in loop 1
    And loop 1's result is "adopted"
    And a move with no refused proposal is recorded without the field, as before

  Scenario: B160.71 Refused proposals are kept on a move control refused, and count for no refusal in a row
    Given the lab agent chooses in loop 1: trial change_set=abcdef123456
    And the lab agent's run for choice 1 of loop 1 had 2 proposals refused
    When the experiment plays 1 loop
    Then loop 1's moves start "trial!, observe, index, diagnose"
    And loop 1's move 1 was refused saying "names no change set"
    And loop 1's trial move holds the 2 refused proposals, in order, and no other move holds one

  Scenario: B160.71 Refused proposals are kept on a move made in the lab agent's place
    Given the lab agent fails at choice 2 of loop 1
    And the lab agent's run for choice 2 of loop 1 had 2 proposals refused
    When the experiment plays 1 loop
    Then loop 1's diagnose move says it was made in the lab agent's place, with the error
    And loop 1's diagnose move holds the 2 refused proposals, in order, and no other move holds one

  Scenario: B159.82 A lab agent that is not admitted stops the chain
    Given the lab agent is not admitted in loop 1
    When the experiment plays 2 loops
    Then loop 1's moves are "stop"
    And loop 1 records that the chain stops because "not admitted"
    And loop 2 ends at once because the chain stopped

  # --- The ceilings ---------------------------------------------------------------------------

  Scenario: B159.83 A loop that uses its moves ends without a run_loop
    Given the lab agent's spec allows 4 moves a loop
    When the experiment plays 1 loop
    Then loop 1's moves are "observe, index, diagnose, plan, implement"
    And loop 1's finding says "used its 4 moves"

  Scenario: B159.83 An experiment run ends after its loops and the experiment after its experiment runs
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    When the experiment plays its loops
    Then experiment run 1 started in loop 1 and ended in loop 1 because "its learning loops are used: 1 of 1"
    And experiment run 2 started in loop 2 and ended in loop 2 because "ended the experiment run"
    And loop 2 records that the chain stops because "experiment run 2 of 2 has ended"

  Scenario: B159.83 The lab agent's stop ends the experiment and the loops left over end at once
    Given the lab agent chooses in loop 1: stop reason=@nothing
    When the experiment plays its loops
    Then loop 1's moves are "stop, track"
    And experiment run 1 started in loop 1 and ended in loop 1 because "the lab agent stopped the experiment"
    And loop 1 records that the chain stops because "the lab agent stopped the experiment"
    And loop 2 ends at once because the chain stopped
    And loop 4 ends at once because the chain stopped

  Scenario: B159.83 An experiment run the lab agent ends is followed by the next
    Given the lab agent chooses in loop 1: end_experiment_run reason=@nothing
    And the lab agent chooses in loop 2: end_experiment_run reason=@nothing
    When the experiment plays its loops
    Then experiment run 1 started in loop 1 and ended in loop 1 because "the lab agent ended the experiment run"
    And experiment run 2 started in loop 2 and ended in loop 2 because "the lab agent ended the experiment run"
    And loop 2 records that the chain stops because "experiment run 2 of 2 has ended"
    And loop 3 ends at once because the chain stopped

  # --- What the lab agent reads, and what its arguments may do --------------------------------

  Scenario: B159.84 No ask of the lab agent or of a review names a held-out task
    Given the lab agent chooses in loop 1: observe; diagnose; review record=$diagnosis:kai
    When the experiment plays 2 loops
    Then no ask of the lab agent or of a review holds a held-out task
    And the lab agent's asks say how many held-out tasks were measured on

  Scenario: B159.84 An argument is looked up against the records and never run
    Given the lab agent chooses in loop 1: observe; diagnose; review record=@command
    When the experiment plays 1 loop
    Then loop 1's move 4 was refused saying "names no diagnosis and no plan"
    And no review was asked for in loop 1

  # --- The moves' arguments -------------------------------------------------------------------

  Scenario: B159.91 A move is made with the lab agent's arguments
    Given the lab agent chooses in loop 1: observe; diagnose question=@why; plan diagnoses=$diagnosis:kai; implement plan=$plan; trial change_set=$change_set plays=1; run_loop change_set=$change_set
    When the experiment plays 1 loop
    Then loop 1's diagnostic agent was asked the lab agent's question
    And loop 1's trial played each task 1 time a side
    And loop 1's result is "adopted"

  Scenario: B159.91 A later observe plays the learning tasks again and is indexed
    Given the lab agent chooses in loop 2: observe agents=kai plays=2
    When the experiment plays 2 loops
    Then loop 2's moves start "observe, index, diagnose"
    And loop 2's observe played Kai's surveyed learning tasks 2 times and no held-out task

  Scenario: B159.133 A later observe plays its agents at once
    Given the lab agent chooses in loop 2: observe plays=1
    And an observe's surveys each wait until 2 are in flight
    When the experiment plays 2 loops
    Then loop 2's moves start "observe, index, diagnose"
    And loop 2's observe says what Kai and Dev passed, in the order the spec names them

  Scenario: B159.92 A review is the diagnostic agent's, in a run of its own, and is recorded
    Given the diagnostic agent reviews Kai's diagnosis as "not_supported"
    And the lab agent chooses in loop 1: observe; diagnose; review record=$diagnosis:kai; plan diagnoses=$diagnosis:kai
    When the experiment plays 1 loop
    Then loop 1 records a review of Kai's diagnosis with the verdict "not_supported"
    And the review's ask held the diagnosis as recorded and the experiment's other diagnoses by their records
    And loop 1's move 5 was refused saying "was reviewed"

  Scenario: B159.93 A change set is written from a diagnosis directly, starting from an adopted one
    Given the lab agent chooses in loop 2: diagnose; implement diagnosis=$diagnosis:dev like=$adopted; run_loop change_set=$change_set
    When the experiment plays 2 loops
    Then loop 2's moves start "diagnose, implement, run_loop"
    And loop 2's performance agent was asked for a change set with no plan and the lines of loop 1's adopted change set
    And loop 2 asked for no plan and played no trial
    And loop 2 has a result

  Scenario: B159.93 An implement from a diagnosis without an adopted change set is refused
    Given the lab agent chooses in loop 1: observe; diagnose; implement diagnosis=$diagnosis:kai like=abcdef123456
    When the experiment plays 1 loop
    Then loop 1's move 4 was refused saying "names with like a change set the precedents hold as adopted"

  Scenario: B159.94 A continued plan makes implement and run_loop without asking
    Given the lab agent chooses in loop 2: continue_plan plan=$plan:adopted loops=1
    When the experiment plays 2 loops
    Then loop 2's moves start "continue_plan, implement, run_loop"
    And the lab agent was asked 1 time in loop 2
    And loop 2's implement was asked for the plan loop 1 adopted
    And loop 2 has a result

  # --- Experiment runs, the strategy, the bank ------------------------------------------------

  Scenario: B159.95 An experiment run is recorded with its start, its end and its figures
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    When the experiment plays its loops
    Then experiment run 1's end holds strategy version 1, 1 loop, a gain of 100 points and its rate in words
    And every move of loop 2 is of experiment run 2
    And loop 2's index was asked for experiment run 2

  Scenario: B159.96 The minutes by stage count the choosing
    When the experiment plays 1 loop
    Then loop 1's finding says "choosing"
    And loop 1's report leads with the rate and names the experiment run's end

  Scenario: B159.97 Version 1 of the strategy is the workspace's, and each agent is given its part
    When the experiment plays 1 loop
    Then experiment run 1 starts on version 1 of the strategy, the workspace's
    And the diagnostic, the performance and the tracker agent were each asked with their part of it

  Scenario: B159.97 A revised strategy is in force from its experiment run and is written to the bank
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    And the lab agent chooses in loop 2: revise_strategy text=@revised
    When the experiment plays its loops
    Then loop 2's moves start "revise_strategy, diagnose"
    And loop 2 records version 2 of the strategy
    And control wrote the strategy to the lab agent's bank as version 2
    And loop 2's ask for move 2 holds version 2 of the strategy
    And loop 2's diagnostic agent was asked with the revised part
    And experiment run 2's end holds strategy version 2 and says "not enough experiment runs to compare strategies"

  Scenario: B159.97 A strategy is not revised in the first experiment run, nor with a protected word
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    And the lab agent chooses in loop 1: revise_strategy text=@revised
    And the lab agent chooses in loop 2: revise_strategy text=@gate
    When the experiment plays its loops
    Then loop 1's move 1 was refused saying "first move of an experiment run after the first"
    And loop 2's move 1 was refused saying "gate"
    And no strategy was revised

  Scenario: B159.98 An experiment run's entry is written by control and read by the next experiment run
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    When the experiment plays its loops
    Then control wrote experiment run 1's entry to the lab agent's bank with its figures and its moves
    And the tracker agent was asked once for what experiment run 1 showed, with no agent and no diagnosis
    And loop 2's ask for move 1 holds the bank's entries of experiment run 1

  Scenario: B159.99 One strategy version has nothing to compare
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    When the experiment plays its loops
    Then experiment run 2's end holds strategy version 1 and says "one strategy version"

  # --- A loop run again ---------------------------------------------------------------------

  Scenario Outline: B159.90 A loop stopped anywhere is run again without making a move twice
    Given the run is stopped once before <where>
    When the experiment plays 1 loop, each run again
    Then loop 1's moves are "observe, index, diagnose, plan, implement, trial, index, run_loop, index, track"
    And loop 1 numbers its moves 1 to 10 and records each record once
    And the performance agent was asked for one plan and one change set

    Examples:
      | where                         |
      | the choice of move 3          |
      | the plan's ask                |
      | the change set's ask          |
      | the trial's replay            |
      | the held-out replay           |
      | the run after                 |
      | the loop's track              |

  Scenario: B159.90 A choice whose move was not recorded is asked for again
    Given the run is stopped once before the plan's ask
    When the experiment plays 1 loop, each run again
    Then the lab agent was asked 7 times in loop 1, twice for move 4

  Scenario: B159.98 An experiment run's end stopped midway is finished once
    Given a lab agent's spec for dev, kai with 1 loop an experiment run and 2 experiment runs
    And the run is stopped once before the bank's write
    When the experiment plays 1 loop, each run again
    Then experiment run 1 started in loop 1 and ended in loop 1 because "its learning loops are used: 1 of 1"
    And control wrote experiment run 1's entry to the lab agent's bank with its figures and its moves
    And the tracker agent was asked once for what experiment run 1 showed, with no agent and no diagnosis
