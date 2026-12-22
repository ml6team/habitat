@docker
Feature: The pinned gateway joins an episode's trace and records its run, case and episode
  The env runtime and a stand-in model server run in this process; the pinned agentgateway
  and the OpenTelemetry Collector run in throwaway containers with the configuration Habitat
  renders. Design note 150 §4.

  Background:
    Given the runtime, a stand-in model and the pinned gateway are up for the open episode "ep-7" of run "run-a", case "j1#4"

  Scenario: B150.20 A model call with the episode's four headers is a child of the episode's root
    When the agent's model and the customer's model are each called through the gateway with the episode's headers and its meter tag
    Then each call's span has the episode's trace id and the root span as its parent
    And each carries "habitat.run", "habitat.case" and "habitat.episode" beside its role and its meter tag
    And each carries what a model span must carry

  Scenario: B150.20 A tool call and a tools listing with the four headers join the same trace
    Given a session on "shop" opened for "ana"
    When "ana" lists the tools and looks up an order through the gateway with the episode's headers
    Then the listing's span and the call's span have the episode's trace id and the root span as their parent
    And each carries "habitat.run", "habitat.case" and "habitat.episode"
    And the call's span carries what a tool span must carry

  Scenario: B150.12 A sealed call sends the mark and no trace, and its span joins no episode
    When a model is called through the gateway with the sealed mark and the meter tag only
    Then its span carries the sealed mark, and no run, case or episode
    And its trace is not the episode's

  Scenario: B150.21 Control's root span and the gateway's spans read as one trace in the record
    Given a session on "shop" opened for "ana"
    When the episode's calls are made and its open spans are written to a trace record with control's root span
    Then every call of the episode is a child of the one root span, in one trace
    And the episode's turns read in order: the customer's call, then the agent's answer and its tool call
