Feature: The dev panel is fixed, made of train tasks, and timed
  A dev check plays 8 to 10 fixed train episodes within a time budget, and its report shows
  pass rates, malformed calls, wall time and whether each role reuses its saved prompt; it is
  a dev check, never a result. Design note 124 §3 and §4.

  Scenario Outline: B124.3 A dev panel naming a task outside the train split is refused
    Given a dev panel whose first episode is retail task "<task>"
    When the dev panel is checked against the split lock
    Then it is refused naming "<task>"

    Examples:
      | task       |
      | validation |
      | evaluation |
      | sealed     |
      | unknown    |

  Scenario: B124.3 A dev panel with too few episodes or a bad budget is refused
    Given a dev panel of 7 episodes
    When the dev panel is parsed
    Then it is refused naming "episodes"
    Given a dev panel of 9 episodes with a budget of 0 minutes
    When the dev panel is parsed
    Then it is refused naming "budget_minutes"

  Scenario: B124.7 The dev panel is drawn from train tasks, two or three per department
    Given the reference workspace's split lock
    When the dev panel is drawn with seed 0 for 9 episodes
    Then every episode is a train task of its department
    And every department has two or three episodes
    And drawing again with seed 0 gives the same panel

  Scenario: B124.8 The report shows each arm's passes, malformed calls, time and prompt reuse
    Given a dev run of 2 arms of 9 episodes each
    And in arm "qwen4b-none" the resolve role's later calls cost a tenth of its first per input token
    And in arm "e2b-none" the resolve role's later calls cost as much as its first per input token
    And arm "e2b-none" has 3 rejected calls and 1 empty step
    When the dev report is built
    Then it says "dev check, not a result"
    And arm "qwen4b-none" shows its passes, wall time per episode and no prompt re-read
    And arm "e2b-none" shows 4 malformed calls and flags "resolve" as re-reading its prompt

  Scenario: B124.9 The verdict is within or over the budget
    Given a dev run of 2 arms of 9 episodes each that took 9 minutes in all
    When the dev report is built against a budget of 10 minutes
    Then the verdict is within the budget
    Given a dev run of 2 arms of 9 episodes each that took 12 minutes in all
    When the dev report is built against a budget of 10 minutes
    Then the verdict is over the budget by 2 minutes

  Scenario: B124.11 The reference workspace's dev panel loads
    Given the reference workspace
    Then its dev panel loads and holds only train tasks
