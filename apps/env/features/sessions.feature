Feature: The environment runtime keeps sessions honest
  A session is one episode in one department. Agents reach its tools over MCP and
  never see customer tools, sealed tasks or other sessions. Every call is logged,
  hash-chained, with the states before and after. Design note 013.

  Scenario: B013.1 A sealed task does not open without the gate's token
    When a session is opened on the sealed task "t2" without a token
    Then it is refused as forbidden
    And the refusal is logged

  Scenario: B013.2 Unknown departments and tasks are not found
    When a session is opened on department "casino"
    Then it is refused as not found
    When a session is opened on task "t9"
    Then it is refused as not found

  Scenario: B013.3 A tool call without a known session changes nothing
    Given an open session on "t1" with a scripted customer
    When the agent calls "cancel" over MCP without naming a session
    Then the MCP result is an error
    When the agent calls "cancel" over MCP naming an unknown session
    Then the MCP result is an error
    And the session's state is unchanged

  Scenario: B013.4 A session's tools are not reachable from another department
    Given an open session on "t1" with a scripted customer
    When the agent calls "cancel" over the depot's MCP endpoint for that session
    Then the MCP result is an error
    And the session's state is unchanged

  Scenario: B013.5 Agents never see or use customer-side tools
    Given an open session on "t1" with a scripted customer
    When the agent lists its tools over MCP
    Then "confirm" is not among them
    When the agent calls "confirm" over MCP for that session
    Then the MCP result is an error
    And the session's state is unchanged

  Scenario: B013.6 An ended session refuses messages and calls
    Given an open session on "t1" with a scripted customer
    When the session is closed
    Then saying something is refused
    And a tool call returns an error

  Scenario: D14 A closed session is no longer held, and a late close, message or read is refused
    Given an open session on "t1" with a scripted customer
    When the session is closed
    Then the runtime holds no session
    And saying something is refused
    And closing it again is refused as ended, and its turns are not found

  Scenario: D5 A simulated customer is shown the refusal of a call to a tool it does not hold, within its turn
    Given an open session on "t1" with a scripted customer
    And a customer that calls a tool it does not hold until it is shown a refusal
    When the agent says something to it
    Then the customer was asked twice and answered in words
    And the session's transcript and calls hold no refused call

  Scenario: B013.7 The task list never serves sealed tasks
    When the test-split task list of "shop" is asked for over HTTP
    Then the answer is 403
    When the train-split task list of "shop" is asked for over HTTP
    Then it lists "t1, t3, t4, t5, t6"

  Scenario: B013.8 Ten tool errors end the session
    Given an open session on "t1" with a scripted customer
    When the agent makes 10 failing calls
    Then the session has ended with "too_many_errors"

  Scenario: B013.10 A simulated customer opens and acts on their own side
    Given an open session on "t1" with a scripted customer
    Then the transcript starts with the greeting and the customer's first message
    When the agent says "Can you confirm on your phone?"
    Then the customer's "confirm" call is logged with side "customer"
    And the customer's state change is in the log

  Scenario: B013.11 A customer who stops ends the session
    Given an open session on "t1" with a scripted customer
    When the agent says "Can you confirm on your phone?"
    Then the session has ended with "customer_stop"

  Scenario: B013.9 B013.12 The closed record chains and reproduces its state
    Given an open session on "t1" with a scripted customer
    When the agent calls "cancel" with order "o1" over MCP for that session
    And the agent says "Can you confirm on your phone?"
    And the session is closed
    Then the record's call log chains from its initial state
    And folding the log from reset reaches the record's final state

  Scenario: B013.13 A human customer who does not answer ends the session
    Given an open session on "t3" with a human customer
    When the agent says "Hello?" and the human does not answer within 0.2 seconds
    Then the session has ended with "counterpart_timeout"

  Scenario: B013.14 A human customer who spoke before the agent listened is still heard
    Given an open session on "t3" with a human customer
    When the human customer says "My order is o1" before the agent listens
    And the agent listens after the opening
    Then the agent hears "My order is o1"

  Scenario: B013.15 An exchange in which a tool was called is not a repeat
    Given an open session on "t4" with a scripted customer
    When the agent says "Glad to help. Anything else?"
    And the agent calls "look" with order "o1" over MCP for that session
    And the agent says "Glad to help. Anything else?"
    Then the session is open

  Scenario: B013.16 A person is never cut off for repeating themselves
    Given an open session on "t3" with a human customer
    When the human answers "No, thanks. Bye!" to the agent's "Anything else?"
    And the human answers "No, thanks. Bye!" to the agent's "Anything else?"
    Then the session is open

  Scenario: B013.17 A simulated conversation that repeats its last exchange twice in a row ends
    Given an open session on "t4" with a scripted customer
    When the agent says "Glad to help. Anything else?"
    And the agent says "glad to help.   ANYTHING else?"
    Then the session is open
    When the agent says "Glad to help. Anything else?"
    Then the session has ended with "conversation_loop"

  Scenario: B130.4 A person is never cut off when the agent repeats itself
    Given an open session on "t3" with a human customer
    When the human answers "Where is my order?" to the agent's "Let me check that for you."
    And the human answers "Hello? Any news?" to the agent's "Let me check that for you."
    And the human answers "Are you still there?" to the agent's "Let me check that for you."
    Then the session is open

  Scenario: B130.5 An agent that says the same thing three times with nothing done ends the conversation
    Given an open session on "t5" with a scripted customer
    When the agent says "Let me check that for you."
    And the agent says "let me   CHECK that for you."
    Then the session is open
    When the agent says "Let me check that for you."
    Then the session has ended with "conversation_loop"

  Scenario: B130.5 A tool call between the agent's repeats keeps the conversation open
    Given an open session on "t5" with a scripted customer
    When the agent says "Let me check that for you."
    And the agent says "Let me check that for you."
    And the agent calls "look" with order "o1" over MCP for that session
    And the agent says "Let me check that for you."
    Then the session is open

  Scenario: B013.18 A failed handoff call does not end the conversation
    Given the workspace's handoff tool is "cancel"
    And an open session on "t4" with a scripted customer
    When the agent's "cancel" call with order "o9" fails over MCP for that session
    And the agent says "I am transferring you now."
    Then the session is open

  Scenario: B013.19 A person stays on the line after a handoff
    Given the workspace's handoff tool is "cancel"
    And an open session on "t3" with a human customer
    When the agent calls "cancel" with order "o1" over MCP for that session
    And the human answers "Thanks, bye." to the agent's "I am transferring you now."
    Then the session is open

  Scenario: B013.20 After a successful handoff the agent's next words end a simulated conversation
    Given the workspace's handoff tool is "cancel"
    And an open session on "t4" with a scripted customer
    When the agent calls "cancel" with order "o1" over MCP for that session
    And the agent says "I am transferring you now."
    Then the session has ended with "customer_transfer"
    And the transcript ends with the agent's "I am transferring you now."

  Scenario: B041.6 A retrieval variant the department does not offer is refused before the session opens
    When a session is opened on "t1" with the retrieval variant "bm25"
    Then it is refused as an invalid variant
    And no session is open

  Scenario: B041.6 A department without retrieval variants ignores the choice
    When a session is opened on "t1" in the depot with the retrieval variant "search"
    And the session is closed
    Then the record names no retrieval variant

  Scenario: B041.16 A session on a chosen retrieval variant offers its tools and its record names it
    When a session is opened on "t1" with the retrieval variant "search"
    Then the session's tools include "search"
    When the agent calls "search" over MCP for that session
    And the session is closed
    Then the record names the retrieval variant "search"
    And folding the log from reset reaches the record's final state

  Scenario: B090.3 A record whose calls do not reach its final state is refused by a folding pack too
    Given an open session on "t1" with a scripted customer
    When the agent calls "cancel" with order "o1" over MCP for that session
    And the session is closed
    Then the pack folds the record's calls when it is checked
    And a copy of the record that reports another final state is refused by the check

  Scenario: B090.6 A pack's fold reaches the digest stepping the calls one by one reaches
    Then for any calls, the in-memory pack's fold equals stepping them from reset

  Scenario: B132.1 A deferred marker keeps the conversation open and the record says so
    Given an open session on "t6" with a scripted customer
    When the agent says "Shall I cancel order o1?"
    Then the session is open
    When the agent says "Order o1 is cancelled."
    Then the session has ended with "customer_stop"
    And the episode's record says a marker was deferred
