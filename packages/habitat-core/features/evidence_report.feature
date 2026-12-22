Feature: A report says what was covered, what work was done and what kind of claim it makes
  Missing coverage is named by risk, the tokens of moves are reconciled with the tokens of
  the model calls, and exploratory progress is told apart from a verified claim. Design note
  167, part 9.

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B167.24 Guards that all hold do not hide a risk nothing guarded
    Given the risks "book_reservation, cancel_reservation, required_handoff, valid_denial"
    And 4 guard points that hold, none at "book_reservation" or "cancel_reservation"
    Then the coverage names "book_reservation, cancel_reservation" as not covered
    And the coverage does not read as preserved

  Scenario: B167.26 A gain on reused held-out groups is not a verified claim
    Given a result of 55.56 points on 9 held-out groups, 8 of them used before, with no covering check
    Then the claim reads "exploratory"
    And it says "8 of 9 held-out groups were used before"
    And it gives 0 verified points

  Scenario: B167.26 A stopped experiment has no verified credit, which is not evidence of no effect
    Given a result of 0 points on 0 held-out groups, 0 of them used before, with no covering check
    Then the claim reads "no evidence"
    And it says "zero verified credit is not evidence of zero effect"

  # --- What it gives -------------------------------------------------------------------------

  Scenario: B167.24 Coverage that holds every risk reads as covered
    Given the risks "required_handoff, valid_denial"
    And 4 guard points that hold, none at "book_reservation" or "cancel_reservation"
    Then the coverage names nothing as not covered

  Scenario: B167.25 The work of an experiment is reconciled with its model calls
    Given moves that recorded 11476644 tokens, 82916 of them read from the record
    And model calls of 15491739 tokens, of which checks used 1482727
    Then 11393728 tokens of moves were performed and 82916 reused
    And 2615284 tokens of calls are in no move
    And the calls exceed the moves by 35 percent

  Scenario: B167.26 A gain that passed the test on fresh groups under a covering check is verified
    Given a result of 20.0 points on 9 held-out groups, 0 of them used before, with a covering check
    Then the claim reads "verified"
    And it gives 20.0 verified points
