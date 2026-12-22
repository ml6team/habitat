Feature: Control refuses profiles that name tools no session offers, or a retrieval the window cannot hold
  The gate, the job API and a person's proposal check a harness profile against what the
  agent's sessions offer, from the env runtime, and the context window of the agent's
  resolve route, before any session opens. Design note 065.

  Scenario: B065.4 The gate rejects a candidate that hides a tool no session offers, before any episode
    Given a run in which "ava" has her seed context and seed harness active
    And a harness candidate for "ava" that hides "lookup_first"
    When the harness gate is asked about it
    Then the decision is "reject" naming "lookup_first"
    And no session was opened and no episode ran

  Scenario: B065.4 The gate rejects the whole knowledge base on the local window, before any episode
    Given a run in which "ava" has her seed context and seed harness active
    And "ava"'s departments offer the retrieval "full_kb" with a policy of 866655 characters
    And a harness candidate for "ava" that chooses the retrieval "full_kb"
    When the harness gate is asked about it
    Then the decision is "reject" naming "32,768"
    And no session was opened and no episode ran

  Scenario: B065.4 The job API refuses a profile with a tool note for no offered tool
    Given a run in which "ava" has her seed context and seed harness active
    And a job API for agent "ava"
    When a job asks for train task "1" with a profile that notes the tool "renew_loan"
    Then it is refused naming "renew_loan"
    And no session was opened

  Scenario: B065.4 A person's settings that hide an unknown tool are refused before anything is recorded
    Given a run in which "ava" has her seed context and seed harness active
    When a person proposes settings for "ava" that hide "lookup_first"
    Then the proposal is refused naming "lookup_first"
    And no harness candidate is proposed

  Scenario: B065.4 A profile that names offered tools runs
    Given a run in which "ava" has her seed context and seed harness active
    And a job API for agent "ava"
    When a job asks for train task "1" with a profile that hides "cancel_pending_order"
    Then the job ran one episode

  Scenario: B065.5 A harness round sends the learner what the sessions offer and the window
    Given a run in which "ava" has her seed context and seed harness active
    When a harness round starts for "ava" on the profile "local"
    Then the learner's request holds the offers of "retail" and "airline"
    And the learner's request holds a context window of 16384 tokens
