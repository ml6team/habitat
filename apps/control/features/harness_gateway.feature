Feature: Control reaches the harness's servers through the gateway
  Where the stack names the harness's servers (`HABITAT_HARNESS_SERVERS`), they are targets of
  the gateway and answer no one else. Every server of an agent's ask is then the gateway's
  address with the agent's own key and the server's target, and control's own calls of the
  `memory` server go there under control's key. Offline: the learn service and the `memory`
  server are fakes. Design note 160, stage A. Since stage B the address is the harness's own
  listener (`HABITAT_GATEWAY_HARNESS_URL`), never the departments', and the performance
  agent's asks hold the `workshop` server too. Since stage C the lab agent's ask holds the
  `lab` server, the loop's state, and what a `diagnose` posts beside its scope and question.

  Scenario: B160.11 With the gateway's address or the agent's key missing, no ask is built
    Given a stack that names the harness's servers but no gateway address
    Then an agent's servers are refused: "HABITAT_GATEWAY_HARNESS_URL is not set"
    Given a stack that names the harness's servers and a keys file without "tools.harness.tracker"
    Then the tracker's servers are refused: "the keys file holds no 'tools.harness.tracker'"
    And the refusal names no key's value

  Scenario: B160.27 The departments' listener's address is never an agent's server
    Given a stack that names the harness's servers and the departments' listener's address alone
    Then an agent's servers are refused: "HABITAT_GATEWAY_HARNESS_URL is not set"
    Given a stack that names the harness's servers, the gateway's address and the keys file
    Then no server of any ask and no call of control's names the departments' listener

  Scenario: B160.11 An ask whose agent has no key is not sent, and its answer says why
    Given the stack executor of a harness experiment behind the gateway, its keys file without "tools.harness.diagnostic" and "tools.harness.tracker"
    When the diagnostic agent is asked through the port
    And the tracker agent is asked through the port
    Then the learn service was asked nothing
    And each answer's error says the keys file holds no key of that agent

  Scenario Outline: B160.11 Each server of an agent's ask names the gateway, the agent's key and its target
    Given a stack that names the harness's servers, the gateway's address and the keys file
    When the servers of the "<ask>" ask are built
    Then each of interactions, traces, metrics and memory is at the gateway's address with the key "tools.harness.<agent>"
    And no server names a dataset server's own address
    And memory's target is "<target>" and its tools are "<tools>"
    And its workshop is "<workshop>"
    And its lab server is "<lab>"

    # B160.40: the workshop is the performance agent's alone, the plan's narrowed to one tool.
    # B160.70: the lab server is the lab agent's alone.
    Examples:
      | ask       | agent       | target         | tools | workshop      | lab   |
      | diagnose  | diagnostic  | memory         | read  | none          | none  |
      | review    | diagnostic  | memory         | read  | none          | none  |
      | plan      | performance | memory         | read  | configuration | none  |
      | implement | performance | memory         | read  | every         | none  |
      | track     | tracker     | memory-tracker | every | none          | none  |
      | lab       | lab         | memory-lab     | read  | none          | every |

  Scenario: B160.11 The asks the learn service receives hold the gateway's addresses
    Given the stack executor of a harness experiment behind the gateway
    When the diagnostic agent is asked through the port
    And the tracker agent is asked through the port
    Then the "/diagnose" body's servers are the gateway's with the key "tools.harness.diagnostic"
    And the "/track" body's servers are the gateway's with the key "tools.harness.tracker", memory as "memory-tracker"

  Scenario: B160.70 The lab agent's ask holds the loop's state and what a diagnosis posts, with no key
    Given the stack executor of a harness experiment behind the gateway
    When the lab agent is asked through the port
    And the diagnostic agent is asked through the port
    Then the "/lab" body's servers are the gateway's with the key "tools.harness.lab", and "lab" is one of them
    And the "/lab" body holds the loop's state as control computed it
    And the "/lab" body's asks hold for "diagnose" the servers and the caps the "/diagnose" body holds, with no key
    And the learn service reads the "/lab" body as a lab ask

  Scenario: B160.11 The diagnose command's servers are the three reading servers at the gateway
    Given a stack that names the harness's servers, the gateway's address and the keys file
    Then the diagnose command's servers are interactions, traces and metrics at the gateway's address with the key "tools.harness.diagnostic"

  Scenario: B160.11 Without the harness's servers named the addresses are the servers' own
    Given a stack that names no harness server
    When the servers of the "track" ask are built
    Then memory is at "http://dataset-memory:8080/mcp/tracker" with no key and no target

  Scenario: B160.13 Control's index and its entries are called at the gateway under control's key
    Given the stack executor of a harness experiment behind the gateway
    When the loop's index is asked for through the port
    And control writes an entry of its own
    Then the index was called at the gateway's address
    And remember was called at the gateway's address
    And control's address of the memory server holds the key "tools.harness.control" and the target "memory-tracker"

  Scenario: B160.13 A call under a key names the tool with its target and sends the key as its bearer
    When control calls the tool "index" at the gateway with its key and the target "memory-tracker"
    Then the gateway was asked for the tool "memory-tracker_index" with the key as the bearer
    When control calls the tool "index" at a server's own address
    Then the server was asked for the tool "index" with no bearer

  Scenario: B160.6 The render command names no harness target unless the environment names the servers
    When "habitat gateway render" runs with no harness server named
    Then the written configuration holds nothing of the harness
    And the keys file still holds the five harness keys
    When "habitat gateway render" runs with the harness servers named
    Then the written configuration holds the eight harness targets and the five harness keys' entries on the harness's listener
    And no key's value is in the written configuration

  Scenario: B160.28 The render command refuses the harness's servers without their credential file
    When "habitat gateway render" runs with the harness servers named and no credential file for them
    Then it fails and says "the harness's servers are named and no credential file for them"
