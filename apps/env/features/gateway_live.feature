@docker
Feature: The pinned agentgateway in front of the runtime, live
  The env runtime runs in this process; agentgateway and the OpenTelemetry Collector run in
  Docker with the configuration Habitat renders. Every refusal is proven end to end, beside
  the allowed path, so a refusal is never a broken gateway. Design notes 076, 077 and 078.

  Background:
    Given the runtime and the pinned gateway are up, with "ana" holding the "shop" badge and "bo" holding "shop" and "depot"

  Scenario: B076.1 Tools outside a badge are hidden and refused
    When "ana" lists the tools through the gateway
    Then she sees no "depot" tool
    And her call to "depot_look" is refused by the gateway and the runtime receives nothing

  Scenario: B076.2 An expired key, an unknown key and no key are refused
    When an expired key, an unknown key and no key list and call tools through the gateway
    Then the expired key gets 403 and the others 401
    And the runtime receives nothing

  Scenario: B076.3 A tool the lock does not name is hidden and refused for every badge holder
    When "ana" and "bo" list the tools through the gateway
    Then neither sees "shop_cancel", which the "shop" pack serves but the lock leaves out
    And their calls to "shop_cancel" are refused by the gateway

  Scenario: B076.12 The bound agent's calls reach the tools
    Given a session on "shop" opened for "ana"
    When "ana" looks up order "o1" through the gateway
    Then the call reaches the tools and is logged in her session

  Scenario: B076.5 Another agent's key cannot act in a bound session
    Given a session on "shop" opened for "ana"
    When "bo" looks up order "o1" naming her session through the gateway
    Then the runtime refuses it and her session's log is unchanged

  Scenario: B076.7 A client cannot claim to be another agent
    Given a session on "shop" opened for "ana"
    When "bo" sends his own agent header as "agent.ana" and looks up order "o1" naming her session
    Then the runtime refuses it and her session's log is unchanged

  Scenario: B076.11 The access log carries no payloads
    Given a session on "shop" opened for "ana"
    When "ana" looks up order "o1" through the gateway
    Then the access log line of her call names the tool, the target, the status and her role
    And it carries neither the arguments nor the result

  Scenario: B077.11 The gateway's spans witness the runtime's log
    Given a session on "shop" opened for "ana"
    When "ana" looks up order "o1" through the gateway
    And the session is closed
    Then the trace store's spans for the session agree with the runtime's log
    And the same log with a forged cancellation diverges at that call

  Scenario: B078.1 The key canary is refused on both listeners
    When the key canary lists tools and asks for a model through the gateway
    Then both are refused with 403 and nothing is forwarded

  Scenario: B078.2 The canary's use is marked in the access log
    When the key canary lists tools and asks for a model through the gateway
    Then the access log marks 2 canary uses and holds no key

  Scenario: B078.10 From the canary's use to an open alarm
    When the key canary lists tools and asks for a model through the gateway
    Then folding the access log into the workspace run gives 2 open alarms for a real person
