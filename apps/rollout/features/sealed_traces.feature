Feature: A sealed run's header reaches the model server and the tools
  The grader marks a sealed run's model endpoints with an extra header; the rollout's
  language model sends it on every call, through DSPy and LiteLLM, with no change to the
  rollout (note 067). The grader also marks a sealed episode's request, and the rollout's
  MCP client then sends the same header on every request to the department's tools
  (note 095). Design notes 067 and 095.

  Scenario: B067.5 The sealed header reaches the model server
    Given a local model server that records request headers
    And a resolve endpoint on it that carries the sealed header
    When the rollout's language model for that endpoint is called once
    Then the model server received the sealed header

  Scenario: B067.5 An unmarked endpoint sends no sealed header
    Given a local model server that records request headers
    And a resolve endpoint on it without the sealed header
    When the rollout's language model for that endpoint is called once
    Then the model server received no sealed header

  # Design note 095: a sealed episode's tool calls carry the mark too.

  Scenario: B095.2 An episode request with a field the rollout does not know is refused
    Given the rollout's API with tools that record every episode they open
    When an episode request arrives with the field "tool_headers"
    Then it is refused with 422
    And no episode's tools were opened

  Scenario: B095.4 A sealed episode's tool calls carry the sealed header
    Given a local MCP server that records request headers
    And an episode request on it marked sealed, with the tool key "hab-tools"
    When the rollout opens the episode's tools and calls one
    Then every MCP request carried the sealed header and the tool key "hab-tools"

  Scenario: B095.3 An open episode's tool calls carry no sealed header
    Given a local MCP server that records request headers
    And an episode request on it not marked sealed, with the tool key "hab-tools"
    When the rollout opens the episode's tools and calls one
    Then no MCP request carried the sealed header
    And every MCP request carried the tool key "hab-tools"
