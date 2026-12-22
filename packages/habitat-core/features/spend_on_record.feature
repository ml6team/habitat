Feature: Spend on record for every model a run uses
  Sealed evidence carries each episode's spend: the agent's and the customer simulator's tokens,
  priced under the request's profile, and each arm's sum. A spend that cannot be priced is
  none, never zero, and evidence recorded before keeps its digest. Learners and the
  environment search report their models' usage per role on their results, omitted when they
  report none. Design note 100.

  Background:
    Given the reference workspace with its price table

  Scenario: B100.2 Gate decisions recorded before this note keep their hash
    Given the sample run's gate decisions, recorded before note 100
    When they are loaded and their hashes recomputed
    Then every hash is unchanged
    And no arm summary in them holds a spend

  Scenario: B100.2 An unpriced role leaves an episode and its arm without a spend, never zero
    Given two sealed episodes per arm on retail, each with the agent's and the customer's usage
    And one more candidate episode on telecom, whose customer simulator the "fast" profile routes to a model with no price
    When their spend is priced on the "fast" profile and the arms are summarised
    Then the telecom episode's spend is none
    And the candidate arm's spend is none
    And the incumbent arm's spend is 0.00495 dollars

  Scenario: B100.2 Usage that holds nothing has no price, never zero
    When an episode that used no model is priced on the "fast" profile
    Then its spend is none

  Scenario: B100.5 An arm's spend is every episode's agent and customer tokens, priced
    Given two sealed episodes per arm on retail, each with the agent's and the customer's usage
    When their spend is priced on the "fast" profile and the arms are summarised
    Then every episode's spend is 0.002475 dollars
    And each arm's spend is 0.00495 dollars
    And the pooled evidence names each arm's spend and no task id

  Scenario: B100.2 A learner's result that reports no usage dumps as before
    Given a context round's result without usage and one with the reflection model's usage
    When both are dumped
    Then the first holds no usage and the second holds it under "reflect.gepa"
