Feature: A spent gateway budget stops the agent's calls at once
  agentgateway answers a key past its budget with 429 and a body naming the budget. The
  rollout never retries that answer, as it retries throttling: the episode ends at once and
  its summary names the spent budget, which control neither grades nor retries. The model is
  a stand-in that answers as scripted, and waits are recorded, not slept. Design note 103.

  Scenario: B103.5 A budget refusal is not retried
    Given a model call that the gateway answers 429 with the budget marker
    And a backoff of 5 attempts
    When the call is made
    Then it was made once
    And it fails with a gateway budget error naming the role

  Scenario: B103.5 An episode whose agent meets a spent budget ends without a grade
    Given an agent whose second model call the gateway answers 429 with the budget marker
    When the episode runs
    Then the summary's error names the spent gateway budget and the role
    And the summary is not transient

  Scenario: B103.5 A 429 without the budget marker is still throttling
    Given a model call that the gateway answers 429 without the budget marker twice, then answers
    And a backoff of 5 attempts
    When the call is made
    Then it was made 3 times with backoff waits between them
    And it answers
