Feature: The check of the processes, once an experiment run
  Under a spec's `harness.check` the processes are played against the reference once an
  experiment run, and inside a loop only when a signal the loop already measured fires. A
  check that could read nothing broken is refused, a visit it cannot read says so, it stops
  playing when nothing can change, and a gain is provisional until a check covered it.
  Design note 162.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B162.1 A check that can read no visit broken is refused
    Given a harness spec with a check of 3 plays and 3 reference plays
    When it is loaded
    Then it is refused at "reference_plays", saying "reference_plays of at least 4 can"

  Scenario: B162.1 A check without reference plays is refused
    Given a harness spec with a check of 5 plays and no reference plays
    When it is loaded
    Then it is refused at "reference_plays", saying "write reference_plays"

  Scenario Outline: B162.1 A check's fields out of range are refused, naming the field
    Given a harness spec with a check whose <field> is <value>
    When it is loaded
    Then it is refused at "<field>", saying ""

    Examples:
      | field  | value |
      | plays  | 2     |
      | plays  | 11    |
      | lost   | 0     |
      | handed | 0     |

  Scenario: B162.1 The defaults load, and a spec without a check keeps its digest
    Given a harness spec with a check of 5 plays and 10 reference plays
    When it is loaded
    Then it loads with a check of 5 plays, 2 lost pairs, 3 more hand-overs and no stacked signal
    And a harness spec without a check is recorded without the field

  Scenario Outline: B162.2 A visit the reference passed too rarely is not readable
    Given a reference that passed a visit <before> of <n> plays
    When a check of <m> plays passes it <after> times
    Then its verdict is "<verdict>"
    And the check's line reads "<line>"

    Examples:
      | before | n  | m | after | verdict      | line                               |
      | 5      | 10 | 5 | 0     | not_readable | 0 of 1 visits readable; none broken |
      | 6      | 10 | 5 | 0     | broken       | 1 of 1 visits readable; 1 broken   |
      | 9      | 10 | 5 | 1     | broken       | 1 of 1 visits readable; 1 broken   |
      | 9      | 10 | 5 | 4     | unchanged    | 1 of 1 visits readable; none broken |
      | 7      | 10 | 3 | 0     | not_readable | 0 of 1 visits readable; none broken |
      | 8      | 10 | 3 | 0     | broken       | 1 of 1 visits readable; 1 broken   |

  Scenario: B162.3 A visit that is not readable is never among the broken
    Given a reference that passed a visit 5 of 10 plays
    When a check of 5 plays passes it 0 times
    Then no visit is broken

  Scenario: B162.4 A strategy that names the check as something to change is refused
    When the strategy "Skip the end check when the pinned set held." is checked
    Then the strategy is refused, naming "the check"
    And the strategy "Check the record before you plan a change set." may be recorded

  # --- The signals ---------------------------------------------------------------------------

  Scenario Outline: B162.10 Each signal is computed from the gate's replays, fired or not
    Given a result whose pinned set passed <pw> of 4 with the change and <pwo> of 4 without
    And <lost> held-out pairs lost, <hw> cases handed to a person with the change and <hwo> without
    When the early signals are read with the default thresholds
    Then the signals that fired are "<fired>"
    And every signal is recorded with the counts it read

    Examples:
      | pw | pwo | lost | hw | hwo | fired        |
      | 4  | 4   | 0    | 0  | 0   |              |
      | 4  | 4   | 1    | 1  | 3   |              |
      | 3  | 4   | 0    | 0  | 0   | pinned       |
      | 4  | 4   | 2    | 0  | 0   | lost         |
      | 4  | 4   | 0    | 4  | 1   | handed       |
      | 3  | 4   | 2    | 3  | 0   | pinned, lost, handed |

  Scenario: B162.10 The second adoption on one agent is a signal only when the spec says so
    Given a result whose pinned set passed 4 of 4 with the change and 4 of 4 without
    And 0 held-out pairs lost, 0 cases handed to a person with the change and 0 without
    And the agent already has an adoption no check covered
    When the early signals are read with the default thresholds
    Then the signals that fired are ""
    When the early signals are read with stacked adoptions as a signal
    Then the signals that fired are "stacked"

  # --- Stopping early ------------------------------------------------------------------------

  Scenario Outline: B162.12 A visit is played again only while its verdict could change
    Given a reference that passed a visit <before> of 10 plays
    When the first 3 of 5 plays pass it <after> times
    Then the visit is <again> in the second batch

    Examples:
      | before | after | again      |
      | 10     | 3     | not played |
      | 10     | 2     | played     |
      | 10     | 0     | not played |
      | 6      | 3     | not played |
      | 6      | 0     | played     |
      | 5      | 0     | not played |

  # --- Only the scenarios that hold a readable visit (amendment of 14 Dec 2026) ---------------

  Scenario: B162.21 The reference names the scenarios a check plays
    Given a reference of 10 plays in which "shopping_trip" passed its visits "0, 8" times
    And in which "cancelled_trip" passed its visits "1, 2, 5" times
    And in which "travel_abroad" passed its visits "10, 9" times
    When the scenarios a check of 5 plays is to play are read
    Then they are "shopping_trip, travel_abroad"

  Scenario: B162.21 A visit of a scenario that is not played is not readable, with no play
    Given a reference of 10 plays in which "shopping_trip" passed its visits "0, 8" times
    And in which "cancelled_trip" passed its visits "1, 2, 5" times
    And in which "travel_abroad" passed its visits "10, 9" times
    When a check of 5 plays plays the scenarios the reference names, every visit passing
    Then no play of the check holds a journey of "cancelled_trip"
    And each visit of "cancelled_trip" is "not_readable" with 0 plays
    And the check's line reads "3 of 7 visits readable; none broken"

  Scenario: B162.22 A reference with no readable visit names no scenario
    Given a reference of 10 plays in which "shopping_trip" passed its visits "0, 5" times
    And in which "cancelled_trip" passed its visits "1, 2, 5" times
    When the scenarios a check of 5 plays is to play are read
    Then they are ""
    When a check of 5 plays plays the scenarios the reference names, every visit passing
    Then the check's line reads "0 of 5 visits readable; none broken"
    And no visit is broken

  Scenario Outline: B162.23 A reference that lacks plays leaves out only what could never be readable
    Given a reference that passed a visit <before> of <n> plays
    When the reference is to have 10 plays and the check 5
    Then the visit <may> be readable once the reference is complete

    Examples:
      | before | n  | may     |
      | 2      | 3  | may     |
      | 0      | 3  | may     |
      | 0      | 4  | may     |
      | 0      | 5  | may not |
      | 5      | 10 | may not |
      | 6      | 10 | may     |

  Scenario: B162.24 A withdrawal's repeat names only the visits it played
    Given a reference of 10 plays in which "shopping_trip" passed its visits "0, 8" times
    And in which "travel_abroad" passed its visits "10, 9" times
    When a repeat of 5 plays plays only "travel_abroad", every visit passing
    Then its verdicts name only the visits of "travel_abroad"

  # --- The rate and the clock ----------------------------------------------------------------

  Scenario: B162.17 A gain is provisional until a check covered its adoption
    Given a loop that adopted 20 points provisionally in 60 minutes
    And a loop that adopted 10 points provisionally in 60 minutes
    When the rate is read with no check recorded
    Then the verified gain is 0 points and the provisional gain 30
    And the rate's words say "provisional, no check of the processes yet: 30 points more, 15 an hour with them"
    When the rate is read with a check that covered loops "1, 2"
    Then the verified gain is 30 points and the provisional gain 0
    And the rate is 15 points an hour

  Scenario: B162.16 A reverted loop's gain leaves the rate
    Given a loop that adopted 20 points provisionally in 60 minutes
    And a loop that adopted 10 points provisionally in 60 minutes
    When the rate is read with a check that covered loops "1" and reverted loops "2"
    Then the verified gain is 20 points and the provisional gain 0
    And 1 of 2 loops is a hit

  Scenario: B162.17 A result of before the note counts as it did
    Given a loop that adopted 20 points with a run after it in 60 minutes
    When the rate is read with no check recorded
    Then the verified gain is 20 points and the provisional gain 0
    And the rate's words do not say "provisional"

  Scenario: B162.17 A check is a stage of the clock, taken out of the stage it was played in
    Given a loop whose run starts at minute 0
    And the move trial is recorded at minute 10
    And the gate's verdict is recorded at minute 40
    And a check starts at minute 41
    And a check's plays are recorded at minute 55
    And the move run_loop is recorded at minute 56
    And the move track is recorded at minute 57
    And a check starts at minute 58
    And a check's plays are recorded at minute 70
    And a check's plays are recorded at minute 76
    And the loop's end is recorded at minute 77
    When the clock is read
    Then the stage check is 32 minutes
    And the stage run_loop is 32 minutes
    And the stage closing is 2 minutes
    And the loop's own minutes are 45 and its working minutes 77

  Scenario: B162.20 A log of before the note folds with its run after an adoption
    Given a loop whose run starts at minute 0
    And the gate's verdict is recorded at minute 30
    And a run after the adoption is recorded at minute 44
    And the move run_loop is recorded at minute 45
    When the clock is read
    Then the stage after_adoption is 15 minutes
    And the stage run_loop is 30 minutes
