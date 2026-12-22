Feature: The broker is the boundary
  Every call a plugin makes passes five checks, failing closed: the candidate, the allow-list,
  the arguments against a closed schema, policy predicates and budgets; each decision is an
  audit entry chained to the last. Pure. Design note 108 §3.

  Background:
    Given a composite tool that may call "find_user_id_by_email", "get_order_details" and "cancel_pending_order" with one write
    And the episode offers those tools

  Scenario: B108.3 A call from another candidate is refused
    When the broker checks a call from a plugin artefact other than the session's
    Then it is refused naming "candidate"

  Scenario: B108.3 A tool outside the allow-list is refused
    When the broker checks a call to "update_user_address"
    Then it is refused naming "allow-list"

  Scenario: B108.3 An argument the schema does not name is refused
    When the broker checks a call to "get_order_details" with an argument "admin"
    Then it is refused naming "admin"

  Scenario: B108.3 An argument of the wrong type is refused
    When the broker checks a call to "get_order_details" whose order_id is a number
    Then it is refused naming "order_id"

  Scenario: B108.3 A handoff tool is never callable
    Given a composite tool whose manifest also names "transfer_to_human_agents"
    When the broker checks a call to "transfer_to_human_agents"
    Then it is refused naming "handoff"

  Scenario: B108.3 A write needs an earlier successful read
    When the broker checks a call to "cancel_pending_order" before any read
    Then it is refused naming "read"

  Scenario: B108.3 Budgets per hook call, per episode and for writes
    When the broker checks a ninth call within one hook call
    And it checks a forty-first call in the episode
    And it checks a second write
    Then each is refused naming its budget

  Scenario: B108.3 An allowed call is recorded, and the audit chain verifies
    When the broker checks a call to "find_user_id_by_email" with its email
    Then it is allowed
    And the audit holds one entry chained to the start
