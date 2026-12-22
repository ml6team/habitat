Feature: The gateway's tool spans witness the runtime's call log
  The gateway records every tool call it forwards, with the session the call names, its
  arguments and its result. Compared with the runtime's log, a call the log invents,
  hides or changes is a divergence. Design note 077.

  Background:
    Given a session in "retail" whose agent looked up an order and cancelled it

  Scenario: B077.1 A call the gateway never forwarded is a divergence
    Given gateway spans for every call the agent made
    When a cancellation the agent never made is appended to the log
    Then the spans and the log diverge at that call: "no gateway span records it"

  Scenario: B077.2 A forwarded call the log leaves out is a divergence
    Given gateway spans for every call the agent made
    When the log leaves out the lookup
    Then the spans and the log diverge: "the runtime's log leaves out"

  Scenario: B077.3 Other arguments in the log are a divergence
    Given gateway spans for every call the agent made
    When the log records the cancellation with another order
    Then the spans and the log diverge at that call: "the gateway recorded other arguments"

  Scenario: B077.3 Another result in the log is a divergence
    Given gateway spans for every call the agent made
    When the log records the lookup with another result
    Then the spans and the log diverge at that call: "the gateway recorded another result"

  Scenario: B077.5 A forwarded call the runtime refused is not a divergence
    Given gateway spans for every call the agent made
    And a forwarded call the runtime answered with an error and never logged
    Then the spans and the log agree

  Scenario: B077.5 A call the gateway refused is ignored
    Given gateway spans for every call the agent made
    And a call the gateway refused before forwarding it
    Then the spans and the log agree

  Scenario: B077.6 Spans of other sessions and other methods are ignored
    Given gateway spans for every call the agent made
    And spans of another session and a tools listing
    Then the spans and the log agree
    And the session has 2 forwarded tool spans

  Scenario: B077.6 The collector's file format is read as the gateway writes it
    When the trace store holds the gateway's spans for the session in the collector's format
    Then the parsed spans carry the session, target, tool, arguments, result and status

  Scenario: B077.6 A log always agrees with spans made from it
    Then for any sequence of agent calls, spans made from the log agree with it

  Scenario: B137.5 A span whose arguments differ besides the gateway's null still diverges
    Given the gateway's span of a call with a null argument, written as "()"
    When the log records that call with another order and the null argument
    Then the spans and the log diverge at that call: "the gateway recorded other arguments"

  Scenario: B137.5 The gateway's "()" for a null argument matches the log's null
    Given the gateway's span of a call with a null argument, written as "()"
    When the log records that call with the null argument
    Then the spans and the log agree
