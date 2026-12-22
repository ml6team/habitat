Feature: The lab agent decides what is in effect, and control says what is verified
  Under a spec's `harness.screen` and `harness.lab` a `run_loop` measures and ends nothing,
  and the lab agent adopts, refuses and reverts with a reason on the record. Control keeps
  the ceilings, the end check and the word "verified": a gain is verified when control's own
  test read its held-out plays at the threshold and a check covered its adoption with no
  readable visit broken. Design note 166, part 4.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario Outline: B166.9 Without a screen in the spec none of the deciding moves is offered or legal
    Given a loop's state without a screen that holds a measured change set
    Then the legal moves hold no "<move>"
    And the move "<move>" is refused, saying "the spec sets no harness.screen"

    Examples:
      | move   |
      | adopt  |
      | refuse |
      | revert |
      | check  |
      | keep   |

  Scenario: B166.9 Without a screen a run_loop takes no sizes and ends the loop
    Given a loop's state without a screen that holds a measured change set
    Then the legal move "run_loop" says "Ends the loop" and names no "tasks"
    And a run_loop of that change set is made with the arguments "change_set"

  Scenario: B166.15 An adoption without a held-out reading of this loop is refused
    Given a deciding loop's state that holds a change set written in this loop
    Then the legal moves hold no "adopt"
    And the move "adopt" of that change set is refused, saying "holds no held-out reading of this loop"

  Scenario: B166.15 An adoption of a change set that did not pass its checks is refused
    Given a deciding loop's state that holds a change set written in this loop
    Then the move "adopt" of the change set "0123456789ab" is refused, saying "names no change set that passed its checks"

  Scenario: B166.16 A revert with no adoption in effect is refused
    Given a deciding loop's state that holds no change set
    Then the legal moves hold no "revert"
    And the move "revert" is refused, saying "no adoption of this experiment run is in effect"

  Scenario: B166.16 A revert in a loop that holds a change set is refused
    Given a deciding loop's state that holds a change set written in this loop
    And the experiment run's loop 1 adopted, and no check covered it
    Then the legal moves hold no "revert"
    And the move "revert" is refused, saying "the loop holds a change set"

  Scenario: B166.16 A check with no adoption that no check covered is refused
    Given a deciding loop's state that holds no change set
    Then the legal moves hold no "check"
    And the move "check" is refused, saying "no adoption is in effect that no check of the processes covered"

  Scenario: B166.16 A second check in one loop is refused
    Given a deciding loop's state that holds no change set
    And the experiment run's loop 1 adopted, and no check covered it
    And a check was played in this loop
    Then the move "check" is refused, saying "a check of the processes was played in this loop"

  Scenario Outline: B166.17 A run_loop outside the spec's ceilings is refused, naming the ceiling
    Given a deciding loop's state that holds a change set written in this loop
    And the spec's held-out ceilings are 8 tasks and 3 replays
    Then a run_loop of that change set with <name> <value> is refused, saying "<words>"

    Examples:
      | name    | value | words                                                       |
      | tasks   | 9     | from 2 to 8, the spec's ceiling (harness.held_out.tasks)   |
      | tasks   | 1     | from 2 to 8, the spec's ceiling (harness.held_out.tasks)   |
      | replays | 4     | from 1 to 3, the spec's ceiling (harness.held_out.replays) |
      | replays | 0     | from 1 to 3, the spec's ceiling (harness.held_out.replays) |

  Scenario: B166.16 A keep with no ask of control's open is refused
    Given a deciding loop's state that holds no change set
    Then the move "keep" is refused, saying "keep answers control's ask after a check"

  Scenario: B166.23 After a broken check only revert and keep are legal
    Given a deciding loop's state that holds no change set
    And control asks after a check that read "the shopping trip's Airline visit broken"
    Then the legal moves are "revert, keep"
    And the move "stop" is refused, saying "revert or keep"
    And the fixed order's next move is "revert", by note 162's rule

  # --- The moves ------------------------------------------------------------------------------

  Scenario: B166.18 Under the lab agent a run_loop takes sizes, within the ceilings, and its words say it ends nothing
    Given a deciding loop's state that holds a change set written in this loop
    And the spec's held-out ceilings are 8 tasks and 3 replays
    Then the legal move "run_loop" says "does not end the loop" and names "tasks (2 to 8, 8 when left out), replays (1 to 3, 1 when left out)"
    And a run_loop of that change set is made with the arguments "change_set, tasks=8, replays=1"
    And a run_loop of that change set with tasks 4 and replays 2 is made with those sizes

  Scenario: B166.18 A measured change set may be measured again, adopted or refused
    Given a deciding loop's state that holds a measured change set
    Then the legal moves hold "run_loop", "adopt" and "refuse"
    And the move "adopt" of that change set is made, its reason kept
    And the move "refuse" of that change set is made, its reason kept

  Scenario: B166.20 A change set may be refused before any reading
    Given a deciding loop's state that holds a change set written in this loop
    Then the legal moves hold "refuse"

  Scenario: B166.21 With an adoption in effect and no change set in the loop a revert is legal
    Given a deciding loop's state that holds no change set
    And the experiment run's loop 1 adopted, and no check covered it
    Then the legal moves hold "revert" and "check"

  Scenario Outline: B166.27 The fixed order decides a measured change set by the rule
    Given a deciding loop's state that holds a measured change set the rule <would>
    Then the fixed order's next move is "<move>", with the reason "<reason>"

    Examples:
      | would           | move   | reason                    |
      | would adopt     | adopt  | by the rule: would adopt  |
      | would not adopt | refuse | by the rule: would not    |

  Scenario: B166.27 The fixed order measures a change set its trial favoured at the spec's sizes
    Given a deciding loop's state that holds a change set its trial favoured
    And the spec's held-out ceilings are 8 tasks and 3 replays
    Then the fixed order's next move is a run_loop of 8 tasks and 3 replays

  Scenario: B166.28 The moves' words carry the advice
    Given a deciding loop's state that holds a measured change set
    Then the legal move "run_loop" says "More tasks played once read more than few tasks played three times"
    And the legal move "adopt" says "Only a gain that passes control's test by task and that a check of the processes covered"
    And the legal move "refuse" says "ends the loop with nothing adopted"
    And the words of a deciding screen say "A break is a guard point" and "asks again"

  # --- What "verified" is ---------------------------------------------------------------------

  Scenario Outline: B166.25 A gain is verified only with both conditions
    Given loop 1 adopted a change set the rule <rule>
    And <check>
    Then loop 1's gain is "<state>"

    Examples:
      | rule                                                       | check                                              | state                                                                 |
      | would adopt                                                | no check covered it                                | provisional: no check yet                                             |
      | would adopt                                                | a check covered it with no visit broken            | verified                                                              |
      | would not: 4 tasks won, 1 lost of 6, p 0.19, not at 0.10   | a check covered it with no visit broken            | provisional: 4 tasks won, 1 lost of 6, p 0.19, not at 0.10            |
      | would not: 4 tasks won, 1 lost of 6, p 0.19, not at 0.10   | no check covered it                                | provisional: 4 tasks won, 1 lost of 6, p 0.19, not at 0.10; no check yet |
      | would adopt                                                | a check read "1 of 5 visits broken" and it was kept | provisional: in effect with a visit broken (1 of 5 visits broken)    |
      | would adopt                                                | a check read "1 of 5 visits broken" and it was reverted | reverted: 1 of 5 visits broken                                    |
      | would adopt                                                | the lab agent reverted it, saying "the pinned set dipped" | reverted: by the lab agent: the pinned set dipped               |

  Scenario: B166.25 A result the gate itself adopted, of before this note, is verified by its check alone
    Given loop 1 adopted a change set by the gate, with no rule's line
    And a check covered it with no visit broken
    Then loop 1's gain is "verified"

  Scenario: B166.25 A broken check that a later check clears leaves the gain verified
    Given loop 1 adopted a change set the rule would adopt
    And a check read "1 of 5 visits broken" and it was kept
    And a later check covered it with no visit broken
    Then loop 1's gain is "verified"

  Scenario: B166.26 The rate counts verified gains only, and gives the provisional gain with its reasons
    Given loop 1 adopted a change set the rule would adopt, gaining 20 points
    And loop 2 adopted a change set the rule would not adopt, gaining 30 points
    And a check covered both with no visit broken
    When the rate of the two loops is read with the reasons
    Then its verified gain is 20 points and its provisional gain 30
    And its words say "provisional: 30 points more (learning loop 2: 4 tasks won, 1 lost of 6, p 0.19, not at 0.10)"

  Scenario: B166.26 A rate read without reasons keeps note 162's words
    Given loop 1 adopted a change set the rule would adopt, gaining 20 points
    When the rate of the loop is read without reasons
    Then its words say "provisional, no check of the processes yet: 20 points more"

  Scenario: B166.21 A reverted adoption's gain leaves the rate
    Given loop 1 adopted a change set the rule would adopt, gaining 20 points
    And the lab agent reverted it, saying "the pinned set dipped"
    When the rate of the loop is read with the reasons
    Then its verified gain is 0 points and its provisional gain 0

  Scenario: B166.18 The rule's line
    Then the rule's line of a reading it would adopt is "by the rule: would adopt"
    And of one it would not, for "the pinned set fell", "by the rule: would not: the pinned set fell"
