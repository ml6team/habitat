Feature: The gateway configuration is generated from the workspace
  Every model call names a role. The gateway's routes, caller keys, tool
  permissions and budgets are rendered by a pure function, so they can be
  tested and cannot drift. Design note 003.

  Background:
    Given the reference workspace

  Scenario: B003.1 No credential appears in the configuration
    When the gateway configuration is rendered for every profile
    Then no rendered configuration contains a credential value
    And every backend credential is a reference to an environment variable name

  Scenario: B003.2 Badges limit tool access
    Given an agent without the bank badge
    When the gateway plan is built for the local profile
    Then that agent may call no banking_knowledge tool
    And the rendered authorization rule denies it

  Scenario: B003.3 There is no catch-all route
    When the gateway plan is built for the local profile
    Then the plan routes exactly the declared roles, each agent role's options, each customer role's simulators and each lab role's reachable lab runners

  Scenario: B003.4 A declared role must resolve
    Given a declared role that no route in the fast profile matches
    When the gateway plan is built for the fast profile
    Then it is refused, naming the role and the profile

  Scenario: B003.5 Agents use only their own roles
    When the gateway plan is built for the local profile
    Then the keys of agent "ava" allow only that agent's own roles
    And none of those keys allows another agent's role or a judge role

  Scenario: B003.6 Every caller needs a budget
    Given a constitution without a default budget and without a budget for one caller
    When the gateway plan is built for the local profile
    Then it is refused, naming the caller

  Scenario: B003.7 Rendering is deterministic
    When the gateway configuration is rendered twice with the same keys
    Then the two outputs are byte-identical

  Scenario: B003.8 The most specific route wins
    Given the local profile routes "agent.*" and also "agent.ava.triage" exactly
    When routes are resolved
    Then "agent.ava.triage" uses its exact route
    And every other agent role uses the "agent.*" route

  @docker
  Scenario: B003.9 The pinned gateway accepts the rendered configuration
    When the configuration for the local profile is loaded by the pinned agentgateway
    Then the gateway starts
    And it lists one model per declared role

  Scenario: B003.10 The grader's witness is always configured
    When the gateway configuration is rendered for every profile
    Then each tracing policy samples every request
    And it records tool-call arguments and results, prompts and completions, and the caller's role

  Scenario: B003.11 Keys expire with the run
    When the gateway configuration is rendered with keys that expire at the end of the run
    Then every key carries that expiry
    And an authorization rule refuses expired keys

  Scenario: B003.12 No plaintext keys and no reachable admin interface
    When the gateway configuration is rendered for every profile
    Then the admin interface listens only on loopback
    And every key appears only as a SHA-256 hash

  Scenario: B070.1 The Fast profile renders with no credential
    When the gateway configuration is rendered for the fast profile
    Then no rendered configuration contains a credential value
    And every backend credential is a reference to an environment variable name

  Scenario Outline: B070.1 A credential in the models file is refused
    Given a models file whose fast <place> carries <secret>
    When the workspace is loaded
    Then it is refused naming "<field>"

    Examples:
      | place   | secret                          | field                 |
      | backend | an api_key field with a value   | backends.vertex_eu.api_key |
      | route   | a key-shaped model name         | profiles.fast.agent.*.model |

  Scenario: B070.3 The Fast profile needs its project variable
    When the gateway plan is built for the fast profile without GOOGLE_CLOUD_PROJECT
    Then it is refused naming "GOOGLE_CLOUD_PROJECT"

  Scenario: B070.4 The Fast profile calls the eu endpoint
    When the gateway configuration is rendered for the fast profile
    Then every model entry uses the vertex provider in region "eu" with the project from the environment
    And no model entry names "europe-west4"

  Scenario: B070.5 The Fast profile's models per role follow decision 1
    When the gateway configuration is rendered for the fast profile
    Then "agent.ava.resolve" runs "gemini-3.5-flash-lite" with reasoning effort "medium" as a default
    And "reflect.gepa" runs "gemini-3.5-flash"
    And "judge.tone" runs "gemini-3.5-flash" with temperature 0 as an override
    And "customer.retail" runs "gemini-3.1-flash-lite" with temperature 0.7 as an override
    And "person.desk_reviewer" and "person.gate_approver" are marked to verify

  Scenario: B070.6 Vertex thinking levels
    Given the fast profile routes "agent.*" with reasoning effort "none"
    When the gateway configuration is rendered for the fast profile
    Then "agent.ava.resolve" runs with reasoning effort "minimal" as a default

  Scenario: B070.6 Other backends leave reasoning to the client
    When the gateway configuration is rendered for the local_fast profile
    Then no model entry sets a reasoning effort

  Scenario: B070.8 The stub profile routes every role to the stub
    When the gateway plan is built for the stub profile
    Then every route uses the "fake" backend

  Scenario: B070.9 Every profile of both workspaces passes the gateway's schema
    When every profile of both workspaces is rendered
    Then each configuration validates against the pinned agentgateway schema

  # Design note 097: the grader's route to the judges.

  Scenario: B097.1 From the judging network the gateway serves judge roles only and no tool call
    When the gateway configuration is rendered for the local profile with the judging network "10.231.7.0/24"
    Then the model listener requires that a call from "10.231.7.0/24" carries a judge role's key
    And the tools listener refuses every call from "10.231.7.0/24"

  Scenario Outline: B097.2 A judging network that is not an IP network is refused
    When the gateway plan is built for the local profile with the judging network "<value>"
    Then it is refused, naming the judging network "<value>"

    Examples:
      | value          |
      | 10.231.7.0/33  |
      | 10.231.7.1/24  |
      | judging        |
      | 10.231.7.0/24" |

  Scenario: B097.3 Without a judging network nothing is added
    When the gateway configuration is rendered for the local profile without a judging network
    Then it equals the rendering with no judging field and holds no judging rule
    And with the judging network "10.231.7.0/24" every profile still passes the gateway's schema

  @docker
  Scenario: B097.12 The pinned gateway serves only judge roles from the judging network
    Given the pinned gateway on a configuration rendered for a judging network, a client on that network and a client on another
    When the judging client calls "judge.completion", "agent.ava.resolve" and the tools listener, and the other client calls "agent.ava.resolve"
    Then the judging client's "judge.completion" call and the other client's call pass authorization
    And the judging client's "agent.ava.resolve" call and its tools call are refused with 403
