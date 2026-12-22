Feature: lookup_before_write refuses a write to an order the episode has not looked up
  Human-owned (design notes 108 and 109). The suite a candidate of the lookup_before_write guard
  must pass in the sandbox before it may decide a single tool call. Steps: the vocabulary of
  design note 052 with version 2's state (design note 108 §8).

  Scenario: A write before the lookup is refused
    Given the tool "cancel_pending_order" takes {"type": "object", "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}}, "required": ["order_id", "reason"]}
    And the tool "cancel_pending_order" writes
    And the state is {}
    When the agent calls it with {"order_id": "#W2611340", "reason": "no longer needed"}
    Then the call is refused

  Scenario: The lookup is remembered and goes through
    Given the tool "get_order_details" takes {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}
    And the state is {}
    When the agent calls it with {"order_id": "#W2611340"}
    Then the call goes through unchanged
    And the state is {"looked_up": ["#W2611340"]}

  Scenario: A write after the lookup goes through
    Given the tool "cancel_pending_order" takes {"type": "object", "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}}, "required": ["order_id", "reason"]}
    And the tool "cancel_pending_order" writes
    And the state is {"looked_up": ["#W2611340"]}
    When the agent calls it with {"order_id": "#W2611340", "reason": "no longer needed"}
    Then the call goes through unchanged

  Scenario: A write to another order than the one looked up is refused
    Given the tool "cancel_pending_order" takes {"type": "object", "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}}, "required": ["order_id", "reason"]}
    And the tool "cancel_pending_order" writes
    And the state is {"looked_up": ["#W2611340"]}
    When the agent calls it with {"order_id": "#W4817420", "reason": "ordered by mistake"}
    Then the call is refused

  Scenario: A read is never refused
    Given the tool "find_user_id_by_email" takes {"type": "object", "properties": {"email": {"type": "string"}}, "required": ["email"]}
    And the state is {}
    When the agent calls it with {"email": "sara.doe@example.com"}
    Then the call goes through unchanged
    And the state is {}

  Scenario: A write that names no order is not this guard's
    Given the tool "modify_user_address" takes {"type": "object", "properties": {"user_id": {"type": "string"}, "zip": {"type": "string"}}, "required": ["user_id", "zip"]}
    And the tool "modify_user_address" writes
    And the state is {}
    When the agent calls it with {"user_id": "sara_doe_496", "zip": "10001"}
    Then the call goes through unchanged
