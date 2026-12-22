Feature: Sealed model calls carry a mark the gateway records on its spans
  The grader adds the sealed header to every model endpoint of a sealed run; the gateway
  records it on every span as `habitat.sealed`, which the collector's advisory pipelines
  drop. Design note 067.

  Scenario: B067.1 The mark is added once, beside the endpoint's own headers
    Given a model endpoint that sends the header "x-team: lab" and a temperature of 0
    When the sealed mark is added to it twice
    Then it sends the sealed header and "x-team: lab"
    And its temperature is still 0

  Scenario: B067.1 An unmarked endpoint sends no sealed header
    Given a model endpoint that sends the header "x-team: lab" and a temperature of 0
    Then it is not marked sealed

  Scenario: B067.4 The gateway records the sealed header on every span
    When the gateway configuration is rendered for the reference workspace
    Then its tracing records "habitat.sealed" from the request's "habitat-sealed" header
    And its tracing still records every payload attribute the grader replays from

  @docker
  Scenario: B067.6 The pinned gateway records the mark on a marked call's span
    Given the pinned gateway on the rendered configuration, tracing to a collector that prints spans
    When "agent.ava.resolve" calls it with the sealed header and "agent.ben.resolve" calls it without
    Then the span of "agent.ava.resolve"'s call carries "habitat.sealed" set to "true"
    And the span of "agent.ben.resolve"'s call carries no "habitat.sealed"

  @docker
  Scenario: B159.23 The pinned gateway stamps the environment it serves on every span
    Given the pinned gateway on the rendered configuration, tracing to a collector that prints spans
    When "agent.ava.resolve" calls it with the sealed header and "agent.ben.resolve" calls it without
    Then the span of "agent.ava.resolve"'s call carries "habitat.environment" set to "commerce-demo"
    And the span of "agent.ben.resolve"'s call carries "habitat.environment" set to "commerce-demo"
