Feature: A learning loop of the harness
  Under a spec's `harness`, control makes a loop's eight moves in a fixed order: observe, index,
  diagnose, plan, implement, trial, run_loop, track. Each is recorded once with its reason, its
  seconds and its tokens, and a loop run again makes only the moves it lacks. The pinned set, the
  reference and the final checkpoint are played only where a loop needs them. Design note 159,
  step 3 (B159.51 to B159.72), in the synthetic world, whose agents of the harness are scripted.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And the telecom's tasks t1, t3, t5, t7, t9 in the learning partition and t2, t4, t6, t8 in the held-out partition
    And the airline's tasks 0, 3, 5, 7, 10, 11 in the learning partition and 1, 4, 9, 12 in the held-out partition
    And a harness spec for dev, kai

  # --- What a loop refuses, first ------------------------------------------------------------

  Scenario: B159.50 A harness spec naming a seat of a team fails before anything is played
    Given a harness spec for jun, kai
    When it runs 1 harness loop that fails
    Then it failed saying "jun" is not an agent seated alone at a store, and nothing was played

  Scenario: B159.50 The demo's harness experiment loads
    When the experiment "harness-commerce-workstation-1" of the demo is loaded
    Then it names the harness's agents kai and dev, three loops, the lab runner and a pinned margin of 0.3
    And it starts from the checkpoint of the class loop's experiment, with the same layers and budget

  Scenario: B159.51 Diagnoses none of which can be tried end the loop and stop the chain
    Given a diagnostic agent that returns a class of Kai's over tasks t1, t2, a class of Lena's and a process class of Dev's
    When it runs 2 harness loops
    Then loop 1 asked for no plan and adopted nothing
    And loop 1's finding says "selects 3 held-out cases", "is not one the spec names" and "its lever, the process, has no surface"
    And loop 1 records that the chain stops because "no diagnosis can be tried"
    And loop 2 ends at once because the chain stopped

  Scenario: B159.51 A diagnosis tried before is no candidate
    When it runs 3 harness loops
    Then loop 3's finding says "tried in learning loop 1" and "tried in learning loop 2"
    And loop 3 records that the chain stops because "no diagnosis can be tried"

  Scenario: B159.52 A diagnostic agent's error ends the loop and the chain goes on
    Given a context change for Kai that fixes its class on every task
    And the diagnostic agent returns an error in loop 1
    When it runs 2 harness loops
    Then loop 1's diagnose move records the error, and the loop adopted nothing
    And loop 1 skipped plan, implement, trial, run_loop, track
    And loop 2 made all eight moves

  Scenario: B159.52 Two loops in a row without a diagnosis stop the chain
    Given the diagnostic agent returns an error in loops 1, 2
    When it runs 3 harness loops
    Then loop 2 records that the chain stops because "returned no diagnosis in 2 learning loops in a row"
    And loop 3 ends at once because the chain stopped

  Scenario: B159.53 A plan that answers "not supported" ends the loop with that verdict
    Given a performance agent whose plan for Kai is "not supported"
    When it runs 1 harness loop
    Then loop 1 recorded a plan that is not supported, with its evidence
    And loop 1 asked for no change set and played no replay
    And loop 1's result is "not_supported"
    And loop 1 skipped implement, trial, run_loop

  Scenario Outline: B159.54 A change set refused at its checks is asked for once more with the reason
    Given a performance agent whose first change set <fault>
    When it runs 1 harness loop
    Then loop 1 asked for a change set 2 times, the second with a reason that says "<why>"
    And loop 1 recorded the second change set and went on to its trial

    Examples:
      | fault                                     | why                               |
      | changes another agent                     | it changes lena                   |
      | names a surface that does not exist       | does not exist in this run        |
      | holds no change                           | holds no change                   |
      | sets a harness setting outside the envelope | outside the envelope          |
      | carries a specific of a learning case     | SYN                               |

  Scenario: B159.54 A second refusal ends the loop before anything is played
    Given a performance agent whose change sets all hold no change
    When it runs 1 harness loop
    Then loop 1 asked for a change set 2 times, the second with a reason that says "holds no change"
    And loop 1 played no replay
    And loop 1's result is "refused_at_checks"
    And loop 1 skipped trial, run_loop

  Scenario: B159.55 A trial that does not favour the change set ends the loop
    When it runs 1 harness loop
    Then loop 1's result is "refused_at_trial" and says "refused at its trial: passed 0 of 6 with the change, 0 of 6 without"
    And loop 1 played its trial and no held-out or pinned replay
    And loop 1 skipped run_loop

  Scenario: B159.56 No ask of an agent holds a held-out task
    Given a context change for Kai that fixes its class on every task
    When it runs 2 harness loops
    Then no ask of the diagnostic, the performance or the tracker agent names a held-out task or a visit of one

  Scenario: B159.57 A tracker that returns an error does not fail the loop
    Given the tracker agent returns an error in loop 1
    When it runs 1 harness loop
    Then loop 1's track move records the error and "nothing remembered"
    And loop 1 recorded no memory entry and finished

  Scenario Outline: B159.58 An agent that was not admitted ends the loop and stops the chain
    Given the <agent> agent is not admitted at <move> in loop 1
    When it runs 2 harness loops
    Then loop 1's <move> move records "not admitted"
    And loop 1 made no move after <move>, each recorded as skipped
    And loop 1 records that the chain stops because "not admitted"
    And loop 2 ends at once because the chain stopped

    Examples:
      | agent       | move      |
      | diagnostic  | diagnose  |
      | performance | plan      |
      | performance | implement |

  Scenario: B159.58 A tracker that was not admitted stops the chain after its loop's result
    Given the tracker agent is not admitted at track in loop 1
    When it runs 2 harness loops
    Then loop 1's track move records "not admitted"
    And loop 1 records that the chain stops because "not admitted"

  # --- The moves -----------------------------------------------------------------------------

  Scenario: B159.60 A loop makes its eight moves in the fixed order, each recorded once
    Given a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then loop 1 made all eight moves
    And each move of loop 1 has its number, its reason and its seconds, and the agents' moves their tokens
    And the plan, implement and run_loop moves name the records they returned

  Scenario Outline: B159.60 A loop stopped after a move is run again and makes only the moves it lacks
    Given a context change for Kai that fixes its class on every task
    When it runs 1 harness loop that is stopped before <next> and run again
    Then loop 1 made all eight moves
    And no agent was asked twice and no survey, trial or held-out replay was played twice
    And loop 1's result is "adopted"

    Examples:
      | next      |
      | index     |
      | diagnose  |
      | plan      |
      | implement |
      | trial     |
      | pinned    |
      | held_out  |
      | after     |
      | track     |

  Scenario: B159.61 The first loop's observe plays the surveys, a later loop's plays nothing
    When it runs 2 harness loops
    Then the airline's and the telecom's partitions were assigned before any survey was played
    And loop 1's observe move played both surveys and loop 1's index move followed it
    And loop 2's observe move is skipped, its reason naming the run it copied from

  Scenario: B159.61 No reference and no pinned set are played before the loop
    When it runs 1 harness loop
    Then loop 1 played no reference and no pinned set

  Scenario: B159.62 The diagnostic agent is asked with the named agents, and its diagnoses are recorded
    When it runs 1 harness loop
    Then the diagnostic agent was asked for the organisation's failure classes, naming Dev and Kai and no earlier result
    And loop 1 recorded 2 diagnoses, each with its counts on both partitions, its experiment run 1 and its loop

  Scenario: B159.132 The diagnostic agent is told that a diagnosis is of one agent
    When it runs 1 harness loop
    Then the diagnostic agent's question says a diagnosis names one of the agents in "agent" and its department, and that a class two agents share is two diagnoses

  Scenario: B159.62 A candidate made on the configuration in effect is reused without asking
    When it runs 2 harness loops
    Then the diagnostic agent was asked 1 time
    And loop 2's diagnose move is skipped, its reason naming the diagnosis of loop 1 it took
    And loop 2's class is Dev's

  Scenario: B159.112 The diagnostic agent is told what is in effect and where its cases are
    Given a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then the diagnostic agent was told that this experiment's start is in effect and no other experiment's adoption is
    And it was told that the surveys' cases were played on it, and that other experiments' cases were not
    And it was told that a class's query names no run, loop, experiment or case

  Scenario: B159.62 After an adoption the diagnostic agent is asked again, with the earlier result in words
    Given a context change for Kai that fixes its class on every task
    When it runs 2 harness loops
    Then the diagnostic agent was asked 2 times, the second naming loop 1's result

  Scenario: B159.63 The loop takes the candidate with the most failed held-out cases
    When it runs 1 harness loop
    Then loop 1's class is Kai's, its source the diagnosis, naming the diagnosis's record
    And loop 1's class has learning tasks t1, t3, t5 and holds out t2, t4, t6 with 6 replays a side

  Scenario: B159.63 The held-out tasks are at most the spec's, drawn by the seed and the loop
    Given a harness spec for dev, kai with 2 held-out tasks
    When it runs 1 harness loop
    Then loop 1's class holds out 2 of t2, t4, t6 with 9 replays a side

  Scenario: B159.64 B159.65 The plan and the change set are recorded with what they answer
    When it runs 1 harness loop
    Then the performance agent was asked for a plan with the diagnosis, its counts, Kai's configuration and the learning visits
    And loop 1 recorded the plan answering the diagnosis and the change set answering the plan
    And loop 1 recorded the change set's candidate as a proposal of its step

  Scenario: B159.67 The trial plays failed learning tasks with the change set and without
    Given a harness spec for dev, kai with a trial of 2 tasks and 3 plays
    When it runs 1 harness loop
    Then loop 1's trial played 2 failed learning tasks 3 times a side, recorded with the purpose trial

  Scenario: B159.68 B159.69 A change set the gate adopts: the pinned set, the held-out pairs, the reference, the result
    Given a context change for Kai that fixes its class on every task
    When it runs 1 harness loop
    Then loop 1 played Kai's pinned set after its trial, and no pinned set of Dev
    And loop 1 replayed its held-out and its pinned tasks, and adopted the change set
    And loop 1 played the reference's missing plays with the run after the adoption, and was checked against it
    And loop 1's result is "adopted" with both arms' counts on the trial and the held-out tasks, the pinned set's and a gain of 100 points
    And the chain's end played the final checkpoint

  Scenario: B159.69 A chain that adopted nothing plays no reference and no final checkpoint
    When it runs 2 harness loops
    Then no loop played a reference, a pinned set or a final checkpoint
    And the last run's end says "the chain adopted nothing"

  Scenario: B159.70 The tracker agent is asked once with what the loop showed, and its entries are recorded
    When it runs 1 harness loop
    Then the tracker agent was asked 1 time with the loop's diagnosis, plan, change set, result and figures
    And loop 1 recorded 2 memory entries, to the agent's bank and the precedents

  Scenario: B159.72 The loop's end holds the minutes by stage and the rate
    Given a context change for Kai that fixes its class on every task
    When it runs 2 harness loops
    Then loop 1's finding holds "Minutes by stage: observe" and "hit rate 1 of 1 loops"
    And loop 2's finding holds "hit rate 1 of 2 loops"
    And loop 2's result has a gain of 0 points

  Scenario: B159.72 The run's report and its last line lead with the rate
    Given a context change for Kai that fixes its class on every task
    When it runs 2 harness loops
    Then each loop's report leads with "Rate so far: verified gain" and its last line with "verified gain"
    And loop 1's last line says "the loop adopted its changes" and loop 2's "the loop adopted nothing"
    And loop 1's report says "hit rate 1 of 1 loops" and loop 2's "hit rate 1 of 2 loops"
