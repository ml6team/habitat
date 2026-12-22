Feature: The lab agent decides what is in effect; control measures and says what is verified
  Under a spec's `harness.screen` and `harness.lab` a `run_loop` measures and ends nothing;
  `adopt`, `refuse` and `revert` are the lab agent's, each with a reason on the record and
  control's own line beside it; the end check stays control's, and a gain is verified only
  when control's test read its held-out plays at the threshold and a check covered it. The
  asks hold the precedents with their state, what an agent does right, and what the lab
  agent decides on. The synthetic world's loops, through the runner. Design note 166, parts
  4 and 5.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a deciding spec for kai, dev with a check of 5 plays against 10 reference plays
    And a context change for Kai that fixes its class on every task

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B166.15 An adoption without a held-out reading of the loop is refused, with the reason
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; adopt
    When the experiment plays its deciding loops
    Then loop 1's move "adopt" was refused, saying "holds no held-out reading of this loop"
    And loop 1 went on after it

  Scenario Outline: B166.16 A revert or a check with no adoption in effect is refused
    Given the lab agent chooses in loop 1: <move>
    When the experiment plays its deciding loops
    Then loop 1's move "<move>" was refused, saying "<words>"
    And loop 1 played no check of the processes before its experiment run ended

    Examples:
      | move   | words                                                            |
      | revert | no adoption of this experiment run is in effect                  |
      | check  | no adoption is in effect that no check of the processes covered |

  Scenario: B166.17 A run_loop above the spec's ceiling is refused, naming the ceiling
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=99
    When the experiment plays its deciding loops
    Then loop 1's move "run_loop" was refused, saying "the spec's ceiling (harness.held_out.tasks)"
    And no held-out replay was played for the refused move

  Scenario: B166.14 B166.30 No ask of any agent names a held-out task or case
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=2; run_loop tasks=4 replays=2; adopt
    When the experiment plays its deciding loops
    Then no ask of the lab agent, the diagnostic agent, the performance agent or the tracker names a held-out task of Kai or a case of one

  # --- run_loop measures (B166.18) -----------------------------------------------------------

  Scenario: B166.18 A run_loop plays the sizes asked, gives the reading with the rule's line, and does not end the loop
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=2 replays=1; refuse
    When the experiment plays its deciding loops
    Then loop 1's first run_loop played 2 held-out tasks once a side and the pinned set
    And its move's words give look 1, "of 2 tasks won 2, lost 0, tied 0", the pinned set, the signals and "by the rule: would not"
    And its move names no held-out task
    And loop 1 went on after it
    And loop 1 played no check of the processes before its experiment run ended

  Scenario: B166.18 Asked again, a run_loop plays only what the larger size lacks, and every play counts
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop tasks=2 replays=1; run_loop tasks=3 replays=2; refuse
    When the experiment plays its deciding loops
    Then loop 1's second run_loop played 1 held-out task 2 times a side and 2 held-out tasks 1 more time a side
    And the pinned set was replayed once in loop 1
    And its second reading counts 6 plays a side over 3 tasks and gives look 2
    And loop 1's result holds 2 looks

  # --- The three moves that decide (B166.19 to B166.21) --------------------------------------

  Scenario: B166.19 B166.25 An adoption the rule would make too is in effect, and verified once the end check covers it
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    When the experiment plays its deciding loops
    Then loop 1's result is "adopted" by the lab agent, with its reason and the line "by the rule: would adopt"
    And loop 1's end names the lab agent as adopter
    And loop 1 ended with the adoption and made no further move of the lab agent
    And loop 1 hands on the change set's configuration
    And the end check in loop 1 covered loop 1 and reads none broken
    And experiment run 1 ended with 100 verified points and 0 provisional
    And its end lists the decision of loop 1 with the reason, the rule's line and "verified"
    And its end lists no decision where the lab agent and the rule differed

  Scenario: B166.19 B166.25 B166.26 An adoption against the rule stays provisional for good, and no rate counts it
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    When the experiment plays its deciding loops
    Then loop 1's result is "adopted" by the lab agent, with its reason and the line "by the rule: would not: 3 tasks won, 0 lost of 3, p 0.125, not at 0.10"
    And the end check in loop 1 covered loop 1 and reads none broken
    And experiment run 1 ended with 0 verified points and 100 provisional
    And its rate says "provisional: 100 points more (learning loop 1: 3 tasks won, 0 lost of 3, p 0.125, not at 0.10)"
    And loop 1's finding says "Its gain is provisional: 3 tasks won, 0 lost of 3, p 0.125, not at 0.10"
    And its end lists the decision of loop 1 among those where the lab agent and the rule differed

  Scenario: B166.20 A refusal ends the loop with nothing adopted, the rule's line beside the reason
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; refuse
    When the experiment plays its deciding loops
    Then loop 1's result is "refused" by the lab agent, with its reason and the line "by the rule: would adopt"
    And loop 1 adopted nothing and hands on its start
    And loop 1 played no check of the processes before its experiment run ended
    And its end lists the decision of loop 1 among those where the lab agent and the rule differed

  Scenario: B166.20 A change set may be refused before any reading
    Given the lab agent chooses in loop 1: observe; diagnose; plan; implement; refuse
    When the experiment plays its deciding loops
    Then loop 1's result is "refused" by the lab agent, with its reason and no rule's line
    And no held-out replay was played in loop 1

  Scenario: B166.21 A revert withdraws the newest adoption, with the reason, and the tracker is asked
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: revert
    When the experiment plays its deciding loops
    Then loop 2 recorded the revert of loop 1 with the lab agent's reason, and ended
    And loop 2 hands on loop 1's start
    And the tracker agent was asked with the revert and its reason
    And experiment run 1 ended with 0 verified points and 0 provisional
    And its end lists the decision of loop 2, a revert, with its reason

  # --- The check of the processes (B166.22 to B166.24) ---------------------------------------

  Scenario: B166.22 A check the lab agent asks for covers the adoptions, reverts nothing, and is played once a loop
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: check; check; end_experiment_run
    When the experiment plays its deciding loops
    Then loop 2 played a check the lab agent asked for, covering loop 1, on the configuration in effect
    And its line is in the move's words, and it reverted nothing
    And loop 2's second "check" was refused
    And loop 2 played no end check
    And experiment run 1 ended with 100 verified points and 0 provisional

  Scenario: B166.22 Note 162's signals call for no check on their own
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the changed arm's pinned set dips within the margin
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: observe
    When the experiment plays its first deciding loop
    Then loop 1's reading holds the signal "pinned" as fired, with its counts
    And loop 1 played no check of the processes

  Scenario: B166.23 After a broken end check the lab agent is asked, a revert is replayed, and the gain leaves the rate
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt; revert
    When the experiment plays its deciding loops
    Then the end check in loop 1 covered loops 1 and read the travel abroad's Airline visit broken
    And the lab agent was asked after it with the check's line, and only "revert" and "keep" were legal
    And loop 1 was withdrawn by the lab agent, and the broken visit's journey played again 5 times without it
    And loop 1 hands on its start
    And experiment run 1 ended with 0 verified points and 0 provisional
    And its end lists the decision of loop 1 with the reason, the rule's line and "reverted"

  Scenario: B166.23 B166.25 An adoption kept after a broken check is in effect and provisional, and says why
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt; keep
    When the experiment plays its deciding loops
    Then the end check in loop 1 covered loops 1 and read the travel abroad's Airline visit broken
    And loop 1 recorded the lab agent's keep with its reason, and no journey was played again
    And loop 1 hands on the change set's configuration
    And experiment run 1 ended with 0 verified points and 100 provisional
    And its rate says "in effect with a visit broken"

  Scenario: B166.24 A lab agent that gives no answer after a broken check leaves it to note 162's rule
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent fails at choice 9 of loop 1
    When the experiment plays its deciding loops
    Then loop 1 recorded a revert made in the lab agent's place, by note 162's rule
    And loop 1 was withdrawn, and the broken visit's journey played again 5 times without it
    And loop 1 hands on its start

  Scenario: B166.23 A run stopped between the lab agent's answer and the replay asks nothing twice
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt; revert
    And the run stops before the replay without loop 1
    When the experiment plays its deciding loops, each run twice
    Then the lab agent was asked once after the broken check
    And loop 1 recorded one end check and one replay without loop 1

  # --- The rule decides where the lab agent does not (B166.27) -------------------------------

  Scenario: B166.27 A decision the lab agent failed to make is the rule's, and the result names the rule
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop
    And the lab agent fails at choice 8 of loop 1
    When the experiment plays its deciding loops
    Then loop 1's result is "adopted" by the rule, with the line "by the rule: would adopt"
    And loop 1's end names the rule as adopter

  Scenario: B166.27 A loop that uses its moves on a measured change set is decided by the rule
    Given the lab agent has 7 moves a loop
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop
    When the experiment plays its deciding loops
    Then loop 1's result is "refused" by the rule, with the line "by the rule: would not: 3 tasks won, 0 lost of 3, p 0.125, not at 0.10"

  Scenario: B166.27 In the fixed order the rule decides, and the result says so
    Given the spec names no lab agent
    When it runs 1 fixed loop that screens
    Then loop 1's result is "refused" by the rule, with the line "by the rule: would not"
    And loop 1's result holds no reason of a lab agent

  # --- What the lab agent is told (B166.28, B166.33) -----------------------------------------

  Scenario: B166.28 B166.33 The lab agent's ask holds the readings, the adoptions with their state, and what it decides on
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: observe
    When the experiment plays its deciding loops
    Then loop 1's ask after the run_loop holds the reading in the change set's line: its looks, its counts by task and the rule's line
    And that line holds the change set's summary and its surfaces
    And the plan's line in that ask holds what it puts at risk
    And that ask's position holds the two conditions of "verified", the uses of held-out tasks, Kai's pinned set's size and its visits with the reference's counts
    And loop 2's first ask says the adoption of loop 1 is "provisional: no check yet"
    And the legal moves of loop 2's first ask hold "revert" and "check", each with its words

  # --- Precedents, and what an agent does right (B166.31, B166.32, B166.34) ------------------

  Scenario: B166.31 The asks hold the precedents of the agents, newest first, each with its state
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent decides in 2 loops an experiment run
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    And the lab agent chooses in loop 2: observe; diagnose; plan diagnoses=$diagnosis:dev
    When the experiment plays its deciding loops
    Then loop 2's first ask of the lab agent holds a precedent of Kai: loop 1's class, "provisional: no check yet"
    And loop 2's question to the diagnostic agent holds the same precedent
    And loop 2's plan ask for Dev holds no precedent of Kai

  Scenario: B166.31 A precedent of another experiment of the record is in the ask, and at most five an agent
    Given the record holds 6 runs of other experiments that each adopted a change for Kai without a check
    And the lab agent chooses in loop 1: observe; diagnose; plan
    When the experiment plays its deciding loops
    Then loop 1's first ask of the lab agent holds 5 precedents of Kai, the newest run's first, each "provisional: no check yet"
    And loop 1's plan ask for Kai holds the same 5 precedents

  Scenario: B166.32 The plan's and the change set's asks hold what the agent does right
    Given Kai's tasks "t1, t3, t5, t7, t9" are in the learning partition and "t2, t4, t6, t8" held out
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement
    When the experiment plays its deciding loops
    Then loop 1's plan ask and its change set ask hold Kai's guard table by tool, each tool with its passed episodes
    And both hold the reference's count for each visit of the processes Kai takes part in
    And the guard table counts no episode of a held-out task

  Scenario: B166.34 The tracker's ask holds each adoption's state, and control's entry for a result leads with it
    Given Kai's tasks "t1, t3, t7, t9" are in the learning partition and "t2, t4, t5, t6, t8" held out
    And the lab agent chooses in loop 1: observe; diagnose; plan; implement; screen; trial; run_loop; adopt
    When the experiment plays its deciding loops
    Then the tracker's ask for loop 1's result holds the adoption's state "provisional: no check yet"
    And control wrote a precedent for loop 1's result that leads with "provisional: no check yet"
    And after the end check control wrote its next version, which leads with "verified"
