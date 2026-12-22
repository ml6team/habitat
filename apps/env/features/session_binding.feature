Feature: A session is bound to the agent the gateway verified
  A session opened for an agent takes tool calls only from that agent, as the gateway
  attests it with its own credential and the verified key's role. A call straight to the
  runtime, with another agent's key, or with a forged credential is refused and changes
  nothing. Design note 076.

  Background:
    Given a runtime that holds the gateway's credential
    And a session on "shop" task "t1" opened for agent "ana"

  Scenario: B076.5 Another agent's call through the gateway is refused
    When a call to "cancel" naming the session arrives through the gateway as agent "bo"
    Then the call is refused: "belongs to another agent"
    And the session's state and log are unchanged

  Scenario: B076.6 A call straight to the runtime is refused
    When a call to "cancel" naming the session arrives without the gateway's credential
    Then the call is refused: "only through the gateway"
    And the session's state and log are unchanged

  Scenario: B076.6 A forged credential is refused
    When a call to "cancel" naming the session arrives with a wrong credential as agent "ana"
    Then the call is refused: "not the gateway's credential"
    And the session's state and log are unchanged

  Scenario: B076.6 An agent's call into an unbound session is refused
    Given a session on "shop" task "t3" opened for nobody
    When a call to "look" naming that session arrives through the gateway as agent "ana"
    Then the call is refused: "not open to agents"

  Scenario: B076.8 A runtime without the gateway's credential cannot bind a session
    Given a runtime without the gateway's credential
    When a session on "shop" task "t1" is opened for agent "ana" on it
    Then opening is refused as forbidden

  Scenario: B076.5 The bound agent's own call goes through
    When a call to "cancel" naming the session arrives through the gateway as agent "ana"
    Then the call reaches the tools and is logged

  Scenario: B076.5 The MCP endpoint reads the caller from the gateway's headers
    When the bound agent's call arrives over HTTP with the gateway's headers
    And another agent's call arrives over HTTP with the gateway's headers
    Then the first reaches the tools and the second is refused

  Scenario: B076.9 A call is admitted only by its session's own agent, as attested
    Then for any binding and caller, a call is admitted only when both are unbound and unattested, or both name the same agent
