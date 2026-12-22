Feature: The check of the processes, once an experiment run, in a loop of the harness
  Under a spec's `harness.check` a loop that adopts plays no run of the processes: its gain is
  provisional until the experiment run's end check covers it. A signal the loop already
  measured calls for the check at once. A broken visit reverts: the loop, in an early check;
  the adoptions newest first, in an end check, until a configuration holds. Design note 162,
  on the synthetic executor.

  Background:
    Given a synthetic world where Dev fails five tasks by a wrong write and Kai six by a transfer
    And a harness spec for kai, dev with a check of 5 plays against 10 reference plays

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B162.5 A loop that adopts with no signal plays no run of the processes
    Given a context change for Kai that fixes its class on every task
    When it runs 2 checked harness loops
    Then loop 1 played no run of the processes after its adoption and recorded no reference
    And loop 1's result is "adopted", provisional, with every signal recorded and none fired
    And loop 1's finding says "Its gain is provisional"
    And loop 2 started from the configuration loop 1 adopted

  Scenario: B162.6 An experiment that adopted nothing plays no check
    When it runs 2 checked harness loops
    Then no check of the processes was played
    And the last run's end says "the chain adopted nothing"

  Scenario: B162.20 A spec without a check plays the run after an adoption, as before
    Given the spec has no check
    And a context change for Kai that fixes its class on every task
    When it runs 1 checked harness loop
    Then loop 1 played a run of the processes after its adoption and was checked against the reference
    And no check of the processes was played
    And loop 1's result is "adopted" and not provisional

  # --- The end check -------------------------------------------------------------------------

  Scenario: B162.13 B162.14 The experiment's last loop ends with a check that covers the adoption
    Given a context change for Kai that fixes its class on every task
    When it runs 2 checked harness loops
    Then loop 2 played the end check on the configuration in effect, covering loop 1
    And the reference's missing plays were played at once with the end check, 10 in all
    And the end check made loop 1 checked and reverted none
    And loop 2's finding says "The end check of the processes:" and "none broken"
    And the last run's end says "verified gain" and not "provisional"
    And loop 2's clock has a stage check
    And the chain's end played the final checkpoint on the adopted configuration

  Scenario: B162.13 A shorter reference in the record is copied, and only the missing plays are played
    Given a context change for Kai that fixes its class on every task
    And the record holds a run of the same start with a reference of 3 plays
    When it runs 2 checked harness loops
    Then the end check played 7 more plays of the reference and copied 2 from the record
    And the end check made loop 1 checked and reverted none

  Scenario: B162.12 The second batch plays only the journeys whose verdict could change
    Given a context change for Kai that fixes its class on every task
    When it runs 2 checked harness loops
    Then the end check's first batch played every journey 3 times
    And its second batch played only journeys with a visit whose verdict could still change
    And each visit's verdict holds the plays it had

  Scenario: B162.27 A check that plays at once plays every journey in one batch, with the verdicts of two
    Given the spec's check plays its plays at once
    And a context change for Kai that fixes its class on every task
    When it runs 2 checked harness loops
    Then the end check played every journey 5 times in one batch
    And the end check made loop 1 checked and reverted none

  Scenario: B162.28 A spec that does not set at once keeps its digest
    Then a check spec without at once is written as it was before, and one with it holds "at_once"

  Scenario Outline: B162.29 A broken visit's line names its process once
    Then a broken <store> visit of the process <scenario> reads "<words>"

    Examples:
      | scenario       | store   | words                              |
      | shopping_trip  | airline | the shopping trip's Airline visit  |
      | cancelled_trip | retail  | the cancelled trip's Shop visit    |
      | travel_abroad  | telecom | the travel abroad's Telco visit    |

  Scenario: B162.15 A broken visit withdraws the adoptions newest first, to the first configuration that holds
    Given a context change for Kai that fixes its class on every task
    And a context change for Dev that fixes its class and breaks the Telco's visit of the travel abroad
    When it runs 3 checked harness loops
    Then the end check in loop 3 covered loops 1, 2 and read the travel abroad's Telco visit broken
    And loop 2 was withdrawn, and the broken visit's journey played again 5 times without it
    And loop 1 is checked, loop 2 reverted, and the configuration in effect is loop 2's start
    And the last run's end says "verified gain" and "100 points in"
    And the chain's end played the final checkpoint on loop 2's start

  Scenario: B162.15 B162.16 Every adoption withdrawn leaves the start, and the tracker is told
    Given a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    When it runs 2 checked harness loops
    Then the end check in loop 2 covered loops 1 and read the travel abroad's Airline visit broken
    And loop 1 is reverted and the configuration in effect is the experiment's start
    And the tracker agent was asked with the check's result, "adopted, then reverted: broke"
    And loop 2's finding says "adopted, then reverted: broke the travel abroad's Airline visit"
    And the last run's end says "every adoption was reverted" and "0 points in"

  # --- Only the scenarios that hold a readable visit (amendment of 14 Dec 2026) ---------------

  Scenario: B162.21 The end check plays no scenario without a readable visit
    Given a context change for Kai that fixes its class on every task
    And the start fails the cancelled trip's Bank visit in every run of the processes
    And the record holds a run of the same start with a reference of 10 plays
    When it runs 2 checked harness loops
    Then the end check played no reference and no journey of the cancelled trip
    And the cancelled trip's visits read "not readable" in the end check, with no play
    And the end check's line says "of 7 visits readable"
    And the end check made loop 1 checked and reverted none

  Scenario: B162.21 An early check plays no scenario without a readable visit
    Given a context change for Kai that fixes its class on every task
    And the changed arm's pinned set dips within the margin
    And the start fails the cancelled trip's Bank visit in every run of the processes
    And the record holds a run of the same start with a reference of 10 plays
    When it runs 2 checked harness loops
    Then the early check of loop 1 played no journey of the cancelled trip
    And loop 1's result is "adopted" and not provisional

  Scenario: B162.22 A check that can read no visit plays nothing and leaves the gain provisional
    Given a context change for Kai that fixes its class on every task
    And the start fails every visit it passes reliably in every run of the processes
    And the record holds a run of the same start with a reference of 10 plays
    When it runs 2 checked harness loops
    Then the end check played no run of the processes and reads "0 of 7 visits readable; none broken"
    And the end check made no loop checked and reverted none
    And loop 2's finding says "The end check of the processes: 0 of 7 visits readable"
    And the last run's end says "provisional"

  Scenario: B162.22 An early check that can read no visit leaves its loop's gain provisional
    Given a context change for Kai that fixes its class on every task
    And the changed arm's pinned set dips within the margin
    And the start fails every visit it passes reliably in every run of the processes
    And the record holds a run of the same start with a reference of 10 plays
    When it runs 1 checked harness loop
    Then loop 1's early check played no run of the processes
    And loop 1's result is "adopted" and still provisional

  Scenario: B162.23 A reference that lacks plays is played whole, and decides before the second batch
    Given a context change for Kai that fixes its class on every task
    And the start fails the cancelled trip's Bank visit in every run of the processes
    When it runs 2 checked harness loops
    Then the reference's missing plays held every scenario
    And the end check's first batch played every journey 3 times
    And no later play of the end check holds a journey of the cancelled trip
    And the cancelled trip's visits read "not readable" in the end check, with 3 plays

  Scenario: B162.24 A withdrawal's repeat names only the visits it played
    Given a context change for Kai that fixes its class on every task
    And a context change for Dev that fixes its class and breaks the Telco's visit of the travel abroad
    When it runs 3 checked harness loops
    Then the repeat's verdicts name only the visits of the travel abroad

  # --- The early check -----------------------------------------------------------------------

  Scenario: B162.11 A fired signal calls for the check at once, and a check that holds covers the adoption
    Given a context change for Kai that fixes its class on every task
    And the changed arm's pinned set dips within the margin
    When it runs 2 checked harness loops
    Then loop 1's signals that fired are "pinned"
    And loop 1 played an early check on its configuration, covering loop 1, and it reads none broken
    And loop 1's result is "adopted" and not provisional
    And loop 2 played no end check

  Scenario: B162.11 An early check that reads a visit broken reverts its loop
    Given a context change for Kai that fixes its class and breaks the Airline's visit of the travel abroad
    And the changed arm's pinned set dips within the margin
    When it runs 2 checked harness loops
    Then loop 1 played an early check that read the travel abroad's Airline visit broken
    And loop 1's result is "reverted" with no gain
    And loop 2 started from the experiment's start
    And loop 2 played no end check

  # --- Resume --------------------------------------------------------------------------------

  Scenario: B162.18 A run stopped during the end check plays it once
    Given a context change for Kai that fixes its class on every task
    When it runs 2 checked harness loops, stopped before the end check's second batch and run again
    Then loop 2 recorded one start and one record of the end check

  Scenario: B162.18 A run stopped during a withdrawal does not play the end check again
    Given a context change for Kai that fixes its class on every task
    And a context change for Dev that fixes its class and breaks the Telco's visit of the travel abroad
    When it runs 3 checked harness loops, stopped before the withdrawal's plays and run again
    Then loop 3 recorded one start and one record of the end check
    And the end check's plays were played once
    And loop 1 is checked, loop 2 reverted, and the configuration in effect is loop 2's start

  # --- Under the lab agent -------------------------------------------------------------------

  Scenario: B162.13 B162.17 An experiment run's end holds the check, the checked gain and the provisional
    Given the lab agent chooses the moves, 2 loops an experiment run and 2 experiment runs
    And a context change for Kai that fixes its class on every task
    When the checked experiment plays its loops
    Then experiment run 1 ended in loop 2 with a check that reads none broken, 100 checked points and 0 provisional
    And loop 1's ask of the lab agent for a later move names no check to play, skip or size
    And loop 2's first ask of the lab agent says loop 1's adoption has no check yet
    And experiment run 2's end says no adoption was left uncovered
