Feature: A throttled customer model backs off
  The env runtime asks the customer's model for the customer's turn; a throttled answer
  (HTTP 429) is retried with the backoff the customer's endpoint carries, so a busy model
  does not end the conversation. Design note 069.

  Scenario: B069.13 The customer's turn survives throttling
    Given a customer whose model answers 429 twice and then speaks
    And a customer endpoint with a backoff of 4 attempts
    When a session opens with that customer
    Then the customer's first words are in the transcript
    And the customer's model was asked 3 times

  Scenario: B069.8 Throttling past the attempts ends the session as unavailable, not as the customer's error
    Given a customer whose model answers 429 every time
    And a customer endpoint with a backoff of 2 attempts
    When a session opens with that customer
    Then the session ended with "counterpart_unavailable"
    And the customer's model was asked 2 times

  Scenario: B069.13 A customer model that cannot be reached is asked again
    Given a customer whose model cannot be reached twice and then speaks
    And a customer endpoint with a backoff of 4 attempts
    When a session opens with that customer
    Then the customer's first words are in the transcript
    And the customer's model was asked 3 times

  Scenario: B069.13 Other errors are not retried
    Given a customer whose model fails with an error that is not throttling
    And a customer endpoint with a backoff of 4 attempts
    When a session opens with that customer
    Then the session ended with "counterpart_error"
    And the customer's model was asked 1 times

  Scenario: B130.9 A customer model the gateway reports unavailable is asked again
    Given a customer whose model answers 503 twice and then speaks
    And a customer endpoint with a backoff of 4 attempts
    When a session opens with that customer
    Then the customer's first words are in the transcript
    And the customer's model was asked 3 times

  Scenario: B130.9 A customer model unavailable past the attempts ends the session as unavailable
    Given a customer whose model answers 503 every time
    And a customer endpoint with a backoff of 2 attempts
    When a session opens with that customer
    Then the session ended with "counterpart_unavailable"
    And the customer's model was asked 2 times
