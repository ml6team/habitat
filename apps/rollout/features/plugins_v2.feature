Feature: The rollout runs version 2 plugins: state, composite tools, edit plans, reply checks
  A version 2 plugin's hooks receive and return state; composite tools reach the tools only
  through the broker, as the agent's calls; edit plans change what resolve reads in one step;
  a reply check holds a reply back once with its note. A busy or lost sandbox fails the
  episode as infrastructure. Design note 108 §2 to §6.

  Scenario: B108.5 A state over its cap is a plugin error
    Given a guard whose on_call answers a state of 20000 bytes
    When the agent calls a tool
    Then the plugin is off for the rest of the episode
    And the summary lists the plugin error naming "state"

  Scenario: B108.6 A busy sandbox pool fails the episode as infrastructure
    Given a profile naming a version 2 plugin and a sandbox that answers 503 when a session opens
    When the episode runs
    Then the summary's termination is "harness_error" with an infrastructure error
    And no plugin error is listed

  Scenario: B108.6 A session lost mid-episode fails it as infrastructure
    Given a profile naming a version 2 plugin and a sandbox session that is lost after one call
    When the episode runs
    Then the summary's termination is "harness_error" with an infrastructure error

  Scenario: B108.7 No frame holds the key canary
    Given an episode request whose model endpoints and tool key hold a fake key
    And a profile naming a version 2 composite tool
    When the episode runs
    Then no frame sent to the sandbox holds the fake key

  Scenario: B108.8 A composite tool's calls reach the tools as the agent's
    Given the composite tool "find_order" in the profile
    When the agent calls "find_order" with an email and an order id
    Then the tools received exactly "find_user_id_by_email" then "get_order_details"
    And the agent reads the composite's answer
    And the broker's audit holds two allowed entries

  Scenario: B108.8 A broker refusal is the plugin's to handle
    Given the composite tool "find_order" whose run asks for an undeclared tool
    When the agent calls "find_order"
    Then the tools received nothing
    And the audit holds the refusal naming "allow-list"

  Scenario: B108.9 A prerequisite guard remembers what the episode looked up
    Given the guard "lookup_before_write" in the profile
    When the agent proposes "cancel_pending_order" for "#W1" before looking it up
    Then the call is refused with the guard's reason
    When the agent calls "get_order_details" for "#W1" and then "cancel_pending_order" for "#W1"
    Then the cancel reaches the tools
    And the summary records the guard's state transitions

  Scenario: B108.10 Compaction changes what resolve reads, not the record
    Given a compaction plugin that clears tool results older than the last four turns
    When the agent's sixth step runs
    Then resolve reads "[cleared]" in place of the first tool result, and its call
    And the record of the session is unchanged

  Scenario: B108.11 A reply check holds a reply back once
    Given a reply check that notes a promised refund the history holds no write for
    When the agent drafts "Your refund is on its way."
    Then the reply is held back with the note
    When the agent drafts the same reply again
    Then it reaches the customer
