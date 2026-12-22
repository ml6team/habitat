Feature: The customer simulator's tokens are on the episode's record
  The env runtime asks the customer's model for every customer turn. Each answered call adds
  to the session's customer usage on the customer's role: one call, the reply's input, cached
  input and output tokens, the answered attempt's latency, and the throttled answers and the
  seconds waited before it. The record the session closes with carries it. Design note 093.

  Scenario: B093.7 A replayed customer's session records no customer usage
    Given a customer that replays a script
    When a session opens with that customer, the agent says one thing, and the session closes
    Then its record has no customer usage

  Scenario: B093.7 A model customer's calls, tokens, latencies and throttling are on the record
    Given a customer whose model answers 429 once and then reports 300 input tokens, 200 of them cached, and 20 output tokens per reply
    And a customer endpoint for "customer.shop" with a backoff of 4 attempts
    When a session opens with that customer, the agent says one thing, and the session closes
    Then its record's customer usage is on "customer.shop" with 2 calls, 600 input tokens, 400 of them cached, and 40 output tokens
    And it lists 2 latencies, 1 throttled answer and the seconds waited
    And B124.6 each latency has its call's 300 input tokens beside it

  Scenario: B122.4 A session on a pool member names the member beside the model and the role
    Given a customer whose model answers 429 once and then reports 300 input tokens, 200 of them cached, and 20 output tokens per reply
    And a customer endpoint for "customer.shop@e4b" with a backoff of 4 attempts
    When a session opens with that customer, the agent says one thing, and the session closes
    Then its record names the pool member "e4b" and its customer usage is on "customer.shop@e4b"

  Scenario: B122.4 A session on the profile's own customer route names no pool member
    Given a customer whose model answers 429 once and then reports 300 input tokens, 200 of them cached, and 20 output tokens per reply
    And a customer endpoint for "customer.shop" with a backoff of 4 attempts
    When a session opens with that customer, the agent says one thing, and the session closes
    Then its record names no pool member
