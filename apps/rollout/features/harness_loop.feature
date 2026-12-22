Feature: The harness loop stays inside its session and its budget
  The agent alternates between tool calls and replies. The loop refuses tools the
  session did not list, stops repeated calls and runaway episodes, and reports what it
  spent per role. Design note 015.

  Scenario: B015.1 A tool the session did not list is never sent
    Given a session whose tools are "find_order" and "cancel_order"
    And a model that proposes "delete_everything" and then replies "Done."
    When the episode runs
    Then no call reached the tools
    And the model saw an error observation naming "delete_everything"

  Scenario: B015.2 The same call three times in a row ends the episode
    Given a session whose tools are "find_order" and "cancel_order"
    And a model that proposes "find_order" with order "W1" every step
    When the episode runs
    Then the episode ended with "loop_guard"
    And "find_order" reached the tools once

  Scenario: B015.3 The step budget ends a runaway episode
    Given a session whose tools are "find_order" and "cancel_order"
    And a step budget of 4
    And a model that proposes "find_order" with a new order every step
    When the episode runs
    Then the episode ended with "max_steps"
    And 4 calls reached the tools

  Scenario: B015.4 Tool calls and a reply in one step: only the calls run
    Given a session whose tools are "find_order" and "cancel_order"
    And a model that proposes "find_order" with order "W1" and the reply "All done" together
    When the episode runs
    Then "find_order" reached the tools once
    And the customer never heard "All done"

  Scenario: B015.5 A governed endpoint calls the role, not a provider model
    Given a governed endpoint for the role "agent.ava.resolve"
    When its language model is built
    Then the model name is "openai/agent.ava.resolve"
    And it is called through LiteLLM, as the customer simulator is

  Scenario: B015.6 A reply waits for the customer's answer before the next step
    Given a session whose tools are "find_order" and "cancel_order"
    And a customer who answers "My order is W1" and then stops
    And a model that replies "Which order?" and then calls "find_order" with order "W1"
    When the episode runs
    Then the model's second step saw "My order is W1"

  Scenario: B015.7 B015.8 The episode stops when the session ends and reports usage
    Given a session whose tools are "find_order" and "cancel_order"
    And a customer who stops after the first reply
    And a model that replies "Goodbye"
    When the episode runs
    Then the episode has no termination of its own
    And the summary reports 1 step and usage for "agent.ava.resolve"

  Scenario: B124.6 Unknown tool names and empty steps are on the summary as malformed calls
    Given a session whose tools are "find_order" and "cancel_order"
    And a model that proposes "delete_everything", then nothing, then replies "Done."
    When the episode runs
    Then the summary records 1 rejected call and 1 empty step

  Scenario: B124.6 A clean episode carries neither counter
    Given a session whose tools are "find_order" and "cancel_order"
    And a model that proposes "find_order" and then replies "Done."
    When the episode runs
    Then the summary carries no rejected call and no empty step

  Scenario: B124.6 A timed call's input tokens join the role's prompts beside its latency
    Given a role that already made one timed call of 8000 input tokens
    When a second call of 8300 input tokens is folded in with its timing
    Then the role's prompts are 8000 and 8300, beside two latencies

  Scenario: B124.20 A route's thinking budget reaches the model in the request body
    Given a model server and an endpoint whose parameters carry a thinking budget of 512
    When the language model is called once
    Then the request body asked for "thinking_token_budget" 512

  Scenario: B130.6 A step the model refuses for its context window ends the episode
    Given a session whose tools are "find_order" and "cancel_order"
    And a model whose prompt has outgrown its context window
    When the episode runs
    Then the episode ended with "context_window"
    And no call reached the tools

  Scenario: B130.6 Resolve reads a refused over-long prompt as an overflow, not an error
    Given a model server that refuses every prompt as longer than its context window
    When resolve takes one step on it
    Then the step's proposal is an overflow with no reply and no call
