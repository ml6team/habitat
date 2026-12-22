Feature: A sealed measurement plays its own size, and sealed evidence carries its spend
  `gate.yaml`'s optional `measure` block sets the sample and repeats of requests whose purpose
  is `measure`; gates keep the `sealed` block, and a measurement without the block plays it
  too. A measurement's seeds stay fresh: they start after the gate's. Each sealed episode's
  spend is its agent's and its customer's tokens priced with the request's profile, and each
  arm's spend is their sum, never zero for what has no price. Design note 100.

  Background:
    Given a workspace with sealed tasks "s1", "s2" and "s3" in department "desk"
    And a candidate that passes every sealed task and an incumbent that passes none

  Scenario: B100.1 A measurement plays the measure block's sample and repeats
    Given a gate policy with 2 repeats and a measure block of a sample of 2 tasks and 1 repeat
    When the grader runs a sealed measurement
    Then 2 of the sealed tasks ran 1 time per arm
    And the sessions used the seed 2 only
    And the answer says the sealed set was sampled to 2

  Scenario: B100.1 A gate plays the sealed block's, whatever the measure block says
    Given a gate policy with 2 repeats and a measure block of a sample of 2 tasks and 1 repeat
    When the grader runs the sealed evidence
    Then every sealed task ran 2 times per arm
    And the sessions used the seeds 0 and 1
    And the answer says the sealed set was not sampled

  Scenario: B100.1 Without a measure block a measurement plays the sealed block's
    Given a gate policy with 2 repeats
    When the grader runs a sealed measurement
    Then every sealed task ran 2 times per arm
    And the sessions used the seeds 2 and 3

  Scenario: B100.2 A customer simulator without a price leaves both arms without a spend
    Given a gate policy with 2 repeats
    And a price table that prices the agent's model but not the customer's on the "unpriced_customer" profile
    And every sealed episode reports the agent's and the customer's usage
    When the grader runs the sealed evidence on the "unpriced_customer" profile
    Then neither arm in the answer names a spend
    And every sealed archive keeps the customer's usage

  Scenario: B100.5 The grader prices every sealed episode's agent and customer tokens per arm
    Given a gate policy with 2 repeats
    And a price table that prices the agent's model and the customer's on the "priced" profile
    And every sealed episode reports the agent's and the customer's usage
    When the grader runs the sealed evidence on the "priced" profile
    Then each arm's spend in the answer is 0.008028 dollars
    And no sealed task id, digest or transcript appears in the answer
