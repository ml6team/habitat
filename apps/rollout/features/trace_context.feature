Feature: An open episode's calls carry its run, case, episode and trace context
  Control names an open episode's run, case and episode and mints its trace. The rollout
  copies the request's one optional field into its tool client's default headers, so every
  tool-protocol request carries them, listing and discovery included; model endpoints carry
  them as the headers control put on them. A sealed episode sends none of it. Design note
  150 §4.

  Scenario: B150.12 A sealed episode's tool calls carry the sealed mark and nothing of a trace
    Given a local MCP server that records request headers
    And an episode request on it marked sealed that also names a trace, with the tool key "hab-tools"
    When the rollout opens the episode's tools and calls one
    Then every MCP request carried the sealed header and the tool key "hab-tools"
    And no MCP request carried a run, case, episode or trace context header

  Scenario: B150.12 A sealed endpoint's model call carries the sealed mark and nothing of a trace
    Given a local model server that records request headers
    And a resolve endpoint on it that carries the sealed header
    When the rollout's language model for that endpoint is called once
    Then the model server received the sealed header
    And the model server received no run, case, episode or trace context header

  Scenario: B150.20 An episode request without a trace plays as before
    Given a local MCP server that records request headers
    And an episode request on it not marked sealed, with the tool key "hab-tools"
    When the rollout opens the episode's tools and calls one
    Then every MCP request carried the tool key "hab-tools"
    And no MCP request carried a run, case, episode or trace context header

  Scenario: B150.20 Every tool-protocol request of an open episode carries the four headers
    Given a local MCP server that records request headers
    And an episode request on it for run "run-a", case "j1#4" and episode "ep-7", with the tool key "hab-tools"
    When the rollout opens the episode's tools and calls one
    Then every MCP request carried the run "run-a", the case "j1#4", the episode "ep-7" and the episode's trace context
    And the requests that open the tool session are among them, not only the call
    And every MCP request carried the tool key "hab-tools"
    And no MCP request carried the sealed header

  Scenario: B150.20 An open endpoint's model call carries the four headers
    Given a local model server that records request headers
    And a resolve endpoint on it with the trace headers of run "run-a", case "j1#4" and episode "ep-7"
    When the rollout's language model for that endpoint is called once
    Then the model server received the run "run-a", the case "j1#4", the episode "ep-7" and the episode's trace context
    And the model server received no sealed header
