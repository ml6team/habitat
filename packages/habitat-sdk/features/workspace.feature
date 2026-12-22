Feature: Workspaces are validated before anything runs
  A workspace brings a user's packs, agents, organisation, models and
  constitution. Every problem is reported with its file and field, and
  credentials never enter a manifest. Design note 002.

  Scenario: B002.1 A workspace needs a constitution
    Given the reference workspace without its constitution directory
    When the workspace is loaded
    Then it is refused
    And a problem names the missing constitution path

  Scenario: B002.2 Badges must name declared departments
    Given the reference workspace where agent "ava" holds a badge for "casino"
    When the workspace is loaded
    Then it is refused
    And a problem names the agent file and the badge "casino"

  Scenario: B002.3 Departments must use declared packs
    Given the reference workspace where department "retail" uses pack "unknown_pack"
    When the workspace is loaded
    Then it is refused
    And a problem names the pack "unknown_pack"

  Scenario: B002.4 Role names follow the grammar
    Given the reference workspace with a declared role "Agent-Ava"
    When the workspace is loaded
    Then it is refused
    And a problem names the role "Agent-Ava"

  Scenario: B002.5 Credentials never enter a manifest
    Given the reference workspace whose models file holds a literal API key
    When the workspace is loaded
    Then it is refused
    And no problem message contains the key

  Scenario: B002.6 Ids are unique
    Given the reference workspace with two agents both named "ava"
    When the workspace is loaded
    Then it is refused
    And a problem names the duplicate id "ava"

  Scenario: B002.7 Unknown fields are refused
    Given the reference workspace whose organisation file has an unknown field "colour"
    When the workspace is loaded
    Then it is refused
    And a problem names the field "colour" and its file

  Scenario: B002.8 Agent modules need declared roles
    Given the reference workspace where agent "ava" has a module "summarise" without a declared role
    When the workspace is loaded
    Then it is refused
    And a problem names the role "agent.ava.summarise"

  Scenario: B002.9 Every problem is reported at once
    Given the reference workspace with a bad badge, an unknown field and a bad role name
    When the workspace is loaded
    Then three problems are reported

  Scenario: B002.10 The reference workspace loads
    Given the reference workspace
    When the workspace is loaded
    Then it has the departments retail, telecom, airline, banking_knowledge and commerce
    And it has twelve agents
    And every agent's roles are declared

  Scenario: B002.11 Published schemas match the models
    When the manifest JSON Schemas are exported
    Then they equal the committed schema files
