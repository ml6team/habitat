Feature: One meter from the gateway's usage records
  The meter folds the usage stream's records into totals per account, work unit and role,
  with uncached input, cached input and output tokens kept apart and priced at the price of
  the model each record names. Its reading counts what may still be arriving, so it never
  reads low, and it checks every finished episode's records against the episode's archive.
  Admission compares the reading with the cap. Pure functions on records built in the test.
  Design note 103.

  Scenario: B103.1 A call without a meter tag belongs to no account
    Given a usage record with no meter tag and 1,000 input tokens
    And a usage record tagged "run-a/panel/ep1" with 2,000 input tokens
    When the records are folded
    Then account "run-a" holds 2,000 input tokens
    And the unattributed calls are 1, with 1,000 input tokens

  Scenario Outline: B103.1 A malformed meter tag is unattributed
    Given a usage record tagged "<tag>" with 1,000 input tokens
    When the records are folded
    Then no account holds it and it is unattributed

    Examples:
      | tag                     |
      | run-a/panel             |
      | run-a/panel/ep1/extra   |
      | run a/panel/ep1         |
      | /panel/ep1              |
      | run-a/panel/ep1;drop    |

  Scenario: B103.6 An episode whose records stay short of its archive makes the reading incomplete
    Given episode "ep1" of account "run-a" finished 20 seconds ago with 6 successful calls in its archive
    And the usage stream holds 4 successful calls for "run-a/panel/ep1"
    When the meter is read with a settle time of 15 seconds
    Then the reading counts the archive's usage for "ep1"
    And the reading is incomplete, naming "ep1"
    And admission of any further work refuses with "meter_incomplete"

  Scenario: B103.6 Within the settle time, a short episode is not yet incomplete
    Given episode "ep1" of account "run-a" finished 5 seconds ago with 6 successful calls in its archive
    And the usage stream holds 4 successful calls for "run-a/panel/ep1"
    When the meter is read with a settle time of 15 seconds
    Then the reading counts the archive's usage for "ep1"
    And the reading is complete

  Scenario: B103.7 Token classes are kept apart and priced per class at the answering model's price
    Given a price table with model "m-lite" at $0.10 input, $0.01 cached input and $0.40 output per million tokens
    And a usage record tagged "run-a/panel/ep1" on model "m-lite" with 1,000,000 input tokens of which 800,000 cached, and 100,000 output tokens
    When the records are folded
    Then account "run-a" holds 200,000 uncached input, 800,000 cached input and 100,000 output tokens
    And its spend is $0.068

  Scenario: B103.7 A model option's calls are priced at the option's model
    Given a price table with models "m-lite" and "m-flash" at different prices
    And a usage record of role "agent.ava.resolve" on model "m-flash"
    When the records are folded
    Then the record is priced at "m-flash"'s price

  Scenario: B103.7 A model without a price gives unpriced tokens and no dollars
    Given a price table without model "local-gemma"
    And a usage record tagged "run-a/panel/ep1" on model "local-gemma" with 5,000 input tokens
    When the records are folded
    Then account "run-a" holds 5,000 unpriced tokens
    And its spend in dollars is none, not zero

  Scenario: B103.7 The same records fold to the same totals in any order and when read twice
    Given 200 usage records over 3 accounts, drawn with seed 5
    When they are folded in their order, in reverse, and twice over the same lines
    Then the three folds are equal

  Scenario: B103.10 Running work counts at least its estimate
    Given account "run-a" has an admitted episode "ep2" still running, estimated at $0.08
    And the usage stream holds $0.02 for "run-a/panel/ep2"
    When the meter is read
    Then the reading counts $0.08 for "ep2"

  Scenario: B103.10 A covered episode counts its records, once
    Given episode "ep1" of account "run-a" finished with 6 successful calls and $0.07 in its archive
    And the usage stream holds 6 successful calls and $0.072 for "run-a/panel/ep1"
    When the meter is read
    Then the reading counts $0.072 for "ep1"
    And no call of "ep1" counts twice

  Scenario: B103.10 A failed episode counts its estimate until the settle time has passed, then its records
    Given account "run-a" has a failed episode "ep3" that ended 5 seconds ago, estimated at $0.08
    And the usage stream holds $0.03 for "run-a/panel/ep3"
    When the meter is read with a settle time of 15 seconds
    Then the reading counts $0.08 for "ep3"
    When 15 more seconds pass and the meter is read again
    Then the reading counts $0.03 for "ep3"

  Scenario: B103.12 An experiment admits its next run on metered spend, remaining caps and its reserve
    Given an experiment capped at €80 with a reserve of 5%
    And its first run metered €9.40, finished
    And its second run metered €3.10 of its €10 cap, interrupted
    When the second run would resume
    Then admission counts €9.40 + €3.10 spent, €6.90 remaining for the second run and €4 reserved
    And it is admitted

  Scenario: B103.12 An experiment refuses a run its cap cannot hold
    Given an experiment capped at €30 with a reserve of 5%
    And its runs metered €19.20
    When a run capped at €10 would start
    Then it is refused: €19.20 spent, €10 for the run and €1.50 reserved exceed €30

  Scenario: B103.12 Admission checks every budget above the work
    Given a run capped at €10 that has spent €4, in an experiment capped at €20 that has spent €19.97
    When work estimated at €0.05 is admitted with no headroom and no reserve
    Then it is refused for the experiment's budget, not the run's

  Scenario: B103.15 A baseline condition's account belongs to no experiment
    Given usage records on account "baseline-retail-v1" worth $33 and on account "exp-a-s0" worth $4.40
    And an experiment whose runs are "exp-a-s0"
    When the experiment's spend is folded
    Then it is $4.40
