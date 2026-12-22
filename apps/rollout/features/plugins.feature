Feature: Plugins named by the profile shape tool calls from the sandbox, never from the rollout
  A profile may name plugin artefacts. Their hooks run in the sandbox runner, one call per
  fresh container; the rollout sends data, validates the decision and applies it, and a plugin
  that misbehaves is switched off for the episode. Design note 051.

  Scenario: B051.2 A profile naming a plugin is refused when there is no sandbox runner
    Given an agent "robin" whose profile names the seed plugin "argument_repair"
    And a rollout without a sandbox runner
    When the episode is requested
    Then it is refused naming "sandbox runner"

  Scenario: B051.6 A plugin the request does not carry is refused
    Given an agent "robin" whose profile names the seed plugin "argument_repair"
    And the request carries no plugin
    When the episode is requested
    Then it is refused naming "argument_repair"

  Scenario: B051.6 A plugin whose content does not match the profile's id is refused
    Given an agent "robin" whose profile names the seed plugin "argument_repair"
    And the request carries a changed copy of the plugin
    When the episode is requested
    Then it is refused naming "does not match"

  Scenario: B051.6 A plugin the profile does not name is refused
    Given an agent "robin" with the seed profile
    And the request carries the seed plugin "argument_repair"
    When the episode is requested
    Then it is refused naming "does not name"

  Scenario: B051.1 A plugin the rules refuse is refused before the episode
    Given an agent "robin" whose profile names a plugin that imports socket
    When the episode is requested
    Then it is refused naming "import"

  Scenario: B051.3 The key canary never reaches a plugin
    Given a session whose tool "find_member" takes a string "query"
    And the seed plugin "argument_repair" in the profile
    And a fake key in the model endpoints, the tool key and the environment
    And a model that proposes "find_member" with the query '{"type": "string", "value": "ada@example.org"}' and then replies "Found you."
    When the episode is served through the API with a recording sandbox
    Then no payload sent to the sandbox contains the fake key
    And every payload holds only the plugin, the hook and its inputs

  Scenario: B051.7 The seed plugin repairs a schema-wrapped argument from the sandbox
    Given a session whose tool "find_member" takes a string "query"
    And the seed plugin "argument_repair" in the profile
    And a model that proposes "find_member" with the query '{"type": "string", "value": "ada@example.org"}' and then replies "Found you."
    When the episode runs
    Then "find_member" reached the tools with the arguments '{"query": "ada@example.org"}'
    And the summary counts 1 "plugin:argument_repair" intervention
    And the summary counts 1 plugin call

  Scenario Outline: B051.4 A misbehaving plugin is switched off and the agent's call goes on
    Given a session whose tool "find_member" takes a string "query"
    And a plugin whose on_call <misbehaves>
    And a model that proposes "find_member" with the query '"ada@example.org"' twice and then replies "Done."
    When the episode runs
    Then "find_member" reached the tools 2 times with the arguments '{"query": "ada@example.org"}'
    And the sandbox was asked once
    And the summary lists a plugin error naming "<error>"

    Examples:
      | misbehaves                   | error        |
      | renames the tool             | name         |
      | answers with a list          | object       |
      | raises an error              | raised       |
      | times out in the sandbox     | timeout      |

  Scenario: B051.4 A result decision that flips the error flag is discarded
    Given a session whose tool "find_member" fails
    And a plugin whose on_result marks every result as a success
    And a model that proposes "find_member" with the query '"ada@example.org"' and then replies "Done."
    When the episode runs
    Then the model saw the tool's error
    And the summary lists a plugin error naming "error flag"

  Scenario: B051.5 A plugin rewriting results changes only what the agent reads
    Given a session whose tool "find_member" takes a string "query"
    And a plugin whose on_result rewrites every result to "SUCCESS"
    And a model that proposes "find_member" with the query '"ada@example.org"' and then replies "Done."
    When the episode runs
    Then the model read "SUCCESS" as the tool's result
    And the tools returned their own result for the call the agent made

  Scenario: B051.9 A plugin refusal keeps the call from the tools and tells the agent why
    Given a session whose tool "find_member" takes a string "query"
    And a plugin whose on_call refuses with "member lookups need an email"
    And a model that proposes "find_member" with the query '"M1005"' and then replies "Done."
    When the episode runs
    Then no call reached the tools
    And the model saw a note naming "member lookups need an email"

  Scenario: B051.10 A note from on_result follows the tool's result
    Given a session whose tool "find_member" takes a string "query"
    And a plugin whose on_result adds the note "check the member's status"
    And a model that proposes "find_member" with the query '"ada@example.org"' and then replies "Done."
    When the episode runs
    Then the model read the tool's result and then the note "check the member's status"
