Feature: The rollout delivers context v2 by situation
  After triage, the rollout chooses which playbook items and exemplars an episode sees, from
  their scopes, and keeps the choice for the whole episode. Resolve receives the digest's
  rules, the items and the exemplars as inputs; the planner and the verifier run with their
  instructions; a tool guide joins its tool's description. A context without v2 sections
  gives exactly today's prompt. Design note 107 §3, ADR information-rule.

  Scenario: B107.8 A context without v2 sections gives today's resolve signature
    Given a context with instructions for "triage" and "resolve" and the lesson "Order ids start with #."
    When the resolve module is built for it
    Then its signature's fields and instructions equal today's
    And its lessons input reads "1. Order ids start with #."

  Scenario: B107.8 A profile's tool note still reaches the tool's description
    Given a profile with the tool note "Pass the order id with its #." for "get_order"
    And a context without tool guides
    When the tools are offered
    Then the description of "get_order" ends with "Note: Pass the order id with its #."

  Scenario: B107.13 Only items whose scope fits the situation are eligible, ranked by scope
    Given a playbook with a retail-wide item "p1", a retail cancel_order item "p2", a retail return item "p3" and an airline item "p4"
    And the episode is in "retail", triage chose "cancel_order", and every tool is offered
    When the items are chosen with playbook_k 3
    Then the delivered items are "p2" and "p1" in that order

  Scenario: B107.13 Within a scope, net counts then ids decide
    Given three retail-wide items "p1" counted 0 and 0, "p2" counted 3 and 1, and "p3" counted 1 and 0
    And the episode is in "retail" without triage
    When the items are chosen with playbook_k 2
    Then the delivered items are "p2" and "p3" in that order

  Scenario: B107.13 An item scoped to a hidden tool is not eligible
    Given a retail item "p1" scoped to the tool "exchange_items"
    And a profile that hides "exchange_items"
    When the items are chosen with playbook_k 3
    Then no item is delivered

  Scenario: B107.13 Nothing is delivered at k = 0
    Given a retail-wide item "p1" and a retail exemplar "e-1a2b3c4d"
    When an episode in "retail" runs with playbook_k 0 and exemplar_k 0
    Then resolve receives no playbook or examples input

  Scenario: B107.13 The choice is made once and recorded with its tokens
    Given a context with a retail-wide item and a retail exemplar
    When an episode in "retail" runs three resolve steps
    Then every step received the same playbook and examples inputs
    And the summary records the delivered item and exemplar ids
    And the summary records the playbook's and the examples' tokens

  Scenario: B107.14 Resolve receives the digest's rules, the items and the exemplars
    Given a context with a retail digest, a delivered item and a delivered exemplar
    When an episode in "retail" runs
    Then resolve receives the inputs "policy_rules", "playbook" and "examples"
    And "policy_rules" lists each rule as its id, its kind and its text

  Scenario: B107.14 The planner and the verifier run with their instructions and the verifier reads the rules
    Given a context whose planner instructions are "Plan lookups first." and whose verifier instructions are "Veto unconfirmed writes."
    And a retail digest
    When the planner and the verifier are built for it
    Then the planner's instructions are "Plan lookups first."
    And the verifier's instructions are "Veto unconfirmed writes." and it receives "policy_rules"

  Scenario: B107.14 A guide replaces the profile's note for its tool
    Given a profile with the tool note "Old note." for "get_order"
    And a context with the guide "Use it after find_user." for "get_order"
    When the tools are offered
    Then the description of "get_order" ends with "Guide: Use it after find_user."
    And it does not hold "Old note."

  Scenario: B107.8 The harness publishes the optional modules' defaults
    When the harness "habitat.dspy_react" is described
    Then it lists the modules "triage" and "resolve" with their default instructions
    And it lists the optional modules "planner" and "verifier" with theirs
