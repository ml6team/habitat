Feature: A throttled model call backs off, and every call's time is recorded
  The rollout makes its modules' model calls itself and retries a throttled one (HTTP 429)
  with the backoff its endpoint carries; the libraries underneath retry nothing. Per role it
  records calls, throttled answers, the seconds it waited and each call's latency. Design
  notes 069 and 071.

  Background:
    Given a model server on this machine

  Scenario: B069.7 A call throttled twice succeeds on its third attempt
    Given the server answers 429 twice and then answers
    And a resolve endpoint with a backoff of 4 attempts
    When resolve takes one step
    Then the step proposes the server's answer
    And the server received 3 requests
    And the resolve role records 1 call, 2 throttled answers and the seconds it waited

  Scenario: B069.7 A call whose connection fails is tried again
    Given the server drops the connection twice and then answers
    And a resolve endpoint with a backoff of 4 attempts
    When resolve takes one step
    Then the step proposes the server's answer
    And the server received 3 requests
    And the resolve role records 1 call, no throttled answer and the seconds it waited

  Scenario: B069.8 A call throttled on every attempt fails as a transient error
    Given the server answers 429 every time
    And a resolve endpoint with a backoff of 3 attempts
    When resolve takes one step
    Then the step fails as throttled
    And the server received 3 requests

  Scenario: B069.7 A backoff of one attempt makes the call once
    Given the server answers 429 every time
    And a resolve endpoint with a backoff of 1 attempts
    When resolve takes one step
    Then the step fails as throttled
    And the server received 1 request

  Scenario: B069.8 An episode whose calls stay throttled ends as a transient failure
    Given the server answers 429 every time
    And a resolve endpoint with a backoff of 2 attempts
    When an episode runs on it
    Then the summary ends with "harness_error" and names the throttling

  Scenario: B071.7 Each call's latency is recorded per role, in order
    Given the server answers after 30, 10 and 20 milliseconds
    And a resolve endpoint without a backoff
    When resolve takes 3 steps
    Then the resolve role records 3 latencies, in order, of at least 30, 10 and 20 milliseconds

  Scenario: B130.9 A call the gateway reports unavailable is tried again
    Given the server answers 503 twice and then answers
    And a resolve endpoint with a backoff of 4 attempts
    When resolve takes one step
    Then the step proposes the server's answer
    And the server received 3 requests

  Scenario: B130.9 A model error caused by the gateway's 503 counts as unreachable
    Given a model error whose cause is the gateway's 503 "upstream call failed: connection closed before message completed"
    Then the call counts as unreachable, not throttled
