Feature: One runner for every agent, in the sandbox or not at all
  The diagnostic, the performance and the tracker agent run through one runner: the module,
  its models under the token cap, its tools and its interpreter. Without an interpreter named
  by the caller the agent's code runs in the stack's sandbox, at the address the service was
  given; with none given the agent is not started. A server address that names tools gives
  the agent those tools and no other. Behind the gateway an address is the gateway's with the
  agent's key: its listing holds every granted target's tools under the target's prefix, and
  the agent is given those of the address's target under the names it has always used. The
  models are scripted and the servers in-process: no model and no network is called. Design
  note 159, "The open items" and "How step 3 is built"; design note 160, stage A.

  Scenario: B159.39 With no sandbox configured an agent is not started and no model is called
    Given no sandbox address in the service's environment
    When an agent is run with no interpreter named
    Then the run's error says "no sandbox is configured"
    And it returned no answer
    And no model was built or called

  Scenario: B159.39 The interpreter is the sandbox's at the configured address unless one is named
    Given the sandbox address "http://sandbox-pool:8080" in the service's environment
    Then the default interpreter is the sandbox's at "http://sandbox-pool:8080"
    And the local interpreter is used only when it is named

  Scenario: B159.57 A server address that names tools gives the agent those tools only
    Given an MCP server "memory" that serves the tools "read, remember, edit, index, report"
    And the agent's address of "memory" names the tool "read"
    When an agent is run on the local interpreter
    Then the agent's tools of "memory" are "memory_read"

  Scenario: B159.57 A server address that names no tool gives every tool the server lists
    Given an MCP server "memory" that serves the tools "read, remember, edit, index, report"
    When an agent is run on the local interpreter
    Then the agent's tools of "memory" are "memory_edit, memory_index, memory_read, memory_remember, memory_report"

  Scenario: B160.12 A gateway address gives the agent its target's tools under the server's name
    Given a gateway that lists "interactions_search, interactions_get, metrics_report, memory_read, memory-tracker_read, memory-tracker_remember, memory-lab_read"
    And the agent's gateway addresses "interactions, memory"
    And the agent's code calls "memory_read"
    When an agent is run on the local interpreter
    Then the agent's tools are "interactions_get, interactions_search, memory_read"
    And the gateway's "memory_read" was called and no other

  Scenario: B160.12 A gateway address that names a target gives that target's tools and not its namesake's
    Given a gateway that lists "interactions_search, memory_read, memory-tracker_read, memory-tracker_remember, memory-lab_read"
    And the agent's gateway address of "memory" names the target "memory-tracker"
    And the agent's code calls "memory_read"
    When an agent is run on the local interpreter
    Then the agent's tools are "memory_read, memory_remember"
    And the gateway's "memory-tracker_read" was called and no other

  Scenario: B160.12 A gateway address still narrows to the tools it names
    Given a gateway that lists "memory-lab_read, memory-lab_report, interactions_search"
    And the agent's gateway address of "memory" names the target "memory-lab" and the tool "read"
    When an agent is run on the local interpreter
    Then the agent's tools are "memory_read"

  Scenario: B160.12 An address with no key lists the server's own tools, whatever they are called
    Given a server "memory" at its own address that lists "read, memory_read, interactions_search"
    When an agent is run on the local interpreter
    Then the agent's tools are "memory_interactions_search, memory_memory_read, memory_read"

  Scenario: B160.12 The gateway's client sends the agent's key as its bearer and never names it
    Then a gateway address's key is the bearer of its client's requests
    And the address's text does not hold the key
