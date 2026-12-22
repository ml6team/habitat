Feature: An episode runs across the apps and is recorded once
  The control plane plans the episode, refuses what must not run before any session
  opens, and records the grader's verdict in the run's hash-chained log next to the
  trajectory archive. Design note 016.

  Scenario: B016.1 An agent without the department's badge is refused before a session opens
    When agent "ben" is asked to run retail task "1"
    Then the episode is refused naming the badge
    And no service was called

  Scenario: B016.2 A sealed task is refused before a session opens
    When a sealed retail task is asked for
    Then the episode is refused saying sealed tasks run only through the gate
    And no service was called

  Scenario: B016.3 A tamper alarm is recorded as tamper and never as passed
    Given the grader raises a tamper alarm
    When agent "ava" runs retail task "1"
    Then the log records the outcome "tamper"
    And the episode is completed as not passed

  Scenario: B016.4 Direct transport cannot reach a Vertex AI backend
    Given a profile that routes agent roles to a Vertex AI backend
    When an endpoint is resolved for "agent.ava.resolve" without the gateway
    Then it is refused as reachable only through the gateway

  Scenario: B016.5 A governed endpoint names the role and carries its key
    When an endpoint is resolved for "agent.ava.resolve" through the gateway
    Then the model is "openai/agent.ava.resolve" with that role's key
    And it is marked governed

  Scenario: B016.6 A finished episode appends its events and one archive
    When agent "ava" runs retail task "1"
    Then the log holds RunStarted, the context and harness seeds' registrations and promotions, TaskQueued, EpisodeStarted, EpisodeGraded and EpisodeCompleted
    And the log's chain checks
    And the archive is named by the digest of its content

  Scenario: B016.7 Replay serves the episodes and their archives, and refuses a forged one
    Given agent "ava" has run retail task "1"
    When the run is replayed
    Then the episode list holds that episode
    And its archive is served
    When the archive's content is edited on disk
    Then fetching it is refused

  Scenario: B016.9 Without running services the episode does not start
    When the services are required and none are running
    Then it says to run "habitat up"
    And the run's log was not created

  Scenario: B016.10 A person in the agent's seat is graded and recorded as the agent "human"
    Given a person who lists the tools, calls "get_order_details", then says goodbye
    When they play the agent on retail task "1"
    Then their tool call reached the department's tools
    And the log records the agent "human" as ungoverned

  Scenario: B016.10 A person in the customer's seat talks to the workspace agent
    Given a person who says "Hello, I need to cancel an order" and then stops
    When they play the customer on retail task "1" with agent "ava"
    Then the customer's words reached the session
    And the log records the agent "ava"

  Scenario: B016.11 Through the gateway, the agent's tools go through the gateway with its own key
    Given the gateway is configured with keys for the run
    When agent "ava" runs retail task "1"
    Then the rollout was sent the gateway's MCP endpoint, the key "tools.agent.ava" and the prefix "retail_"
    And every model endpoint it was sent is governed

  Scenario: B016.10 A person in the customer's seat is not left waiting for an agent that stopped
    Given a person who says "Hello" and then waits
    When they play the customer on retail task "1" with an agent that stops after one step
    Then the seat returns without the session having ended
