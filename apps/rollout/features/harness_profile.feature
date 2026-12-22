Feature: The harness runs the profile it is given
  A harness profile sets where the context's instructions sit, the loop's limits, a closed
  catalogue of middlewares, tool notes, hidden tools and the verifier sub-agent. Every
  setting only narrows what the session offers, and the default profile is the harness's
  behaviour before Phase 5. Design note 041.

  Scenario: B041.1 A hidden tool is not offered and never reaches the tools
    Given a session whose tools are "find_order" and "cancel_order"
    And a profile that hides "cancel_order"
    And a model that proposes "cancel_order" with order "W1" and then replies "Done."
    When the episode runs
    Then "cancel_order" is not among the offered tools
    And no call reached the tools
    And the model saw an error observation naming "cancel_order"

  Scenario: B041.2 The profile's step limit ends a runaway episode
    Given a session whose tools are "find_order" and "cancel_order"
    And a profile with a step limit of 3 and every middleware on
    And a model that proposes "find_order" with a new order every step
    When the episode runs
    Then the episode ended with "max_steps"
    And 3 calls reached the tools

  Scenario: B041.3 A copied schema is never turned into a value
    Given a session whose tool "find_member" takes a string "query"
    And a profile with the middleware "argument_repair"
    And a model that proposes "find_member" with the query '{"title": "Query", "type": "string"}' and then replies "Sorry."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{}'

  Scenario: B041.4 A profile for another agent is refused
    Given an agent "ava" on the harness "habitat.dspy_react"
    And a profile of "ben"
    When the episode is requested
    Then it is refused naming "belongs to 'ben'"

  Scenario: B041.4 A profile for another harness is refused
    Given an agent "ava" on the harness "habitat.dspy_react"
    And a profile of "ava" for the harness "langgraph.react"
    When the episode is requested
    Then it is refused naming "langgraph.react"

  Scenario: B041.5 A write the verifier vetoes never reaches the tools
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the verifier
    And a verifier that vetoes every write because "the customer did not confirm"
    And a model that calls "find_order", then "cancel_order", then replies "Done."
    When the episode runs
    Then "find_order" reached the tools once
    And the model saw a note naming "the customer did not confirm"
    And the verifier reviewed "cancel_order" only
    And the summary counts 1 intervention by "verifier"
    And the summary records a veto of "cancel_order" for "the customer did not confirm"

  # Amended 9 Oct 2026 (note 065): an answer the verifier cannot parse vetoes the write; it
  # approved it before.
  Scenario: B065.6 A verifier answer that cannot be parsed vetoes the write
    Given a verifier model that answers with text that is not its fields
    When it reviews the write "cancel_order"
    Then the write is vetoed as unreadable

  Scenario: B065.6 A write whose review cannot be read never reaches the tools, and the summary says why
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the verifier
    And a verifier whose answers cannot be read
    And a model that calls "find_order", then "cancel_order", then replies "Done."
    When the episode runs
    Then "find_order" reached the tools once
    And the model saw a note naming "could not be read"
    And the summary counts 1 intervention by "verifier"
    And the summary records a veto of "cancel_order" whose answer could not be read

  Scenario: B041.7 A value wrapped in its schema reaches the tool unwrapped
    Given a session whose tool "find_member" takes a string "query"
    And a profile with the middleware "argument_repair"
    And a model that proposes "find_member" with the query '{"type": "string", "value": "ada@example.org"}' and then replies "Found you."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{"query": "ada@example.org"}'
    And the summary counts 1 intervention by "argument_repair"

  Scenario: B041.7 Without argument repair the wrapped value is sent as proposed
    Given a session whose tool "find_member" takes a string "query"
    And a model that proposes "find_member" with the query '{"type": "string", "value": "ada@example.org"}' and then replies "Found you."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{"query": {"type": "string", "value": "ada@example.org"}}'

  Scenario: B041.3 A value garbled into its schema's type is never recovered for an integer
    Given a session whose tool "find_member" takes an integer "query"
    And a profile with the middleware "argument_repair"
    And a model that proposes "find_member" with the query '{"type": "string\": \"M1005"}' and then replies "Sorry."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{}'

  Scenario: B041.7 A value garbled into its schema's type reaches a string argument recovered
    Given a session whose tool "find_member" takes a string "query"
    And a profile with the middleware "argument_repair"
    And a model that proposes "find_member" with the query '{"type": "string\": \"M1005"}' and then replies "Found you."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{"query": "M1005"}'
    And the summary counts 1 intervention by "argument_repair"

  Scenario: B041.17 Replies before any tool call are held back at most three times, naming the lookup tools
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the middleware "lookup_first"
    And a customer who answers "Thanks" twice and then stops
    And a model that replies "How can I help you today?" every step
    When the episode runs
    Then the model saw the note to look things up first 3 times
    And the note names "find_order" and not "cancel_order"
    And the customer heard "How can I help you today?" 3 times
    And the summary counts 3 interventions by "lookup_first"

  Scenario: B041.17 After a tool call lookup_first never holds a reply back
    Given a session whose tool "find_member" takes a string "query"
    And a profile with the middleware "lookup_first"
    And a model that proposes "find_member" with the query '"ada@example.org"' and then replies "Found you."
    When the episode runs
    Then the customer heard "Found you."
    And the summary counts no intervention

  Scenario: B041.18 A plan that names no offered tool changes nothing
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the planner and the middleware "follow_plan"
    And a planner that plans "teleport"
    And a model that replies "Done." every step
    When the episode runs
    Then the model saw no plan
    And the customer heard "Done."
    And the summary counts no intervention

  Scenario: B041.18 The planner's plan reaches the agent as a note, unknown tools dropped
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the planner
    And a planner that plans "find_order, teleport, cancel_order"
    And a model that replies "Done." every step
    When the episode runs
    Then the model saw the plan "Your plan: 1. find_order 2. cancel_order"
    And the customer heard "Done."
    And the summary counts 1 intervention by "planner"

  Scenario: B041.19 Without a plan follow_plan changes nothing
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the middleware "follow_plan"
    And a model that replies "Done." every step
    When the episode runs
    Then the customer heard "Done."
    And the summary counts no intervention

  Scenario: B041.19 A reply waits for the next planned tool, once per planned step
    Given a session whose tools are "find_order" and the write "cancel_order"
    And a profile with the planner and the middleware "follow_plan"
    And a planner that plans "find_order, cancel_order"
    And a model that replies, calls "find_order", then replies "Done." every step
    When the episode runs
    Then the model saw notes naming the planned tools "find_order" then "cancel_order"
    And the customer heard "Done."
    And the summary counts 2 interventions by "follow_plan" and 1 by "planner"

  Scenario: B041.8 After a tool error the first reply is held back once
    Given a session whose tool "find_member" fails
    And a profile with the middleware "retry_before_reply"
    And a model that calls "find_member" and then replies "Sorry, I cannot find you." every step
    When the episode runs
    Then the model saw the reminder to retry once
    And the customer heard "Sorry, I cannot find you."
    And the summary counts 1 intervention by "retry_before_reply"

  Scenario: B041.9 The first closing reply is held back once for the checklist
    Given a session whose tools are "find_order" and "cancel_order"
    And a profile with the middleware "end_checklist"
    And a customer who answers "Thanks" twice and then stops
    And a model that replies "Is there anything else I can help with?" every step
    When the episode runs
    Then the model saw the checklist once
    And the customer heard "Is there anything else I can help with?" 3 times

  Scenario: B041.10 Without the loop guard a repeated call runs until the step limit
    Given a session whose tools are "find_order" and "cancel_order"
    And a profile with a step limit of 5 and no middleware
    And a model that proposes "find_order" with order "W1" every step
    When the episode runs
    Then the episode ended with "max_steps"
    And 5 calls reached the tools

  Scenario Outline: B041.11 The profile places the context's instructions in the prompt
    Given the resolve instructions "Quote the order id with its #."
    When the resolve prompt is formatted with the instructions at "<placement>"
    Then the instructions are in the system message: <system>
    And the instructions follow the conversation and the tools in the last user message: <last>

    Examples:
      | placement | system | last |
      | system    | yes    | no   |
      | last_turn | no     | yes  |
      | both      | yes    | yes  |

  Scenario: B041.11 Triage keeps the prompt the trainer trains on, wherever resolve's instructions sit
    Given the triage instructions "Name the need in three words."
    When the triage prompt is built for a profile with the instructions at "last_turn"
    Then it is the trained triage prompt for those instructions

  Scenario: B041.12 A tool note is appended to an offered tool's description only
    Given a session whose tools are "find_order" and "cancel_order"
    And a profile with the note "Pass the id with its #." for "find_order" and a note for "refund_all"
    When the tools are offered
    Then the description of "find_order" ends with "Pass the id with its #."
    And the description of "cancel_order" is unchanged
    And "refund_all" is not among the offered tools

  Scenario: B041.13 Without a profile and with the default profile the harness is today's
    Given a session whose tools are "find_order" and "cancel_order"
    When the default profile and no profile are compared
    Then the resolve prompts are identical to the harness's own
    And the offered tools are the session's agent-side tools, unchanged
    And the loop settings are a step budget of 40 and a guard of 3 repeats
    And a scripted episode makes the same calls and the same summary under both

  Scenario: B041.14 The harness publishes its default profile as the seed
    When the harness "habitat.dspy_react" is described
    Then it serves the default profile beside the modules
