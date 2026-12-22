Feature: A screen that fixes nothing says what it did not ask at
  The screen asks a change set at the located failures of its diagnosis's learning tasks. A cause
  at an earlier decision is not asked there, so under version 2, where the start is read against
  itself, a screen that fixes no failure point says so, and that the trial reads such a fix. The
  words change; no count, event or rule does. Design note 174 (B174.4).

  # --- What must not happen, first -----------------------------------------------------------

  Scenario: B174.4 A screen that fixes a failure point says nothing more
    Given the start read against itself fixes 1 of 3 failure points
    When the words are put together for a change that fixes 1 failure point
    Then the words do not say what the screen did not ask at

  Scenario: B174.4 The start against itself given no change's count reads as before
    Given the start read against itself fixes 1 of 3 failure points
    When the words are put together with no change's count
    Then the words are "the start against itself: 1 of 3 failure points read fixed, 0 of 0 guard points broken; ambiguous: trial it before a held-out reading"

  # --- What it says ----------------------------------------------------------------------------

  Scenario: B174.4 A screen that fixes nothing says it asked only at the located failures
    Given the start read against itself fixes 1 of 3 failure points
    When the words are put together for a change that fixes 0 failure points
    Then the words end with "the screen asks only at the located failures: a fix for a cause at an earlier decision shows in the trial, not here"
