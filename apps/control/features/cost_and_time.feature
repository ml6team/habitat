Feature: Every episode records its time and its token cost
  Control measures an episode's wall-clock seconds from opening the session to closing it,
  and prices the agent's tokens with the workspace's price table under the run's profile.
  `habitat spend` folds a run's archives per role. Design note 071.

  Scenario: B071.4 An episode on the stub profile carries its seconds and its cost
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    When an episode runs on the "stub" profile
    Then its completion carries its seconds
    And its completion carries a cost of 0.002299 dollars
    And its start names the profile "stub" and an episode id
    And its archive carries the same seconds and cost

  Scenario: B055.27 An episode's completion carries its turns and its agent's tool calls
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    When an episode runs on the "stub" profile
    Then its completion carries the record's agent and customer messages as turns, and its agent's calls

  Scenario: B071.4 An episode on a local profile carries its seconds and no cost
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    When an episode runs on the "local" profile
    Then its completion carries its seconds
    And its completion carries no cost

  Scenario: B071.5 A live floor episode carries its seconds and its cost
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    When a case is executed live on the "stub" profile
    Then its outcome carries its seconds and a cost of 0.002299 dollars

  Scenario: B071.8 Spend per role from a run's archives
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And two episodes ran on the "stub" profile
    When "habitat spend" runs on the run
    Then it reports "agent.ava.resolve" with 2 calls and 0.004598 dollars
    And it says the run is offline: not for the post

  Scenario: B071.10 Prices per role for a profile
    When "habitat prices" runs for the "fast" profile
    Then it lists "agent.ava.resolve" with "gemini-3.5-flash-lite" at 0.33, 0.033 and 2.75
    And it lists "person.desk_reviewer" with no price

  # Design note 093: every model an episode uses, and the simulated person, in the spend.

  Scenario: B093.1 A run without the customer's usage or attempts reports as before
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And two episodes ran on the "stub" profile
    When "habitat spend" runs on the run
    Then it reports no role but "agent.ava.resolve"
    And it says the run is offline: not for the post

  Scenario: B093.5 The customer's usage leaves the agent's cost alone
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And whose env runtime reports the customer's usage for "customer.retail"
    When an episode runs on the "stub" profile
    Then its completion carries a cost of 0.002299 dollars
    And its completion's usage is the agent's alone
    And its archive's record carries the customer's usage on "customer.retail"

  Scenario: B093.8 Spend per role covers the customer simulator beside the agent
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And whose env runtime reports the customer's usage for "customer.retail"
    And two episodes ran on the "stub" profile
    When "habitat spend" runs on the run
    Then it reports "agent.ava.resolve" with 2 calls and 0.004598 dollars
    And it reports "customer.retail" with 4 calls and 0.000352 dollars
    And it reports a total of 0.004950 dollars

  # Design note 100: a gating episode's spend, every model it used, priced.

  Scenario: B100.5 A validation episode's gating run carries the agent's and the customer's spend
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And whose env runtime reports the customer's usage for "customer.retail"
    When an episode runs on the "stub" profile
    Then its gating run carries a spend of 0.002475 dollars
    And its gating run read back from its archive carries the same spend

  Scenario: B100.2 A gating episode on a profile without prices carries no spend, never zero
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And whose env runtime reports the customer's usage for "customer.retail"
    When an episode runs on the "local" profile
    Then its gating run carries no spend

  Scenario: B093.10 Spend prices the simulated person's attempts under their own profile
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And the agent hands every case to a person
    And two episodes ran on the "stub" profile
    And the workspace prices the person's model on the stub profile
    And the simulated person's model was asked about each request on "person.desk_reviewer" with 400 input and 30 output tokens on the "stub" profile
    And a scripted attempt without usage, and an attempt by "person.former_reviewer" recorded before roles were, with 500 input and 20 output tokens
    When "habitat spend" runs on the run
    Then it reports "person.desk_reviewer" with 2 calls and 0.001914 dollars
    And it reports "person.former_reviewer" with 1 calls and no price
    And it says "profile stub: 2 episodes, 3 simulated-person calls; offline: not for the post"

  Scenario: B093.12 The scorecard shows the simulated people's token cost apart from the agent's
    Given fake services whose rollout reports usage for "agent.ava.resolve"
    And the agent hands every case to a person
    And two episodes ran on the "stub" profile
    And the workspace prices the person's model on the stub profile
    And the simulated person's model was asked about each request on "person.desk_reviewer" with 400 input and 30 output tokens on the "stub" profile
    When "habitat scorecard" runs on the run
    Then the environment shows "simulated people: 2 calls, tokens 860 (input 800, cached 0, output 60); cost $0.0019"
    And the environment's agent cost is "$0.0046"
