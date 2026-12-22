Feature: find_order looks a customer and their order up in one call
  Human-owned (design notes 108 and 109). The suite a candidate of the find_order composite tool
  must pass in the sandbox before the agent may call it. The broker answers from a cassette; a
  call the scenario does not script fails it. Steps: design note 108 §8.

  Scenario: Both lookups, in order, and the answer holds both
    Given the broker answers "find_user_id_by_email" with "sara_doe_496"
    And the broker answers "get_order_details" with "{\"order_id\": \"#W2611340\", \"status\": \"pending\"}"
    When the agent calls the composite tool "find_order" with {"email": "sara.doe@example.com", "order_id": "#W2611340"}
    Then the broker was asked for "find_user_id_by_email" with {"email": "sara.doe@example.com"}
    And the broker was asked for "get_order_details" with {"order_id": "#W2611340"}
    And the agent reads "user_id: sara_doe_496\norder: {\"order_id\": \"#W2611340\", \"status\": \"pending\"}"

  Scenario: A customer who is not found stops the call before the order
    Given the broker answers "find_user_id_by_email" with an error "Error: user not found"
    When the agent calls the composite tool "find_order" with {"email": "nobody@example.com", "order_id": "#W2611340"}
    Then the broker was asked for "find_user_id_by_email" with {"email": "nobody@example.com"}
    And the agent reads an error "Error: user not found"

  Scenario: An order that is not found is the call's error
    Given the broker answers "find_user_id_by_email" with "sara_doe_496"
    And the broker answers "get_order_details" with an error "Error: order not found"
    When the agent calls the composite tool "find_order" with {"email": "sara.doe@example.com", "order_id": "#W0000000"}
    Then the agent reads an error "Error: order not found"

  Scenario: The tool it offers is the one its manifest declares
    When the plugin's tools are listed
    Then it offers "find_order" only
