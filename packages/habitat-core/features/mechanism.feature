Feature: Experiment C: one change split into its context package and its tool-visibility setting
  Five arms on the agent's learning tasks: without the change (twice, for the serving noise),
  the context package alone, the setting alone and both. A pilot prices the design, the check's
  minutes are reserved first, the cap follows, and C stops with no verdict past 1.5 times the
  minutes it expected. Every reading is exploratory: learning work, read after every round.
  Design note 173.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B173.10 A change whose context package is the start's own isolates nothing
    Given a start whose Dev has context "ctx-start" and setting "set-start"
    When C is asked for context "ctx-start" and setting "set-hide"
    Then it is refused with "the context package is already dev's at the start: nothing to isolate"

  Scenario: B173.11 A held-out task is never one of C's tasks
    Given Dev's survey: task 1 failed at a transfer, task 2 failed at a write, task 3 failed at a tool error
    And task 2 is held out and the others are learning tasks
    When C chooses its tasks
    Then it plays tasks 1 and 3 and never task 2

  Scenario: B173.13 A family no learning task holds is named, and the handoff line says C cannot read it
    Given Dev's survey: task 1 failed at a transfer, task 2 failed at a write, task 3 failed at a tool error
    And every task is a learning task
    When C chooses its tasks
    Then the families missing are "handoff"
    And with no play read the handoff line reads "no learning task shows a required handoff: C cannot read whether the setting makes one impossible"

  Scenario: B173.17 A contrast that passes only note 166's line does not settle C
    Given 6 pairs where each component arm won 4 and lost 0
    When C reads round 2 of 3
    Then no ending is read
    And the context alone reads "note 166's line (0.1): gains" and "the registered line (0.0352): no difference read"

  Scenario: B173.18 C stops with no verdict past 1.5 times its expected minutes
    Given 6 pairs where each component arm won 1 and lost 1
    When C reads round 2 of 4 at 600 minutes with its stop at 555 minutes
    Then the ending reads "no verdict at 1.5 times the expected minutes"

  # --- What holds ------------------------------------------------------------------------------

  Scenario: B173.12 Each learning task's family comes from the start's own play of it
    Given Dev's survey: task 1 failed at a transfer, task 2 failed at a write, task 3 failed at a tool error
    And task 4 passed and handed over, task 5 passed
    And every task is a learning task
    When C chooses its tasks
    Then the families read "1 denial, 2 writes, 3 recovery, 4 handoff, 5 passed"

  Scenario: B173.14 The five arms change only the agent's two pieces
    Given a start whose Dev has context "ctx-start" and setting "set-start"
    When C is asked for context "ctx-change" and setting "set-hide"
    Then the arms are "unchanged ctx-start set-start, unchanged again ctx-start set-start, context alone ctx-change set-start, setting alone ctx-start set-hide, both ctx-change set-hide"

  Scenario: B173.15 The pilot takes the first task of each family
    Given Dev's survey: task 1 failed at a transfer, task 2 failed at a write, task 3 failed at a tool error
    And task 6 failed at a transfer, task 7 failed at a write
    And every task is a learning task
    When C chooses its tasks
    Then the pilot plays tasks 1, 2 and 3

  Scenario: B173.16 The pilot prices a play by its wall minutes, the check is reserved first, and the cap follows
    Given a budget of 480 minutes with 45 reserved for the check and at most 4 replicates
    When a pilot of 20 plays takes 40 minutes for 11 tasks
    Then a play costs 2 minutes, a round 110 minutes, and the cap is 3 replicates
    And C stops with no verdict past 555 minutes

  Scenario: B173.17 Every component's contrast passing both lines settles C
    Given 8 pairs where each component arm won 7 and lost 0
    When C reads round 2 of 3
    Then the ending reads "settled: every component's contrast passes both lines"

  Scenario: B173.17 The last round without a verdict is not settled at the cap
    Given 6 pairs where each component arm won 1 and lost 1
    When C reads round 3 of 3
    Then the ending reads "not settled at the cap"

  Scenario: B173.19 The arm without the change against itself reads the serving noise
    Given 6 pairs where each component arm won 1 and lost 1
    And the arm without the change again differs on 2 of the 6 pairs
    When C reads round 2 of 3
    Then the serving noise reads 2 of 6 pairs, a share of 0.3333

  Scenario: B173.20 A setting that loses every required handoff says to stop broad masking
    Given handoff task 4 passed without the change in 3 plays and failed in all 3 under both setting arms
    When C reads round 3 of 3
    Then the handoff line starts with "the setting makes a required handoff impossible"

  Scenario: B173.22 A round resumed in a later attempt counts both attempts' plays, not the time between them
    Given plays in flight from minute 0 to 30 and 2 to 29 in one attempt, and from minute 31 to 46 in the next
    Then the round was in flight for 45 minutes

  Scenario: B173.22 A price made from one attempt of the pilot is stale against its plays' times
    Given a budget of 480 minutes with 45 reserved for the check and at most 4 replicates
    When a pilot of 20 plays takes 15 minutes for 11 tasks
    Then the price is stale against a pilot in flight for 45 minutes, and not against one of 15.5
