Feature: Tools are granted by name, sessions are bound at the gateway, payloads stay out of the access log
  A person locks which agent-side tools each department's badge grants; the gateway's
  rules name exactly those tools, say which agent calls, and log no payloads, while the
  traces keep what the grader's first witness needs. Design notes 076 and 077.

  Background:
    Given the reference workspace and its tool lock

  Scenario: B076.4 A tool lock must name every department of the workspace
    Given a tool lock that leaves out the department "telecom"
    When the gateway plan is built for the local profile
    Then it is refused, naming the department "telecom"

  Scenario: B076.4 A tool lock names no department the workspace lacks
    Given a tool lock that also names the department "pharmacy"
    When the gateway plan is built for the local profile
    Then it is refused, naming the department "pharmacy"

  Scenario: B076.3 A tool the lock does not name is granted to nobody
    Given a tool lock that grants "retail" every tool but "cancel_pending_order"
    When the gateway configuration is rendered
    Then the rule for "retail" names exactly the locked tools and requires the "retail" badge
    And no rule allows "cancel_pending_order" on the "retail" target
    And no badge holder may call "cancel_pending_order" in "retail"

  Scenario: B076.3 A department with an empty grant opens no tool
    Given a tool lock that grants "telecom" no tools
    When the gateway configuration is rendered
    Then no rule allows any tool on the "telecom" target

  Scenario: B076.7 The gateway names the verified caller and authenticates to the runtime
    Given the gateway's credential for the runtime is read from "/run/secrets/gateway-token"
    When the gateway configuration is rendered
    Then the tools route sets the agent header from the verified key's role
    And every tools target sends the gateway's credential from that file in its own header

  Scenario: B076.10 Payloads stay out of the access log
    When the gateway configuration is rendered for every profile
    Then no access log field carries tool arguments, results or error texts, prompts or completions
    And the tracing policy still records tool arguments and results, prompts and completions

  Scenario: B077.10 Every tool span names the session the call names
    When the gateway configuration is rendered for every profile
    Then the tracing policy records the session from the call's metadata

  Scenario: B076.10 No rendering ever adds a payload to the access log
    Then for any lock and profile, the access log adds only the caller's role and the canary mark
