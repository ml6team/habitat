Feature: The layer comparison's rules
  A comparison is registered before any episode; candidates play held-out blocks in their
  recorded order against the baseline condition; a candidate graduates on its discordant
  pairs at a threshold calibrated in simulation, stops for futility, or ends at the cap; claims
  need exact paired tests with Holm, or an intersection-union test for "as good, cheaper",
  and carry their drift tolerance. Pure functions on outcomes built in the test. Design note
  105.

  Scenario: B105.1 Layer and evaluation budgets beyond the run's cap are refused
    Given a comparison spec with a cap of 80 euros, layers of 6, 6 and 8 euros, evaluation 46 euros and a reserve of 20 euros
    When it is loaded
    Then it is refused naming "budget"

  Scenario: B105.1 A family naming a layer the run does not optimise is refused
    Given a comparison spec over the layers model and prompt whose primary layer is "harness"
    When it is loaded
    Then it is refused naming "primary"

  Scenario: B105.1 A held-out source that is a selection split is refused
    Given a comparison spec whose held-out source is the split "validation"
    When it is loaded
    Then it is refused naming "evaluation"

  Scenario: B105.3 A threshold calibrated for another design is refused
    Given a calibration for blocks of 10, a cap of 200, a futility bound of 0.1 and 2 candidates
    When a run with blocks of 10, a cap of 150, a futility bound of 0.1 and 2 candidates registers
    Then it is refused naming "cap"

  Scenario: B105.6 Blocks are taken in the recorded order
    Given a draw of 3 blocks recorded in the order b2, b0, b1
    And blocks b2 and b0 already played
    When the next block is chosen
    Then it is b1

  Scenario: B105.7 A candidate graduates when its posterior passes the threshold
    Given a threshold of 0.99
    And a candidate that won 20 discordant pairs and lost 2
    When the block's rule is applied
    Then the candidate graduates, with P(better) above 0.99 recorded

  Scenario: B105.7 A candidate with no edge stops for futility
    Given a threshold of 0.99, a cap of 200 tasks and a futility bound of 0.1
    And a candidate that played 100 tasks, winning 10 discordant pairs and losing 14
    When the block's rule is applied with seed 5
    Then the candidate stops for futility, with the predictive probability below 0.1 recorded

  Scenario: B105.7 A candidate at the cap ends inconclusive
    Given a threshold of 0.99, a cap of 200 tasks and a futility bound of 0.1
    And a candidate that played 200 tasks, winning 30 discordant pairs and losing 22
    When the block's rule is applied with seed 5
    Then the candidate ends inconclusive

  Scenario: B105.8 The calibrated threshold holds false graduation at 2.5%
    Given the design with blocks of 10, a cap of 200, a futility bound of 0.1 and a discordance of 0.28
    When the threshold is calibrated on 2000 null worlds with seed 1
    And the design is simulated with it on 2000 fresh null worlds with seed 2
    Then false graduation is at most 2.5% plus its simulation error
    And with the conventional 0.975 false graduation exceeds 2.5%

  Scenario: B105.9 The exact McNemar test is the binomial tail
    Given 12 discordant pairs won and 3 lost
    When the one-sided exact McNemar test is computed
    Then its p-value is P(X >= 12) for X ~ Binomial(15, 0.5)

  Scenario: B105.9 Holm's adjustment over the family
    Given raw p-values 0.01 for model, 0.04 for prompt and 0.03 for harness
    When Holm's adjustment is applied at 0.05
    Then the adjusted p-values are 0.03 for model, 0.06 for prompt and 0.06 for harness
    And only the model layer's claim stands

  Scenario: B105.10 As good and cheaper needs both parts
    Given a candidate that does not graduate, with 150 paired tasks, success 0.62 against 0.64, and cost 20% lower on every task
    When "as good, cheaper" is tested with a margin of 10 points at 0.05
    Then it is claimed

  Scenario: B105.10 As good but not cheaper is no claim
    Given a candidate that does not graduate, with 150 paired tasks, success 0.62 against 0.64, and cost equal on every task
    When "as good, cheaper" is tested with a margin of 10 points at 0.05
    Then it is not claimed, naming the cost part

  Scenario: B105.11 A claim reports the drift it survives
    Given a claim whose gain has a one-sided 95% lower bound of 2 points
    When its drift tolerance is computed
    Then it is 2 points, and the claim is marked "confirm concurrently"
