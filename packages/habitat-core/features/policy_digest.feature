Feature: The policy digest's coverage check
  A person writes, or edits a model's draft of, a digest of a department's policy: rules with
  ids, each citing the policy's clauses. Coverage is checked against the clauses a pure
  splitter finds in the policy text. Pure. Design note 107 §6.

  Background:
    Given the policy
      """
      # Retail policy

      You help customers of the retail store.

      ## Cancel a pending order

      - Authenticate the user first.
      - Ask the user to confirm before cancelling.

      ## Returns

      Returns are allowed within 30 days of delivery.
      """

  Scenario: B107.5 The splitter names every clause by its section
    When the policy is split into clauses
    Then the clauses are "retail-policy.1", "cancel-a-pending-order.1", "cancel-a-pending-order.2" and "returns.1"

  Scenario: B107.5 A clause neither cited nor background is reported
    Given a digest whose rules cite "cancel-a-pending-order.1" and "cancel-a-pending-order.2"
    And whose background lists "retail-policy.1"
    When its coverage is checked
    Then it fails naming the uncovered clause "returns.1"

  Scenario: B107.5 A cited clause the policy does not have is reported
    Given a complete digest with one more rule citing "refunds.1"
    When its coverage is checked
    Then it fails naming the unknown clause "refunds.1"

  Scenario: B107.5 A digest written from another version of the policy is stale
    Given a complete digest written from another policy text
    When its coverage is checked
    Then it fails saying the digest is stale

  Scenario: B107.5 A repeated rule id is reported
    Given a complete digest with two rules "R1"
    When its coverage is checked
    Then it fails naming the repeated rule "R1"

  Scenario: B107.5 A complete digest passes
    Given a complete digest
    When its coverage is checked
    Then it passes
