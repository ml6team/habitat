Feature: The learning harness's servers are targets of the gateway
  The servers of the learning harness are targets of the gateway, with a key an agent of the
  harness and a rule a target. The grants are one table, which the rendered rules and the
  Python check both read. With no harness server named nothing of it is rendered. Design note
  160, stage A. Since stage B the targets are served by a listener of their own with a
  credential of their own, and the workshop and the lab are two of them.

  Background:
    Given the reference workspace and its generated keys

  Scenario: B160.6 With no harness server named the configuration holds nothing of the harness
    When the gateway configuration is rendered with no harness server named
    Then it holds no harness target, no harness key and no harness rule
    And it is the configuration with the harness servers named, less the harness's gateway and its route

  Scenario: B160.7 The harness's five keys are generated beside the roles' and the agents'
    Then the key names hold "tools.harness.lab", "tools.harness.diagnostic", "tools.harness.performance", "tools.harness.tracker" and "tools.harness.control"
    And they still hold a key for each role and a tool key for each agent

  Scenario: B160.7 A plan without a harness key is refused
    Given the generated keys lack "tools.harness.tracker"
    When the gateway plan is built with the harness servers named
    Then it is refused: "no generated key for 'tools.harness.tracker'"

  Scenario: B160.6 A harness server without an address, or with a path, is refused
    When the gateway plan is built with the harness servers "interactions=http://a:8080,traces=http://b:8080,metrics=http://c:8080,workshop=http://w:8080,lab=http://w:8080"
    Then it is refused: "no address for the harness server 'memory'"
    When the gateway plan is built with the harness servers "interactions=http://a:8080,traces=http://b:8080,metrics=http://c:8080,memory=http://d:8080,lab=http://w:8080"
    Then it is refused: "no address for the harness server 'workshop'"
    When the gateway plan is built with the harness servers "interactions=http://a:8080,traces=http://b:8080,metrics=http://c:8080,memory=http://d:8080,workshop=http://w:8080"
    Then it is refused: "no address for the harness server 'lab'"
    When the gateway plan is built with the harness servers "interactions=http://a:8080,traces=http://b:8080,metrics=http://c:8080,memory=http://d:8080/mcp,workshop=http://w:8080,lab=http://w:8080"
    Then it is refused: "the address of the harness server 'memory' is http://host:port, no path"
    When the gateway plan is built with the harness servers "interactions=http://a:8080,traces=http://b:8080,metrics=http://c:8080,memory=http://d:8080,workshop=http://w:8080,lab=http://w:8080,adopt=http://e:8080"
    Then it is refused: "'adopt' is not a server of the harness"

  Scenario: B160.28 The harness's servers named with no credential file for them are refused
    When the gateway plan is built with the harness servers named and no credential file for them
    Then it is refused: "the harness's servers are named and no credential file for them"

  Scenario: B160.25 The harness's targets are served by a gateway and a route of their own
    When the gateway configuration is rendered with the harness servers named
    Then the pinned gateway's schema accepts it
    And it holds a gateway "harness" on port 3001 beside the model listener's and the departments'
    And one route is attached to it, which answers at "/mcp" with a stateless MCP backend that always prefixes
    And the route's expiry, canary and judging rules and its caller header are the departments' listener's
    And the departments' listener holds the departments' targets, the agents' tool keys and the canary, and the departments' rules alone

  Scenario: B160.10 Each address of the harness is a target with the harness's credential
    When the gateway configuration is rendered with the harness servers named
    Then the pinned gateway's schema accepts it
    And the harness listener's targets are:
      | target         | host                               |
      | interactions   | http://dataset-interactions:8080/mcp |
      | traces         | http://dataset-traces:8080/mcp       |
      | metrics        | http://dataset-metrics:8080/mcp      |
      | memory         | http://dataset-memory:8080/mcp       |
      | memory-tracker | http://dataset-memory:8080/mcp/tracker |
      | memory-lab     | http://dataset-memory:8080/mcp/lab   |
      | workshop       | http://learn-harness:8080/mcp/workshop |
      | lab            | http://learn-harness:8080/mcp/lab    |

  Scenario: B160.29 A harness target is sent the harness's credential and a department's the env runtime's
    When the gateway configuration is rendered with the harness servers named
    Then each harness target sends the harness's credential file in the gateway's header and never the env runtime's
    And each department's target sends the env runtime's credential file and never the harness's

  Scenario: B160.10 Each harness key is an entry with its role, no badge and the run's expiry
    When the gateway configuration is rendered with the harness servers named
    Then the harness listener holds a key entry for each of the five harness keys, by its hash, and the canary's
    And each has its role "harness.<agent>", no badge, the run and the run's expiry
    And the model listener and the departments' listener hold none of them
    And no key's value is in the configuration

  Scenario: B160.10 One rule a target names the roles that may call it
    When the gateway configuration is rendered with the harness servers named
    Then the harness rules are:
      | rule |
      | mcp.tool.target == "interactions" && apiKey.role in ["harness.lab", "harness.diagnostic", "harness.performance", "harness.tracker"] |
      | mcp.tool.target == "traces" && apiKey.role in ["harness.lab", "harness.diagnostic", "harness.performance", "harness.tracker"] |
      | mcp.tool.target == "metrics" && apiKey.role in ["harness.lab", "harness.diagnostic", "harness.performance", "harness.tracker"] |
      | mcp.tool.target == "memory" && apiKey.role in ["harness.diagnostic", "harness.performance"] |
      | mcp.tool.target == "memory-tracker" && (apiKey.role in ["harness.tracker"] \|\| (apiKey.role == "harness.control" && mcp.tool.name in ["edit", "index", "remember"])) |
      | mcp.tool.target == "memory-lab" && apiKey.role in ["harness.lab"] |
      | mcp.tool.target == "workshop" && apiKey.role in ["harness.performance"] |
      | mcp.tool.target == "lab" && apiKey.role in ["harness.lab"] |
    And the departments' rules are the ones rendered without the harness

  Scenario: B160.10 The Python check agrees with the table for every role, target and tool
    Then the check allows exactly:
      | role                | targets                                     | tools               |
      | harness.lab         | interactions, traces, metrics, memory-lab, lab | any              |
      | harness.diagnostic  | interactions, traces, metrics, memory       | any                 |
      | harness.performance | interactions, traces, metrics, memory, workshop | any             |
      | harness.tracker     | interactions, traces, metrics, memory-tracker | any               |
      | harness.control     | memory-tracker                              | edit, index, remember |
    And it allows no department agent's role, no model role and no unknown role anything
    And a harness key may call no department's tool

  Scenario: B160.11 An agent's target of a server is the one its role is granted
    Then the target of "memory" is "memory-tracker" for "tracker", "memory-lab" for "lab" and "memory" for "diagnostic" and "performance"
    And the target of "interactions" is "interactions" for every agent and none for "control"
    And the target of "workshop" is "workshop" for "performance" and none for every other caller
    And the target of "lab" is "lab" for "lab" and none for every other caller

  Scenario: B160.14 Every span of either listener carries the caller's role and the environment
    When the gateway configuration is rendered with the harness servers named
    Then the tracing policy records the caller's role, the tool's arguments and result, and the environment as a constant
    And the access log records the caller's role
